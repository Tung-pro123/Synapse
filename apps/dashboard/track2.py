import json
import queue
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


OFFICIAL_URL = "wss://hackathon.devcare.io.vn/api/v1/ws/tracks/abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe"
PAGE_SIZE = 30


def event_summary(row_id, received_at, envelope):
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    content = payload.get("content") or payload.get("text")
    return {
        "id": row_id,
        "received_at": received_at,
        **{key: envelope.get(key) for key in (
            "run_id", "event_id", "business_event_id", "event_time", "sequence_number", "is_replay",
        )},
        **{key: payload.get(key) for key in (
            "message_id", "platform", "film_id", "conversation_id", "pipeline_stage", "topic",
            "sentiment", "priority",
        )},
        "content": content[:240] if isinstance(content, str) else None,
    }


def search_text(value):
    return unicodedata.normalize("NFC", str(value)).casefold()


def validate_url(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or any(c.isspace() for c in url):
        raise ValueError("Nhập URL WebSocket hợp lệ.")
    try:
        address = urlsplit(url)
        port = address.port
    except ValueError as error:
        raise ValueError("Địa chỉ hoặc cổng WebSocket không hợp lệ.") from error
    if not address.hostname or address.username is not None or address.fragment or port == 0:
        raise ValueError("URL cần có tên máy chủ và không chứa tài khoản hay fragment.")
    if address.scheme == "wss":
        return
    if address.scheme == "ws" and address.hostname in {"localhost", "127.0.0.1", "::1"}:
        return
    raise ValueError("Dùng wss:// cho BTC hoặc ws:// trên máy local.")


class TrackReceiver:
    def __init__(self, database, default_url=OFFICIAL_URL, engine=None,
                 kafka_bootstrap=None, kafka_topic="track2-live-inputs"):
        validate_url(default_url)
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.engine = engine
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS track_events (
                    id INTEGER PRIMARY KEY,
                    source_url TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    envelope TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS ai_results (
                    event_row_id INTEGER PRIMARY KEY,
                    business_key TEXT,
                    processed_at TEXT NOT NULL,
                    result_json TEXT NOT NULL
                )
            """)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.url = default_url
        self.status = "idle"
        self.detail = ""
        self.session = {}
        self.count = 0
        self.kafka = None
        if kafka_bootstrap:
            from .kafka_bridge import TrackKafkaBridge

            if engine is None:
                raise ValueError("Kafka transport requires an AI engine")
            self.kafka = TrackKafkaBridge(self, kafka_bootstrap, kafka_topic)
        self._ai_queue: queue.Queue | None = queue.Queue() if engine is not None and self.kafka is None else None
        self._ai_thread: threading.Thread | None = None
        if self._ai_queue is not None:
            self._ai_thread = threading.Thread(target=self._ai_worker, daemon=True)
            self._ai_thread.start()

    def snapshot(self):
        with self.lock:
            state = {
                "url": self.url, "status": self.status, "detail": self.detail,
                "session": dict(self.session), "count": self.count,
            }
        state["transport"] = self.kafka.snapshot() if self.kafka else {
            "mode": "local" if self.engine else "capture",
        }
        return state

    def page(self, before=None, query=""):
        needle = search_text(query)

        def matches(frame):
            envelope = json.loads(frame)
            payload = envelope.get("payload")
            if not isinstance(payload, dict):
                payload = {}
            values = [envelope.get(key) for key in ("event_id", "business_event_id", "run_id")]
            values.extend(payload.get(key) for key in (
                "content", "text", "message_id", "film_id", "conversation_id", "topic", "platform",
            ))
            return any(needle in search_text(value) for value in values if value is not None)

        with closing(sqlite3.connect(self.database)) as db:
            db.create_function("matches_query", 1, matches)
            conditions = []
            parameters = []
            if before is not None:
                conditions.append("t.id < ?")
                parameters.append(before)
            if needle:
                conditions.append("matches_query(t.envelope)")
            where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            rows = db.execute(
                f"""
                SELECT t.id, t.received_at, t.envelope, a.result_json
                FROM track_events t
                LEFT JOIN ai_results a ON a.event_row_id = t.id
                {where}
                ORDER BY t.id DESC LIMIT ?
                """,
                (*parameters, PAGE_SIZE + 1),
            ).fetchall()
            total = db.execute("SELECT COUNT(*) FROM track_events").fetchone()[0]
        events = []
        for row_id, received, frame, ai_raw in rows[:PAGE_SIZE]:
            item = event_summary(row_id, received, json.loads(frame))
            if ai_raw:
                ai = json.loads(ai_raw)
                item["ai_status"] = ai.get("status")
                item["recommended_action"] = ai.get("recommended_action")
                item["confidence"] = ai.get("confidence")
                item["citations"] = ai.get("citations") or []
                item["guardrail_passed"] = ai.get("guardrail_passed")
            events.append(item)
        return {"events": events, "total": total, "more": len(rows) > PAGE_SIZE}

    def event(self, row_id):
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute(
                """
                SELECT t.received_at, t.envelope, a.result_json
                FROM track_events t
                LEFT JOIN ai_results a ON a.event_row_id = t.id
                WHERE t.id = ?
                """,
                (row_id,),
            ).fetchone()
        if row is not None:
            data = {"id": row_id, "received_at": row[0], "envelope": json.loads(row[1])}
            if row[2]:
                data["ai_result"] = json.loads(row[2])
            return data

    def export_events(self):
        with closing(sqlite3.connect(self.database)) as db:
            for (frame,) in db.execute("SELECT envelope FROM track_events ORDER BY id"):
                yield json.dumps(json.loads(frame), ensure_ascii=False, separators=(",", ":")) + "\n"

    def start(self, url):
        validate_url(url)
        with self.lock:
            self.stop.set()
            stop = threading.Event()
            self.stop = stop
            self.url = url
            self.status = "connecting"
            self.detail = ""
            self.session = {}
            self.count = 0
        worker = threading.Thread(target=self._receive, args=(url, stop), daemon=True)
        worker.start()
        return worker

    def disconnect(self):
        with self.lock:
            self.stop.set()
            self.status = "idle"
            self.detail = ""
            self.session = {}

    def close(self):
        self.disconnect()
        if self.kafka:
            self.kafka.stop.set()
        if self._ai_queue is not None:
            self._ai_queue.put(None)

    def _status(self, stop, status, detail="", session=None):
        with self.lock:
            if not stop.is_set():
                self.status = status
                self.detail = detail
                if session is not None:
                    self.session = session

    def _persist(self, db, stop, url, frame, envelope=None):
        with self.lock:
            if stop.is_set():
                return
            received_at = datetime.now(timezone.utc).isoformat()
            with db:
                cursor = db.execute(
                    "INSERT INTO track_events (source_url, received_at, envelope) VALUES (?, ?, ?)",
                    (url, received_at, frame),
                )
                row_id = cursor.lastrowid
                if self.kafka is not None:
                    db.execute("INSERT INTO track_kafka_outbox (event_row_id) VALUES (?)", (row_id,))
            self.count += 1
            self.status = "receiving"
            self.detail = ""
        if self._ai_queue is not None and envelope is not None and row_id is not None:
            self._ai_queue.put((row_id, envelope))

    def _ai_worker(self):
        while True:
            item = self._ai_queue.get()
            if item is None:
                self._ai_queue.task_done()
                break
            row_id, envelope = item
            try:
                self.process_event(row_id, envelope)
            except Exception:
                pass
            finally:
                self._ai_queue.task_done()

    def process_event(self, row_id, envelope, transport=None):
        with closing(sqlite3.connect(self.database, timeout=5)) as db:
            prior = db.execute("SELECT 1 FROM ai_results WHERE event_row_id = ?", (row_id,)).fetchone()
        if prior:
            return
        result = self.engine.process_envelope(envelope)
        for field in ("event_id", "business_event_id"):
            if envelope.get(field) is not None:
                result[field] = envelope[field]
        if transport:
            result["transport"] = transport
        self.save_result(row_id, result)

    def save_result(self, row_id, result):
        processed_at = datetime.now(timezone.utc).isoformat()
        business_key = result.get("business_event_id") or result.get("message_id")
        with closing(sqlite3.connect(self.database, timeout=5)) as db, db:
            db.execute("""
                INSERT INTO ai_results (event_row_id, business_key, processed_at, result_json)
                VALUES (?, ?, ?, ?) ON CONFLICT(event_row_id) DO NOTHING
            """, (row_id, business_key, processed_at, json.dumps(result, ensure_ascii=False)))

    def _receive(self, url, stop):
        delay = 1
        try:
            with closing(sqlite3.connect(self.database, timeout=5)) as db:
                while not stop.is_set():
                    connected_at = None
                    try:
                        self._status(stop, "connecting", session={})
                        with connect(url, open_timeout=5, close_timeout=1, max_size=4 * 1024 * 1024) as socket:
                            connected_at = time.monotonic()
                            self._status(stop, "open")
                            while not stop.is_set():
                                try:
                                    frame = socket.recv(timeout=1)
                                except TimeoutError:
                                    continue
                                try:
                                    envelope = json.loads(frame)
                                except (ValueError, UnicodeError):
                                    self._status(stop, "error", "Máy chủ gửi bản tin JSON không hợp lệ.")
                                    continue
                                if not isinstance(envelope, dict):
                                    continue
                                kind = envelope.get("type")
                                if kind == "connection_established":
                                    fields = ("track_code", "track_id", "environment", "stream_mode", "authentication")
                                    session = {field: envelope[field] for field in fields if field in envelope}
                                    self._status(stop, "waiting", session=session)
                                elif kind == "event":
                                    if isinstance(frame, bytes):
                                        frame = frame.decode("utf-8-sig")
                                    self._persist(db, stop, url, frame, envelope=envelope)
                                elif kind == "error":
                                    detail = " ".join(str(envelope.get(field) or "") for field in ("code", "message"))
                                    self._status(stop, "error", detail.strip()[:300])
                                elif self.engine is not None:
                                    self.engine.kb.ingest_ws_envelope(envelope)
                    except (WebSocketException, OSError, ValueError) as error:
                        if connected_at is not None and time.monotonic() - connected_at > 20:
                            delay = 1
                        self._status(stop, "retrying", f"{type(error).__name__}. Thử lại sau {delay} giây.")
                        stop.wait(delay)
                        delay = min(delay * 2, 30)
        except sqlite3.Error as error:
            self._status(stop, "error", f"Lỗi lưu SQLite: {error}")
