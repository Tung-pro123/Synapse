from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from services.ai_engine import LumaResponseEngine, OllamaEmbeddingClient
from services.ai_engine.kb import KnowledgeBase
from services.ai_engine.llm_client import RotatingLLMClient


def _ollama_has_embed_model(model: str = "nomic-embed-text:latest") -> bool:
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/embed",
            data=json.dumps({"model": model, "input": ["ping"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return bool(data.get("embeddings"))
    except Exception:
        return False


def _semantic_mock_vector(text: str) -> list[float]:
    t = text.lower()
    if any(k in t for k in ("máy bay", "mất mạng", "wifi", "ngoại tuyến", "offline")):
        return [1.0, 0.0, 0.0, 0.0]
    if any(k in t for k in ("plus", "129.000")):
        return [0.6, 0.8, 0.0, 0.0]
    if any(k in t for k in ("cine", "79.000")):
        return [0.0, 1.0, 0.0, 0.0]
    if any(k in t for k in ("premium", "cao nhất", "4k", "4 thiết bị", "màn hình")):
        return [0.0, 0.0, 1.0, 0.0]
    if any(k in t for k in ("asdfghjkl", "vô nghĩa")):
        return [0.1, 0.1, 0.1, 0.95]
    return [0.0, 0.0, 0.0, 1.0]


class HybridSearchUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cache_file = Path(self._tmp.name) / "embed_cache.json"
        self.kb = KnowledgeBase(
            {
                "knowledge": [
                    {
                        "source_id": "KB0003",
                        "topic": "subscription",
                        "title": "Gói CINE",
                        "content": "79.000đ/tháng. Xem FREE và CINE, 2 thiết bị đồng thời.",
                        "effective_from": "2026-09-01 00:00:00",
                    },
                    {
                        "source_id": "KB0004",
                        "topic": "subscription",
                        "title": "Gói PLUS",
                        "content": "129.000đ/tháng. Tải ngoại tuyến offline và xem không quảng cáo.",
                        "effective_from": "2026-09-01 00:00:00",
                    },
                    {
                        "source_id": "KB0005",
                        "topic": "subscription",
                        "title": "Gói PREMIUM",
                        "content": "179.000đ/tháng. Hỗ trợ 4K và 4 thiết bị đồng thời.",
                        "effective_from": "2026-09-01 00:00:00",
                    },
                ],
                "brand_policy": [
                    {"policy_id": "POL002", "policy_group": "grounding", "rule": "Dựa trên KB còn hiệu lực."}
                ],
            }
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mock_ollama_embed_cache_rrf_and_guards(self) -> None:
        calls: list[dict] = []

        class MockEmbedHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                calls.append({"path": self.path, "inputs": body.get("input", [])})
                vecs = [_semantic_mock_vector(txt) for txt in body.get("input", [])]
                payload = json.dumps({"embeddings": vecs}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args) -> None:
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), MockEmbedHandler) as srv:
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                embed_client = OllamaEmbeddingClient(
                    base_url=f"http://127.0.0.1:{srv.server_port}",
                    model="nomic-embed-text:latest",
                    cache_path=self.cache_file,
                )
                engine = LumaResponseEngine(
                    kb=self.kb,
                    llm_client=RotatingLLMClient(provider="none", api_keys=[]),
                    embed_client=embed_client,
                )

                # 1. Pure semantic paraphrase hits KB0004 via vector+RRF & writes cache
                res1 = engine.process_envelope(
                    {
                        "content": "đi tàu hỏa không wifi xem được không?",
                        "created_at": "2026-10-05T10:00:00+07:00",
                    }
                )
                ret1 = res1["trace"]["retrieval"]
                self.assertEqual(ret1["retrieval_mode"], "hybrid_bm25_vector")
                self.assertTrue(ret1["valid_sources"])
                self.assertIn("bm25_score", ret1["valid_sources"][0])
                self.assertIn("vector_score", ret1["valid_sources"][0])
                self.assertTrue(self.cache_file.is_file())
                first_call_count = len(calls)
                self.assertEqual(first_call_count, 2)  # 1 batch doc embed + 1 query embed

                # 2. Second query reuses cached KB vectors (only 1 query HTTP call) & respects PLUS tier guard
                res2 = engine.process_envelope(
                    {
                        "content": "Gói PLUS giá bao nhiêu?",
                        "created_at": "2026-10-05T10:00:00+07:00",
                    }
                )
                self.assertEqual(len(calls), 3)
                self.assertEqual(res2["action"], "reply")
                self.assertEqual(res2["rag_sources"], ["KB0004"])

                # 3. Nonsense query stays below min_cosine and escalates cleanly
                res3 = engine.process_envelope(
                    {
                        "content": "asdfghjkl vô nghĩa",
                        "created_at": "2026-10-05T10:00:00+07:00",
                    }
                )
                self.assertEqual(res3["action"], "escalate")
                self.assertEqual(res3["rag_sources"], [])

                # 4. Dynamic KB upsert automatically embeds & retrieves new doc
                self.kb.upsert_rows(
                    "knowledge",
                    [
                        {
                            "source_id": "KB_NEW_OFFLINE",
                            "topic": "platform_information",
                            "title": "Tính năng tải về",
                            "content": "Ứng dụng hỗ trợ tải phim trước để xem khi lên máy bay không mạng.",
                            "effective_from": "2026-09-01 00:00:00",
                        }
                    ],
                )
                res4 = engine.process_envelope(
                    {
                        "content": "cách xem phim khi mất mạng trên máy bay?",
                        "created_at": "2026-10-05T10:00:00+07:00",
                    }
                )
                self.assertEqual(res4["action"], "reply")
                top_ids = [s["source_id"] for s in res4["trace"]["retrieval"]["valid_sources"]]
                self.assertIn("KB_NEW_OFFLINE", top_ids)
            finally:
                srv.shutdown()

    def test_legacy_embeddings_404_fallback_and_offline_bm25_fallback(self) -> None:
        legacy_hits = []

        class LegacyOnlyHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                if self.path == "/api/embed":
                    self.send_response(404)
                    self.end_headers()
                    return
                legacy_hits.append(body.get("prompt"))
                vec = _semantic_mock_vector(str(body.get("prompt") or ""))
                payload = json.dumps({"embedding": vec}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args) -> None:
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), LegacyOnlyHandler) as srv:
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                embed_client = OllamaEmbeddingClient(
                    base_url=f"http://127.0.0.1:{srv.server_port}",
                    cache_path=self.cache_file,
                )
                engine = LumaResponseEngine(
                    kb=self.kb,
                    llm_client=RotatingLLMClient(provider="none", api_keys=[]),
                    embed_client=embed_client,
                )
                res = engine.process_envelope(
                    {"content": "Gói CINE giá bao nhiêu?", "created_at": "2026-10-05T10:00:00+07:00"}
                )
                self.assertEqual(res["trace"]["retrieval"]["retrieval_mode"], "hybrid_bm25_vector")
                self.assertEqual(res["rag_sources"], ["KB0003"])
                self.assertTrue(legacy_hits)
            finally:
                srv.shutdown()

        # Closed port -> graceful bm25_only fallback without exceptions
        down_client = OllamaEmbeddingClient(
            base_url="http://127.0.0.1:59998",
            cache_path=self.cache_file,
            timeout=1.0,
        )
        down_engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=RotatingLLMClient(provider="none", api_keys=[]),
            embed_client=down_client,
        )
        res_down = down_engine.process_envelope(
            {"content": "Gói PLUS giá bao nhiêu?", "created_at": "2026-10-05T10:00:00+07:00"}
        )
        self.assertEqual(res_down["trace"]["retrieval"]["retrieval_mode"], "bm25_only")
        self.assertEqual(res_down["action"], "reply")
        self.assertEqual(res_down["rag_sources"], ["KB0004"])

    @unittest.skipUnless(_ollama_has_embed_model(), "Local Ollama nomic-embed-text:latest is not running")
    def test_live_nomic_paraphrase_retrieval(self) -> None:
        embed_client = OllamaEmbeddingClient(
            base_url="http://127.0.0.1:11434",
            model="nomic-embed-text:latest",
            cache_path=self.cache_file,
        )
        engine = LumaResponseEngine(
            llm_client=RotatingLLMClient(provider="none", api_keys=[]),
            embed_client=embed_client,
        )

        r_plane = engine.process_envelope(
            {
                "content": "lên máy bay mất mạng có xem được không?",
                "created_at": "2026-10-05T10:00:00+07:00",
            }
        )
        self.assertEqual(r_plane["action"], "reply")
        self.assertEqual(r_plane["trace"]["retrieval"]["retrieval_mode"], "hybrid_bm25_vector")
        self.assertTrue(any(src in {"KB0004", "QA-8"} for src in r_plane["rag_sources"]))

        r_max = engine.process_envelope(
            {
                "content": "gói cao nhất xem chung được mấy màn hình?",
                "created_at": "2026-10-05T10:00:00+07:00",
            }
        )
        self.assertEqual(r_max["action"], "reply")
        self.assertEqual(r_max["trace"]["retrieval"]["retrieval_mode"], "hybrid_bm25_vector")
        self.assertIn("KB0005", r_max["rag_sources"])


if __name__ == "__main__":
    unittest.main()
