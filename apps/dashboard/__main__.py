import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from services.ai_engine import LumaResponseEngine
from services.ai_engine.kb import KnowledgeBase
from services.ai_engine.llm_client import RotatingLLMClient

from .track2 import OFFICIAL_URL, TrackReceiver


def _load_local_env():
    path = Path(".env")
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            key = key.strip()
            if separator and key.isidentifier():
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                os.environ.setdefault(key, value)


class DashboardHandler(BaseHTTPRequestHandler):
    def local_host(self):
        port = self.server.server_port
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def send_content(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data):
        self.send_content(status, "application/json; charset=utf-8",
                          json.dumps(data, ensure_ascii=True).encode("utf-8"))

    def do_GET(self):
        if not self.local_host():
            self.send_error(403)
            return
        request = urlsplit(self.path)
        receiver = self.server.receiver
        if request.path == "/":
            self.send_response(303)
            self.send_header("Location", os.getenv("SYNAPSE_UI_URL", "http://127.0.0.1:5173"))
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif request.path == "/api/status":
            self.send_json(200, receiver.snapshot())
        elif request.path == "/api/kb/summary":
            engine = self.server.engine
            self.send_json(200, {
                "kb": engine.kb.summary(),
                "llm": engine.llm_client.status(),
            })
        elif request.path == "/api/events":
            query = parse_qs(request.query)
            try:
                cursor = query.get("before", [None])[0]
                before = int(cursor) if cursor is not None else None
                if before is not None and not 0 < before < 2**63:
                    raise ValueError()
            except ValueError:
                self.send_json(400, {"error": "Mốc phân trang không hợp lệ."})
                return
            text = query.get("q", [""])[0].strip()[:160]
            self.send_json(200, receiver.page(before, text))
        elif request.path == "/api/events/export":
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="synapse-track2-events.jsonl"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for line in receiver.export_events():
                    self.wfile.write(line.encode("utf-8"))
            except (BrokenPipeError, ConnectionResetError):
                return
        elif request.path.startswith("/api/events/"):
            raw_id = request.path.removeprefix("/api/events/")
            row_id = int(raw_id) if raw_id.isascii() and raw_id.isdigit() and len(raw_id) <= 19 else 0
            if row_id >= 2**63:
                row_id = 0
            event = receiver.event(row_id)
            if event is None:
                self.send_error(404)
            else:
                self.send_json(200, event)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path not in {"/api/connect", "/api/disconnect", "/api/respond", "/api/demo/reset"}:
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if not self.local_host() or (origin and origin != f"http://{host}"):
            self.send_error(403)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            max_bytes = 65536 if self.path == "/api/respond" else 4096
            if not 0 < length <= max_bytes:
                raise ValueError(f"Yêu cầu JSON phải từ 1 đến {max_bytes} byte.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Yêu cầu JSON cần là một object.")
            if self.path == "/api/connect":
                self.server.receiver.start(body.get("url"))
            elif self.path == "/api/disconnect":
                self.server.receiver.disconnect()
            elif self.path == "/api/demo/reset":
                self.server.engine.reset_session(reload_kb=bool(body.get("reload_kb", False)))
                self.send_json(200, {"reset": True, "kb": self.server.engine.kb.summary()})
                return
            elif self.path == "/api/respond":
                result = self.server.engine.process_envelope(body)
                self.send_json(200, result)
                return
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return
        self.send_json(200, self.server.receiver.snapshot())

    def log_message(self, format, *args):
        pass


def main():
    _load_local_env()
    parser = argparse.ArgumentParser(description="Synapse Track 2 dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--url", default=OFFICIAL_URL, help="Prefill the dashboard URL")
    parser.add_argument("--db", type=Path, default=Path("tmp/track2-events.sqlite3"))
    parser.add_argument("--kb", type=Path, default=None, help="Optional KB data path or directory")
    parser.add_argument("--kafka-bootstrap", help="Enable the live Kafka bridge, e.g. localhost:9092")
    parser.add_argument("--kafka-topic", default="track2-live-inputs")
    parser.add_argument("--llm-provider", default=None, help="LLM provider: ollama, local, gemini, openai, none")
    parser.add_argument("--llm-model", default=None, help="LLM model name (e.g. qwen3:8b)")
    parser.add_argument("--llm-base-url", default=None, help="Base URL (e.g. http://localhost:11434)")
    parser.add_argument("--llm-timeout", type=float, default=None, help="LLM HTTP timeout in seconds")
    parser.add_argument(
        "--no-local-fallback",
        action="store_true",
        help="Disable local Ollama fallback so bulk stream processing never blocks interactive queries",
    )
    args = parser.parse_args()
    kb = KnowledgeBase.load_default(args.kb)
    llm_client = RotatingLLMClient(
        provider=args.llm_provider,
        model=args.llm_model,
        base_url=args.llm_base_url,
        dashboard_db=args.db,
        timeout=args.llm_timeout,
        fallback_base_url="" if args.no_local_fallback else None,
    )
    engine = LumaResponseEngine(kb=kb, llm_client=llm_client, db_path=args.db)
    receiver = TrackReceiver(args.db, args.url, engine=engine,
                             kafka_bootstrap=args.kafka_bootstrap, kafka_topic=args.kafka_topic)
    with ThreadingHTTPServer(("127.0.0.1", args.port), DashboardHandler) as server:
        server.receiver = receiver
        server.engine = engine
        llm_info = f"{llm_client.provider}/{llm_client.model}" if llm_client.is_enabled else "deterministic"
        print(f"Synapse dashboard · http://127.0.0.1:{server.server_port} · LLM={llm_info}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            receiver.close()


if __name__ == "__main__":
    main()
