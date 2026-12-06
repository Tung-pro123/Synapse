"""Comprehensive test suite for LumaPlay Track 2 AI Response Engine (M1–M4)."""

import io
import json
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from apps.dashboard.__main__ import DashboardHandler
from apps.dashboard.track2 import TrackReceiver
from services.ai_engine import LumaResponseEngine, OllamaEmbeddingClient, respond
from services.ai_engine.kb import DEFAULT_MOCK_KB, KnowledgeBase
from services.ai_engine.llm_client import RotatingLLMClient
from services.ai_engine.trends import resolve_trend_source
from services.streaming.pipeline import RateLimiter, process_batch, process_message


class FakeLLMClient(RotatingLLMClient):
    """Stub LLM returning controlled JSON payloads to test M4 verification & guardrails."""

    def __init__(self, canned_output: dict) -> None:
        super().__init__(provider="none", api_keys=[])
        self._canned = canned_output

    @property
    def is_enabled(self) -> bool:
        return True

    def generate_json(self, system_prompt: str, user_prompt: str, timeout: float = 10.0) -> dict | None:
        return dict(self._canned)


class AIEngineTests(unittest.TestCase):
    def test_official_post_answers_remain_relevant_to_each_viewer(self) -> None:
        engine = LumaResponseEngine(llm_client=RotatingLLMClient(provider="none", api_keys=[]))
        cases = (
            ("Vậy còn cái kia thì thế nào ạ?", "other", "neutral", "clarify", "nhắc lại", "POL010"),
            ("Cái đó thì sao nhỉ?", "other", "neutral", "clarify", "nhắc lại", "POL010"),
            ("Đoạn nhạc cuối Bức ảnh Bãi Sậy hay quá, mình nghe lại mấy lần.", "feedback",
             "positive", "auto_reply", "Cảm ơn", "KB2299"),
            ("Mình muốn xem hết Bức ảnh Bãi Sậy trong một buổi, phim dài bao lâu?", "general_question",
             "neutral", "auto_reply", "102 phút", "KB2299"),
            ("Đừng kể hết đoạn cuối Bức ảnh Bãi Sậy ở đây nha, mình mới xem được nửa phim.",
             "spoiler", "negative", "auto_reply", "tránh tiết lộ", "POL005"),
            ("Mình tìm được chỗ tắt gia hạn rồi, dễ dùng quá!", "subscription", "positive",
             "auto_reply", "Cảm ơn", "KB2299"),
        )
        for index, (text, topic, sentiment, action, answer, source) in enumerate(cases):
            with self.subTest(topic=topic):
                result = engine.process_envelope({
                    "message_id": str(index), "conversation_id": "POST00486", "social_user_id": f"viewer-{index}",
                    "film_id": "FILM346", "content": text, "topic": topic, "sentiment": sentiment,
                    "created_at": "2026-10-01 21:27:04",
                })
                self.assertEqual(result["recommended_action"], action)
                self.assertIn(answer, result["reply_text"])
                self.assertEqual(result["rag_sources"], [source])

    def test_post_does_not_lend_episode_context_to_unrelated_viewer(self) -> None:
        engine = self.engine
        engine.process_envelope({
            "message_id": "post-parent", "conversation_id": "shared-post", "social_user_id": "first-viewer",
            "film_id": "FILM-01", "content": "Tập 5 lịch chiếu lúc mấy giờ?", "timestamp": "2026-12-06T09:30:00+07:00",
        })
        common = {"conversation_id": "shared-post", "social_user_id": "second-viewer",
                  "film_id": "FILM-01", "content": "Tập đó chiếu mấy giờ?", "timestamp": "2026-12-06T10:30:00+07:00"}
        unlinked = engine.process_envelope({**common, "message_id": "unlinked"})
        linked = engine.process_envelope({**common, "message_id": "linked", "parent_message_id": "post-parent"})
        self.assertEqual(unlinked["recommended_action"], "clarify")
        self.assertEqual(linked["rag_sources"], ["SCH-01-05-V2"])

    def test_refund_with_film_id_does_not_return_schedule(self) -> None:
        kb = KnowledgeBase.load_default()
        engine = LumaResponseEngine(kb=kb, llm_client=RotatingLLMClient(provider="none", api_keys=[]))
        for content, topic in (("Mua nhầm gói, hoàn lại giúp mình với", None), ("Kiểm tra giao dịch giúp mình", "refund")):
            with self.subTest(content=content):
                result = engine.process_envelope({
                    "type": "event",
                    "payload": {
                        "film_id": "FILM003", "content": content, "topic": topic,
                        "created_at": "2026-10-30 22:10:32",
                    },
                })
                self.assertEqual(result["recommended_action"], "handoff")
                self.assertEqual(result["intent"], "refund_review")
                self.assertEqual(result["rag_sources"], [])

    def test_llm_context_selects_episode_from_history_then_looks_up_schedule(self) -> None:
        context = [
            {"message_id": "earlier", "film_id": "FILM-02", "content": "Đêm Không Ngủ tập 5."},
            {"message_id": "later", "film_id": "FILM-01", "content": "Ánh Sáng Cuối Mùa tập 5."},
        ]
        message = {
            "text": "Tập kia chiếu mấy giờ?",
            "timestamp": "2026-12-06T09:30:00+07:00",
            "conversation_history": context,
        }
        for selected, expected_source in (("EP-02-05", ["SCH-02-05-V1"]), ("unknown-id", [])):
            with self.subTest(selected=selected):
                client = FakeLLMClient({"episode_id": selected})
                engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=client,
            embed_client=OllamaEmbeddingClient(enabled=False),
        )
                with patch.object(client, "generate_json", wraps=client.generate_json) as call:
                    result = engine.process_envelope(message)
                    call.assert_called_once()
                    sent_context = json.loads(call.call_args.args[1])
                    self.assertEqual(len(sent_context["history"]), 2)
                self.assertEqual(result["rag_sources"], expected_source)
                if expected_source:
                    self.assertEqual(result["trace"]["resolved_context"]["context_resolution"], "llm")
                    self.assertEqual(result["trace"]["resolved_context"]["episode_id"], selected)
                else:
                    self.assertEqual(result["recommended_action"], "clarify")

        result = self.engine.process_envelope({**message, "parent_message_id": "earlier"})
        self.assertEqual(result["rag_sources"], ["SCH-02-05-V1"])
        self.assertEqual(result["trace"]["resolved_context"]["context_resolution"], "history_rule")

    def setUp(self) -> None:
        self.kb = KnowledgeBase.load_from_json(DEFAULT_MOCK_KB)
        self.engine = LumaResponseEngine(kb=self.kb, llm_client=RotatingLLMClient(provider="none", api_keys=[]))

    def test_official_workbook_schedule_changes_at_cutoff(self) -> None:
        kb = KnowledgeBase.load_default(
            Path(__file__).resolve().parents[1] / "data" / "official" / "Social_Responder_02_Films.xlsm"
        )
        engine = LumaResponseEngine(kb=kb, llm_client=RotatingLLMClient(provider="none", api_keys=[]))
        for stamp, source in (("17:59:00", "SCH0003"), ("18:00:00", "SCH0004")):
            with self.subTest(timestamp=stamp):
                result = engine.process_envelope({
                    "message_id": source,
                    "conversation_id": "workbook-demo",
                    "text": "Tập 3 chiếu lúc mấy giờ?",
                    "timestamp": f"2026-10-06T{stamp}+07:00",
                    "metadata": {"film_id": "FILM001"},
                })
                self.assertEqual(result["action"], "reply")
                self.assertEqual(result["rag_sources"], [source])

    def test_valid_pricing_and_schedule_query(self) -> None:
        res_price = self.engine.process_envelope({
            "type": "event",
            "event_id": "ev-price-1",
            "business_event_id": "biz-price-1",
            "event_time": "2026-12-06T09:30:00+07:00",
            "payload": {
                "message_id": "msg-price-1",
                "conversation_id": "conv-price-1",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Gói LumaPlay VIP giá bao nhiêu một tháng?",
            },
        })
        self.assertEqual(res_price["recommended_action"], "auto_reply")
        self.assertEqual(res_price["action"], "reply")
        self.assertEqual(res_price["citations"], ["KB-PRICE-VIP-2026"])
        self.assertIn("99.000", res_price["answer"])
        self.assertTrue(res_price["verification"]["passed"])
        self.assertGreaterEqual(res_price["confidence"], 0.85)

    def test_time_travel_and_multiturn_coreference(self) -> None:
        # Turn 1 at 09:30 -> schedule V1 (20:00), V2 (10:00 -> 21:00) blocked as FUTURE_LEAK
        turn1 = self.engine.process_envelope({
            "type": "event",
            "event_id": "ev-tt-1",
            "business_event_id": "biz-tt-1",
            "event_time": "2026-12-06T09:30:00+07:00",
            "payload": {
                "message_id": "msg-tt-1",
                "conversation_id": "conv-tt",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Tập 5 phim Ánh Sáng Cuối Mùa chiếu lúc mấy giờ?",
            },
        })
        self.assertEqual(turn1["recommended_action"], "auto_reply")
        self.assertEqual(turn1["citations"], ["SCH-01-05-V1"])
        self.assertIn("20:00", turn1["answer"])
        excluded_1 = {item["source_id"]: item["reason"] for item in turn1["trace"]["retrieval"]["excluded_sources"]}
        self.assertEqual(excluded_1.get("SCH-01-05-V2"), "FUTURE_LEAK")

        # Turn 2 at 10:30 using only "tập đó" -> inherits FILM-01 + Ep 5, gets V2 (21:00)
        turn2 = self.engine.process_envelope({
            "type": "event",
            "event_id": "ev-tt-2",
            "business_event_id": "biz-tt-2",
            "event_time": "2026-12-06T10:30:00+07:00",
            "payload": {
                "message_id": "msg-tt-2",
                "conversation_id": "conv-tt",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Vậy tập đó chiếu mấy giờ?",
            },
        })
        self.assertEqual(turn2["recommended_action"], "auto_reply")
        self.assertEqual(turn2["citations"], ["SCH-01-05-V2"])
        self.assertIn("21:00", turn2["answer"])
        self.assertTrue(turn2["trace"]["resolved_context"]["used_history"])
        excluded_2 = {item["source_id"]: item["reason"] for item in turn2["trace"]["retrieval"]["excluded_sources"]}
        self.assertEqual(excluded_2.get("SCH-01-05-V1"), "EXPIRED")

        # Turn 3 using inline conversation_history string (stateless payload mode)
        turn3 = self.engine.process_envelope({
            "type": "event",
            "event_id": "ev-tt-3",
            "business_event_id": "biz-tt-3",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-tt-3",
                "conversation_id": "conv-stateless",
                "pipeline_stage": "ANALYZED_ONLY",
                "conversation_history": "Khán giả: Phim Đêm Không Ngủ tập 5 khi nào chiếu?",
                "content": "Tập đó phát sóng lúc mấy giờ?",
            },
        })
        self.assertEqual(turn3["recommended_action"], "auto_reply")
        self.assertEqual(turn3["citations"], ["SCH-02-05-V1"])
        self.assertIn("19:30", turn3["answer"])

    def test_expired_or_missing_valid_source_abstains(self) -> None:
        # Expired promo
        res_promo = self.engine.process_envelope({
            "event_id": "ev-exp-1",
            "business_event_id": "biz-exp-1",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-exp-1",
                "conversation_id": "conv-exp-1",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Ưu đãi Black Friday giảm 50% gói VIP còn áp dụng không?",
            },
        })
        self.assertEqual(res_promo["recommended_action"], "handoff")
        self.assertEqual(res_promo["action"], "escalate")
        self.assertEqual(res_promo["citations"], [])
        self.assertLess(res_promo["confidence"], 0.5)
        self.assertTrue(res_promo["verification"]["passed"])

        # Cancelled episode schedule (EP-01-06)
        res_ep6 = self.engine.process_envelope({
            "event_id": "ev-exp-2",
            "business_event_id": "biz-exp-2",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-exp-2",
                "conversation_id": "conv-exp-2",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Tập 6 phim Ánh Sáng Cuối Mùa chiếu lúc mấy giờ?",
            },
        })
        self.assertEqual(res_ep6["recommended_action"], "handoff")
        self.assertEqual(res_ep6["citations"], [])
        self.assertNotIn("20:00", res_ep6["answer"])

    def test_ambiguous_or_missing_context_triggers_clarify(self) -> None:
        res_no_ctx = self.engine.process_envelope({
            "event_id": "ev-amb-1",
            "business_event_id": "biz-amb-1",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-amb-1",
                "conversation_id": "conv-amb-new",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Tập đó chiếu mấy giờ?",
            },
        })
        self.assertEqual(res_no_ctx["recommended_action"], "clarify")
        self.assertEqual(res_no_ctx["citations"], [])

        # Both FILM-01 and FILM-02 have episode 5 -> clarify film
        res_two_films = self.engine.process_envelope({
            "event_id": "ev-amb-2",
            "business_event_id": "biz-amb-2",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-amb-2",
                "conversation_id": "conv-amb-ep5",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Tập 5 chiếu lúc mấy giờ?",
            },
        })
        self.assertEqual(res_two_films["recommended_action"], "clarify")
        self.assertEqual(res_two_films["trace"]["resolved_context"]["ambiguity_reason"], "ambiguous_film_for_episode")

    def test_m4_verifier_blocks_hallucinated_citations_and_facts(self) -> None:
        # 1. Fake non-existent citation ID
        fake_cite_engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=FakeLLMClient({
                "answer": "Gói VIP giá 99.000đ/tháng.",
                "citations": ["FAKE-SOURCE-999"],
                "confidence": 0.99,
                "recommended_action": "auto_reply",
            }),
        )
        res1 = fake_cite_engine.process_envelope({
            "content": "Gói VIP giá bao nhiêu?",
            "event_time": "2026-12-06T11:00:00+07:00",
        })
        self.assertFalse(res1["verification"]["passed"])
        self.assertFalse(res1["verification"]["checks"]["citations_exist"])
        self.assertEqual(res1["recommended_action"], "handoff")
        self.assertEqual(res1["citations"], [])

        # 2. Expired citation ID (KB-PRICE-VIP-OLD)
        expired_cite_engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=FakeLLMClient({
                "answer": "Gói VIP giá 79.000đ/tháng.",
                "citations": ["KB-PRICE-VIP-OLD"],
                "confidence": 0.95,
                "recommended_action": "auto_reply",
            }),
        )
        res2 = expired_cite_engine.process_envelope({
            "content": "Gói VIP giá bao nhiêu?",
            "event_time": "2026-12-06T11:00:00+07:00",
        })
        self.assertFalse(res2["verification"]["passed"])
        self.assertFalse(res2["verification"]["checks"]["citations_valid_at_time"])
        self.assertEqual(res2["recommended_action"], "handoff")

        # 3. Valid citation ID but fabricated price in answer (999.000đ)
        bad_fact_engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=FakeLLMClient({
                "answer": "Gói VIP giá 999.000đ/tháng.",
                "citations": ["KB-PRICE-VIP-2026"],
                "confidence": 0.95,
                "recommended_action": "auto_reply",
            }),
        )
        res3 = bad_fact_engine.process_envelope({
            "content": "Gói VIP giá bao nhiêu?",
            "event_time": "2026-12-06T11:00:00+07:00",
        })
        self.assertFalse(res3["verification"]["passed"])
        self.assertFalse(res3["verification"]["checks"]["facts_consistent"])
        self.assertEqual(res3["recommended_action"], "handoff")

    def test_ws_filtering_idempotency_and_live_kb_ingestion(self) -> None:
        # Non-ANALYZED_ONLY must be ignored
        ignored = self.engine.process_envelope({
            "event_id": "ev-raw-1",
            "business_event_id": "biz-raw-1",
            "payload": {"pipeline_stage": "RAW_INGESTED", "content": "Gói VIP giá bao nhiêu?"},
        })
        self.assertEqual(ignored["action"], "ignore")
        self.assertEqual(ignored["status"], "ignored_stage")

        # Retry with different event_id but same business_event_id -> idempotent_hit == True
        first = self.engine.process_envelope({
            "event_id": "ev-retry-1",
            "business_event_id": "biz-retry-same",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-retry-1",
                "conversation_id": "conv-retry",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Gói Tiêu Chuẩn giá bao nhiêu?",
            },
        })
        self.assertFalse(first["idempotent_hit"])

        retry = self.engine.process_envelope({
            "event_id": "ev-retry-2",
            "business_event_id": "biz-retry-same",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "message_id": "msg-retry-1",
                "conversation_id": "conv-retry",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Gói Tiêu Chuẩn giá bao nhiêu?",
            },
        })
        self.assertTrue(retry["idempotent_hit"])
        self.assertEqual(retry["citations"], first["citations"])

        # Live KB ingestion via WebSocket envelope
        ingest_film = self.engine.process_envelope({
            "type": "films",
            "payload": {"film_id": "FILM-99", "title": "Chân Trời Mới", "status": "active"},
        })
        self.assertEqual(ingest_film["status"], "kb_ingested")
        ingest_sched = self.engine.process_envelope({
            "table": "schedule_history",
            "payload": {
                "schedule_id": "SCH-99-01",
                "film_id": "FILM-99",
                "episode_number": 1,
                "air_time": "2026-12-06T22:15:00+07:00",
                "announced_at": "2026-12-06T08:00:00+07:00",
                "effective_from": "2026-12-06T08:00:00+07:00",
                "status": "active",
            },
        })
        self.assertEqual(ingest_sched["status"], "kb_ingested")

        ans = self.engine.process_envelope({
            "event_id": "ev-newfilm-1",
            "business_event_id": "biz-newfilm-1",
            "event_time": "2026-12-06T11:00:00+07:00",
            "payload": {
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Tập 1 phim Chân Trời Mới mấy giờ chiếu?",
            },
        })
        self.assertEqual(ans["citations"], ["SCH-99-01"])
        self.assertIn("22:15", ans["answer"])

    def test_streaming_pipeline_and_dashboard_http_integration(self) -> None:
        # 1. Synapse streaming batch compatibility
        messages = [
            {
                "message_id": "stream-m1",
                "conversation_id": "stream-conv-1",
                "text": "Gói VIP giá bao nhiêu?",
                "timestamp": "2026-12-06T11:00:00+07:00",
                "metadata": {},
            }
        ]
        with patch("services.ai_engine.get_default_engine", return_value=self.engine):
            results = process_batch(
                messages,
                workers=1,
                process=lambda m: process_message(m, lambda msg, _a: respond(msg), RateLimiter(0), 0, 0, lambda _e: None),
            )
        route, payload = results[0]
        self.assertEqual(route, "responses")
        self.assertEqual(payload["action"], "reply")
        self.assertIn("KB-PRICE-VIP-2026", payload["rag_sources"])

        # 2. Dashboard HTTP POST /api/respond & GET /api/kb/summary
        with TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dash.sqlite3"
            engine = LumaResponseEngine(kb=self.kb, llm_client=RotatingLLMClient(provider="none", api_keys=[]), db_path=db_path)
            receiver = TrackReceiver(db_path, engine=engine)
            with ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler) as server:
                server.receiver = receiver
                server.engine = engine
                port = server.server_port
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/kb/summary", timeout=3) as r:
                        summary = json.load(r)
                    self.assertGreaterEqual(summary["kb"]["total_records"], 15)

                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/respond",
                        data=json.dumps({
                            "content": "Tập 5 phim Ánh Sáng Cuối Mùa chiếu lúc mấy giờ?",
                            "conversation_id": "http-conv-1",
                            "event_time": "2026-12-06T09:30:00+07:00",
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=3) as r:
                        out = json.load(r)
                    self.assertEqual(out["citations"], ["SCH-01-05-V1"])
                    self.assertIn("20:00", out["answer"])
                finally:
                    server.shutdown()

    def test_ollama_provider_native_api_and_think_stripping(self) -> None:
        captured_requests: list[dict] = []

        class MockOllamaHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                captured_requests.append({"path": self.path, "body": body})
                reply_content = (
                    "<think>checking evidence...</think>"
                    '{"answer": "Gói LumaPlay VIP hiện có giá 99.000đ/tháng.", '
                    '"citations": ["KB-PRICE-VIP-2026"], "confidence": 0.96, '
                    '"recommended_action": "auto_reply"}'
                )
                payload = json.dumps({"message": {"role": "assistant", "content": reply_content}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args) -> None:
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), MockOllamaHandler) as ollama_srv:
            port = ollama_srv.server_port
            t = threading.Thread(target=ollama_srv.serve_forever, daemon=True)
            t.start()
            try:
                client = RotatingLLMClient(
                    provider="ollama",
                    model="qwen3:8b",
                    base_url=f"http://127.0.0.1:{port}/v1",
                    timeout=5.0,
                )
                engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=client,
            embed_client=OllamaEmbeddingClient(enabled=False),
        )
                out = engine.process_envelope({
                    "content": "Gói LumaPlay VIP giá bao nhiêu?",
                    "event_time": "2026-12-06T11:00:00+07:00",
                })
            finally:
                ollama_srv.shutdown()

        self.assertEqual(len(captured_requests), 1)
        self.assertEqual(captured_requests[0]["path"], "/api/chat")
        self.assertFalse(captured_requests[0]["body"]["think"])
        self.assertFalse(captured_requests[0]["body"]["stream"])
        self.assertEqual(captured_requests[0]["body"]["format"], "json")
        self.assertEqual(out["trace"]["generation_mode"], "llm:ollama")
        self.assertEqual(out["recommended_action"], "auto_reply")
        self.assertEqual(out["citations"], ["KB-PRICE-VIP-2026"])
        self.assertTrue(out["verification"]["passed"])
        self.assertIsNone(client.status()["last_error"])

    def test_gemini_key_rotation_on_error_and_aq_prefix(self) -> None:
        seen_urls: list[str] = []

        def fake_urlopen(req, timeout=0):  # noqa: ARG001
            seen_urls.append(req.full_url)
            if len(seen_urls) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
            payload = json.dumps({
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": '{"answer": "Gói VIP giá 99.000đ/tháng.", "citations": ["KB-1"], "confidence": 0.95, "recommended_action": "auto_reply"}'
                        }]
                    }
                }]
            }).encode("utf-8")
            return io.BytesIO(payload)

        client = RotatingLLMClient(
            provider="auto",
            api_keys=["AQ.firstKey", "AIzaSecondKey"],
            timeout=5.0,
        )
        self.assertEqual(client.provider, "gemini")
        self.assertEqual(client.model, "gemini-3.5-flash-lite")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            out = client.generate_json("sys", "user")

        self.assertIsNotNone(out)
        self.assertEqual(out["citations"], ["KB-1"])
        self.assertEqual(len(seen_urls), 2)
        self.assertIn("key=AQ.firstKey", seen_urls[0])
        self.assertIn("key=AIzaSecondKey", seen_urls[1])
        self.assertEqual(client.last_provider, "gemini")
        self.assertIsNone(client.status()["last_error"])

    def test_gemini_exhausted_falls_back_to_local_ollama(self) -> None:
        ollama_calls: list[str] = []

        def fake_urlopen(req, timeout=0):  # noqa: ARG001
            if "generativelanguage.googleapis.com" in req.full_url:
                raise urllib.error.HTTPError(req.full_url, 429, "Quota Exceeded", {}, None)
            ollama_calls.append(req.full_url)
            payload = json.dumps({
                "message": {
                    "role": "assistant",
                    "content": '{"answer": "Gói LumaPlay VIP hiện có giá 99.000đ/tháng.", "citations": ["KB-PRICE-VIP-2026"], "confidence": 0.95, "recommended_action": "auto_reply"}',
                }
            }).encode("utf-8")
            return io.BytesIO(payload)

        client = RotatingLLMClient(
            provider="gemini",
            api_keys=["AQ.k1", "AIzaK2"],
            fallback_base_url="http://127.0.0.1:11434",
            fallback_model="qwen2.5:7b",
            timeout=5.0,
        )
        engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=client,
            embed_client=OllamaEmbeddingClient(enabled=False),
        )
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            out = engine.process_envelope({
                "content": "Gói LumaPlay VIP giá bao nhiêu?",
                "event_time": "2026-12-06T11:00:00+07:00",
            })

        self.assertEqual(len(ollama_calls), 1)
        self.assertTrue(ollama_calls[0].endswith("/api/chat"))
        self.assertEqual(out["trace"]["generation_mode"], "llm:ollama")
        self.assertEqual(out["citations"], ["KB-PRICE-VIP-2026"])
        self.assertTrue(out["verification"]["passed"])


class OfficialWorkbookAndPolicyTests(unittest.TestCase):
    """Tests against official BTC .xlsm workbooks, policies, API contract, and latency."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.kb = KnowledgeBase.load_default()

    def setUp(self) -> None:
        self.engine = LumaResponseEngine(kb=self.kb, llm_client=RotatingLLMClient(provider="none", api_keys=[]))

    def test_official_workbooks_loaded_and_multiturn_fast(self) -> None:
        summary = self.kb.summary()
        self.assertEqual(summary["counts"]["films"], 540)
        self.assertEqual(summary["counts"]["qa"], 18)  # 4 section headers skipped
        self.assertGreater(summary["aux_counts"]["social_profiles"], 0)

        # Turn 1: 17:59 -> SCH0003 (19:00 09/10/2026), SCH0004 blocked as FUTURE_LEAK
        t1 = self.engine.process_envelope({
            "type": "event",
            "run_id": "run-official-1",
            "event_id": "ev-fg-1",
            "business_event_id": "biz-fg-1",
            "event_time": "2026-10-06T17:59:00+07:00",
            "payload": {
                "message_id": "msg-fg-1",
                "conversation_id": "conv-fg",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Frost & Glow tập 3 chiếu lúc mấy giờ?",
                "created_at": "2026-10-06T17:59:00+07:00",
            },
        })
        self.assertEqual(t1["action"], "reply")
        self.assertEqual(t1["rag_sources"], ["SCH0003"])
        self.assertIn("09/10/2026", t1["reply_text"])
        self.assertLess(t1["latency_ms"], 100)

        # Turn 2: 18:05 follow-up "tập đó" -> SCH0004 (19:00 10/10/2026)
        t2 = self.engine.process_envelope({
            "type": "event",
            "run_id": "run-official-1",
            "event_id": "ev-fg-2",
            "business_event_id": "biz-fg-2",
            "event_time": "2026-10-06T18:05:00+07:00",
            "payload": {
                "message_id": "msg-fg-2",
                "conversation_id": "conv-fg",
                "pipeline_stage": "ANALYZED_ONLY",
                "content": "Vậy tập đó chiếu mấy giờ?",
                "created_at": "2026-10-06T18:05:00+07:00",
            },
        })
        self.assertEqual(t2["action"], "reply")
        self.assertEqual(t2["rag_sources"], ["SCH0004"])
        self.assertIn("10/10/2026", t2["reply_text"])
        self.assertLess(t2["latency_ms"], 100)

    def test_official_pricing_promo_time_travel_and_error_codes(self) -> None:
        r_plus = self.engine.process_envelope({
            "message_id": "m-plus",
            "conversation_id": "c-plus",
            "text": "Gói PLUS giá bao nhiêu?",
            "timestamp": "2026-10-06T10:00:00+07:00",
        })
        self.assertEqual(r_plus["rag_sources"], ["KB0004"])
        self.assertIn("129.000", r_plus["reply_text"])

        # THU20 during active period (Sep 20) vs expired period (Oct 5)
        r_thu_sep = self.engine.process_envelope({
            "message_id": "m-thu-sep",
            "conversation_id": "c-thu",
            "text": "Mã THU20 còn dùng được không?",
            "timestamp": "2026-09-20T10:00:00+07:00",
        })
        self.assertEqual(r_thu_sep["rag_sources"], ["KB0007"])

        r_thu_oct = self.engine.process_envelope({
            "message_id": "m-thu-oct",
            "conversation_id": "c-thu",
            "text": "Mã THU20 còn dùng được vào tháng 10 không?",
            "timestamp": "2026-10-05T10:00:00+07:00",
        })
        self.assertEqual(r_thu_oct["rag_sources"], ["KB0008"])
        excluded = {e["source_id"]: e["reason"] for e in r_thu_oct["trace"]["retrieval"]["excluded_sources"]}
        self.assertEqual(excluded.get("KB0007"), "EXPIRED")

        r_e103 = self.engine.process_envelope({
            "message_id": "m-e103",
            "conversation_id": "c-e103",
            "text": "Mình bị lỗi E103 không xem được phim",
            "timestamp": "2026-10-06T10:00:00+07:00",
        })
        self.assertEqual(r_e103["rag_sources"], ["KB0024"])

    def test_policies_contract_fields_and_run_scoped_idempotency(self) -> None:
        # POL011: Spam -> ignore
        r_spam = self.engine.process_envelope({
            "message_id": "m-spam",
            "text": "Quảng cáo vay tiền online lãi suất thấp inbox ngay",
            "timestamp": "2026-10-06T10:00:00+07:00",
        })
        self.assertEqual(r_spam["action"], "ignore")
        self.assertEqual(r_spam["reply_text"], "")

        # POL006: Legal -> escalate with reason
        r_legal = self.engine.process_envelope({
            "message_id": "m-legal",
            "text": "Phim này vi phạm bản quyền của bên tôi, sẽ kiện!",
            "timestamp": "2026-10-06T10:00:00+07:00",
        })
        self.assertEqual(r_legal["action"], "escalate")
        self.assertEqual(r_legal["escalation_reason"], "legal_or_copyright_policy")

        # POL003: Security -> escalate without asking OTP
        r_sec = self.engine.process_envelope({
            "message_id": "m-sec",
            "text": "Tài khoản của mình bị hack chiếm quyền truy cập!",
            "timestamp": "2026-10-06T10:00:00+07:00",
        })
        self.assertEqual(r_sec["action"], "escalate")
        self.assertEqual(r_sec["escalation_reason"], "security_or_privacy_policy")

        # Contract Section 3: clarify -> action="reply" & intent="clarification"
        r_clarify = self.engine.process_envelope({
            "message_id": "m-clarify",
            "conversation_id": "c-clarify-new",
            "text": "Tập đó chiếu mấy giờ?",
            "timestamp": "2026-10-06T10:00:00+07:00",
        })
        self.assertEqual(r_clarify["action"], "reply")
        self.assertEqual(r_clarify["intent"], "clarification")
        self.assertEqual(r_clarify["rag_sources"], ["POL010"])
        self.assertIsNone(r_clarify["escalation_reason"])

        # POL007 (>350 chars) & AUTO001 (confidence < 0.90) blocked by M4 Verifier
        overlong_engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=FakeLLMClient({
                "answer": "Gói PLUS giá 129.000đ/tháng. " + ("Chi tiết quyền lợi xem phim. " * 15),
                "citations": ["KB0004"],
                "confidence": 0.95,
                "recommended_action": "auto_reply",
            }),
        )
        r_long = overlong_engine.process_envelope({
            "content": "Gói PLUS giá bao nhiêu?",
            "created_at": "2026-10-06T10:00:00+07:00",
        })
        self.assertFalse(r_long["verification"]["checks"]["length_compliant"])
        self.assertEqual(r_long["action"], "escalate")

        low_conf_engine = LumaResponseEngine(
            kb=self.kb,
            llm_client=FakeLLMClient({
                "answer": "Gói PLUS giá 129.000đ/tháng.",
                "citations": ["KB0004"],
                "confidence": 0.72,
                "recommended_action": "auto_reply",
            }),
        )
        r_low = low_conf_engine.process_envelope({
            "content": "Gói PLUS giá bao nhiêu?",
            "created_at": "2026-10-06T10:00:00+07:00",
        })
        self.assertFalse(r_low["verification"]["checks"]["confidence_threshold"])
        self.assertEqual(r_low["action"], "escalate")
        self.assertEqual(r_low["escalation_reason"], "low_confidence")

        # created_at overrides event_time + (run_id, business_event_id) isolation across runs
        r_run1 = self.engine.process_envelope({
            "run_id": "run-A",
            "event_id": "ev-run-a",
            "business_event_id": "biz-shared",
            "event_time": "2026-10-06T18:30:00+07:00",
            "payload": {
                "message_id": "msg-run-a",
                "film_id": "FILM001",
                "pipeline_stage": "ANALYZED_ONLY",
                "created_at": "2026-10-06T17:59:00+07:00",
                "content": "Tập 3 chiếu lúc mấy giờ?",
            },
        })
        self.assertEqual(r_run1["rag_sources"], ["SCH0003"])
        self.assertFalse(r_run1["idempotent_hit"])

        r_run2 = self.engine.process_envelope({
            "run_id": "run-B",
            "event_id": "ev-run-b",
            "business_event_id": "biz-shared",
            "event_time": "2026-10-06T18:30:00+07:00",
            "payload": {
                "message_id": "msg-run-b",
                "film_id": "FILM001",
                "pipeline_stage": "ANALYZED_ONLY",
                "created_at": "2026-10-06T18:05:00+07:00",
                "content": "Tập 3 chiếu lúc mấy giờ?",
            },
        })
        self.assertEqual(r_run2["rag_sources"], ["SCH0004"])
        self.assertFalse(r_run2["idempotent_hit"])

    def test_out_of_scope_trending_ranking_abstains(self) -> None:
        for query in ("phim gì đang hot", "phim nào nhiều người xem nhất hiện nay?"):
            with self.subTest(query=query):
                res = self.engine.process_envelope({
                    "content": query,
                    "created_at": "2026-10-06T10:00:00+07:00",
                })
                self.assertEqual(res["action"], "escalate")
                self.assertEqual(res["rag_sources"], [])
                self.assertEqual(res["escalation_reason"], "no_valid_source")
                self.assertLess(res["confidence"], 0.5)

    def test_film_trends_use_deduplicated_track_data_at_question_time(self) -> None:
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "track.sqlite3"

            def event(key, film, platform, created, sentiment="positive", environment="OFFICIAL"):
                return json.dumps({
                    "type": "event", "track_id": "track_2", "environment": environment, "business_event_id": key,
                    "payload": {
                        "pipeline_stage": "ANALYZED_ONLY", "film_id": film, "platform": platform,
                        "created_at": created, "sentiment": sentiment,
                    },
                })

            early = "2026-10-26 15:00:00"
            frame = event("one", "FILM002", "youtube", early)
            later = event("future", "FILM001", "youtube", "2026-10-28 09:00:00")
            frames = [
                frame, frame, later,
                event("demo", "FILM001", "youtube", early, environment="DEMO"),
                event("complaint", "FILM003", "tiktok", early, sentiment="negative"),
            ]
            with closing(sqlite3.connect(archive)) as db, db:
                db.execute("CREATE TABLE track_events (id INTEGER PRIMARY KEY, envelope TEXT, received_at TEXT)")
                db.executemany("INSERT INTO track_events (envelope) VALUES (?)", [(row,) for row in frames])

            self.engine.trend_archive = archive
            now = "2026-10-27 12:24:22"

            def ask(text):
                return self.engine.process_envelope({"content": text, "created_at": now, "film_id": "FILM001"})

            hot = ask("Phim nào hiện nnay đang hot nhất?")
            self.assertEqual(hot["action"], "reply")
            self.assertIn("Chuyến Xe Cuối dẫn đầu với 1 bình luận tích cực", hot["answer"])
            self.assertTrue(hot["guardrail_passed"])
            self.assertIsNone(hot["trace"]["resolved_context"]["film_id"])
            citation = hot["rag_sources"][0]
            self.assertEqual(resolve_trend_source(citation, archive, self.kb)["answer"], hot["answer"])

            tiktok = ask("Phim nào bị chê nhiều nhất hôm qua trên TikTok?")
            self.assertIn("Thành Phố Không Ngủ dẫn đầu với 1 bình luận tiêu cực", tiktok["answer"])
            self.assertIn("100.0% (1/1)", ask("Phim nào có tỷ lệ tích cực cao nhất?")["answer"])
            self.assertIn("1 bình luận", ask("Phim được thảo luận nhiều nhất trên YouTube?")["answer"])
            self.assertEqual(ask("Phim nào hot nhất hôm nay?")["action"], "escalate")
            self.assertEqual(ask("Phim nào hot nhất trên Instagram?")["intent"], "clarification")
            self.assertIn("chưa có thống kê lượt xem", ask("Phim nào nhiều lượt xem nhất?")["answer"])
            self.assertIn("chưa có bảng xếp hạng theo sao", ask("Phim nào được 5 sao nhiều nhất?")["answer"])

    def test_film_id_general_schedule_movie_fallback_and_intents(self) -> None:
        # Movie FILM401 ("phim này khi nào chiếu") resolves release_at + KB2684 instead of asking for film/episode
        r_m401 = self.engine.process_envelope({
            "message_id": "m-401",
            "film_id": "FILM401",
            "text": "phim này khi nào chiếu",
            "timestamp": "2026-10-01T09:08:12+07:00",
        })
        self.assertEqual(r_m401["action"], "reply")
        self.assertEqual(r_m401["rag_sources"], ["KB2684"])
        self.assertIn("phim lẻ", r_m401["reply_text"].lower())
        self.assertIn("04/09/2026", r_m401["reply_text"])
        self.assertTrue(r_m401["guardrail_passed"])

        # Movie FILM032 ("Cho mình hỏi tập mới ra thứ mấy ạ?") resolves KB0057 cleanly
        r_m032 = self.engine.process_envelope({
            "message_id": "m-032",
            "film_id": "FILM032",
            "text": "Cho mình hỏi tập mới ra thứ mấy ạ?",
            "timestamp": "2026-10-22T12:29:00+07:00",
        })
        self.assertEqual(r_m032["action"], "reply")
        self.assertEqual(r_m032["rag_sources"], ["KB0057"])
        self.assertIn("phim lẻ", r_m032["reply_text"].lower())
        self.assertTrue(r_m032["guardrail_passed"])

        # Series FILM001 ("phim này khi nào chiếu") resolves Schedule_History without asking clarify
        r_s001 = self.engine.process_envelope({
            "message_id": "m-001",
            "film_id": "FILM001",
            "text": "phim này khi nào chiếu",
            "timestamp": "2026-09-28T16:15:32+07:00",
        })
        self.assertEqual(r_s001["action"], "reply")
        self.assertIn("SCH0001", r_s001["rag_sources"])
        self.assertTrue(r_s001["guardrail_passed"])

        # Film package tier question ("Gói thấp nhất mở được Người thợ Cửa Lạch là gói gì ạ?") -> KB2474 PLUS
        r_tier = self.engine.process_envelope({
            "message_id": "m-371",
            "film_id": "FILM371",
            "text": "Gói thấp nhất mở được Người thợ Cửa Lạch là gói gì ạ?",
            "timestamp": "2026-09-26T19:36:53+07:00",
        })
        self.assertEqual(r_tier["action"], "reply")
        self.assertEqual(r_tier["rag_sources"], ["KB2474"])
        self.assertIn("PLUS", r_tier["reply_text"])

        # Analyzed BTC spam=True flag -> ignore immediately
        r_spam_flag = self.engine.process_envelope({
            "type": "event",
            "payload": {
                "message_id": "m-spam-flag",
                "film_id": "FILM011",
                "content": "nhan qua nhan qua nhan qua",
                "topic": "spam",
                "spam": True,
                "pipeline_stage": "ANALYZED_ONLY",
                "created_at": "2026-10-16T18:27:40+07:00",
            },
        })
        self.assertEqual(r_spam_flag["action"], "ignore")
        self.assertEqual(r_spam_flag["reply_text"], "")

        # Movie post thread follow-ups on upgrade & expired promo code must NOT hijack to movie catalog
        r_upgrade = self.engine.process_envelope({
            "type": "event",
            "payload": {
                "message_id": "m-upgrade-cine-plus",
                "conversation_id": "POST00027",
                "film_id": "FILM025",
                "topic": "subscription",
                "content": "Mình muốn nâng từ CINE lên PLUS",
                "pipeline_stage": "ANALYZED_ONLY",
                "created_at": "2026-10-27T10:49:03+07:00",
            },
        })
        self.assertEqual(r_upgrade["action"], "reply")
        self.assertTrue(any(cid in r_upgrade["rag_sources"] for cid in ("KB0003", "KB0004")))
        self.assertNotIn("phim lẻ", r_upgrade["reply_text"].lower())

        # Promo code follow-up in same thread inherits THU20 context & cites KB0008 (expired after 30/09)
        self.engine.process_envelope({
            "type": "event",
            "payload": {
                "message_id": "m-promo-prev",
                "conversation_id": "POST00027-promo",
                "film_id": "FILM025",
                "topic": "promotion",
                "content": "Mã THU20 còn dùng được không ạ?",
                "pipeline_stage": "ANALYZED_ONLY",
                "created_at": "2026-10-27T23:52:01+07:00",
            },
        })
        r_promo_fu = self.engine.process_envelope({
            "type": "event",
            "payload": {
                "message_id": "m-promo-fu",
                "conversation_id": "POST00027-promo",
                "film_id": "FILM025",
                "topic": "promotion",
                "content": "Thử mã mà báo hết hạn rồi 😭",
                "pipeline_stage": "ANALYZED_ONLY",
                "created_at": "2026-10-30T16:10:57+07:00",
            },
        })
        self.assertEqual(r_promo_fu["action"], "reply")
        self.assertEqual(r_promo_fu["rag_sources"], ["KB0008"])
        self.assertIn("THU20", r_promo_fu["reply_text"])
        self.assertTrue(r_promo_fu["trace"]["resolved_context"]["used_history"])


class FeedbackAndComplaintTests(unittest.TestCase):
    """Regression tests for positive feedback handling, complaint handoff, and internal/tech KB gating."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = LumaResponseEngine(
            kb=KnowledgeBase.load_default(),
            llm_client=RotatingLLMClient(provider="none", api_keys=[]),
        )

    def test_positive_feedback_music_compliment_replies_warmly_without_tech_kb(self) -> None:
        msg_with_meta = {
            "message_id": "MSG007474",
            "conversation_id": "POST00226",
            "film_id": "FILM086",
            "topic": "feedback",
            "sentiment": "positive",
            "content": "Đoạn nhạc cuối Mùa nước Bãi Sậy hay quá, mình nghe lại mấy lần.",
            "created_at": "2026-10-01 01:16:56",
        }
        res = self.engine.process_envelope(msg_with_meta)
        self.assertEqual(res["action"], "reply")
        self.assertEqual(res["intent"], "feedback_positive")
        self.assertEqual(res["sentiment"], "positive")
        self.assertTrue(res["guardrail_passed"])
        self.assertEqual(res["rag_sources"], ["KB0479"])
        self.assertIn("Cảm ơn", res["reply_text"])
        self.assertIn("Mùa nước Bãi Sậy", res["reply_text"])
        self.assertNotIn("Video tải chậm", res["reply_text"])
        self.assertLessEqual(len(res["reply_text"]), 350)

        # Also verify when sent directly via interactive chat without topic/sentiment metadata
        res_plain = self.engine.process_envelope({
            "content": "Đoạn nhạc cuối Mùa nước Bãi Sậy hay quá, mình nghe lại mấy lần.",
            "created_at": "2026-10-01 01:16:56",
        })
        self.assertEqual(res_plain["action"], "reply")
        self.assertEqual(res_plain["intent"], "feedback_positive")
        self.assertEqual(res_plain["rag_sources"], ["KB0479"])
        self.assertTrue(res_plain["guardrail_passed"])

    def test_positive_feedback_without_film_cites_platform_kb_not_tech(self) -> None:
        res = self.engine.process_envelope({
            "content": "Nhạc phim hôm nay hay quá, cảm giác xem rất cuốn!",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res["action"], "reply")
        self.assertEqual(res["intent"], "feedback_positive")
        self.assertTrue(res["guardrail_passed"])
        self.assertEqual(res["rag_sources"], ["KB0001"])
        self.assertNotIn("Video tải chậm", res["reply_text"])
        self.assertNotIn("KB0013", res["rag_sources"])

    def test_complaint_escalates_cleanly_without_quoting_brand_guideline(self) -> None:
        cases = [
            {
                "content": "Tại sao chẳng ai trả lời mình vậy?",
                "topic": "complaint",
                "created_at": "2026-09-16 01:52:36",
            },
            {
                "content": "Mình rất thất vọng vì đã liên hệ hỗ trợ về Người thợ Cửa Lạch hai lần rồi.",
                "film_id": "FILM371",
                "created_at": "2026-09-29 18:50:20",
            },
        ]
        for msg in cases:
            with self.subTest(content=msg["content"]):
                res = self.engine.process_envelope(msg)
                self.assertEqual(res["action"], "escalate")
                self.assertEqual(res["intent"], "complaint_review")
                self.assertEqual(res["escalation_reason"], "complaint_human_review")
                self.assertNotIn("KB0020", res["rag_sources"])
                self.assertNotIn("KB0022", res["rag_sources"])
                self.assertNotIn("Lịch sự, ngắn gọn", res["reply_text"])

    def test_negative_feedback_does_not_get_positive_thank_you(self) -> None:
        res = self.engine.process_envelope({
            "content": "Diễn xuất đoạn cuối chưa thuyết phục lắm.",
            "film_id": "FILM086",
            "topic": "feedback",
            "sentiment": "negative",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertNotEqual(res["intent"], "feedback_positive")
        self.assertNotIn("Cảm ơn bạn rất nhiều", res["reply_text"])
        self.assertNotIn("KB0013", res["rag_sources"])
        self.assertNotIn("KB0020", res["rag_sources"])

    def test_off_topic_chatter_and_non_lumaplay_questions_reply_out_of_scope(self) -> None:
        cases = [
            {
                "content": "Bên mình có hỗ trợ mua vàng ko",
                "film_id": "FILM338",
                "created_at": "2026-09-20 19:33:16",
            },
            {
                "content": "Mọi người ăn trưa món gì vậy?",
                "topic": "other",
                "film_id": "FILM151",
                "created_at": "2026-09-15 08:49:35",
            },
            {
                "content": "Hôm nay ở chỗ mọi người có mưa không?",
                "topic": "other",
                "film_id": "FILM511",
                "created_at": "2026-09-15 15:19:26",
            },
            {
                "content": "Thủ đô của Pháp là gì?",
                "created_at": "2026-10-01 12:00:00",
            },
        ]
        for msg in cases:
            with self.subTest(content=msg["content"]):
                res = self.engine.process_envelope(msg)
                self.assertEqual(res["action"], "reply")
                self.assertEqual(res["intent"], "off_topic")
                self.assertEqual(res["rag_sources"], ["KB0001"])
                self.assertTrue(res["guardrail_passed"])
                self.assertIn("không liên quan", res["reply_text"].lower())

        # Before KB0001 effective date (2026-09-01), off-topic still gives off-topic notice without invalid citation
        early = self.engine.process_envelope({
            "content": "Bên mình có hỗ trợ mua vàng ko",
            "created_at": "2026-08-01 10:00:00",
        })
        self.assertEqual(early["action"], "escalate")
        self.assertEqual(early["intent"], "off_topic")
        self.assertEqual(early["rag_sources"], [])
        self.assertEqual(early["escalation_reason"], "off_topic")
        self.assertIn("không liên quan", early["reply_text"].lower())

    def test_content_request_subtitles_and_season2_abstain_without_schedule_or_legal_leak(self) -> None:
        cases = [
            {
                "content": "Ad có thể bổ sung phụ đề tiếng Nhật cho Bản vẽ Dốc Gió được không?",
                "film_id": "FILM513",
                "topic": "content_request",
                "created_at": "2026-09-18 23:12:01",
            },
            {
                "content": "Ad có thể bổ sung phụ đề tiếng Nhật cho Bản vẽ Dốc Gió được không?",
                "film_id": "FILM513",
                "created_at": "2026-09-18 23:12:01",
            },
            {
                "content": "Bao giờ có phần 2 vậy ạ?",
                "film_id": "FILM513",
                "created_at": "2026-09-20 12:00:00",
            },
            {
                "content": "Cho thêm phim tài liệu đi ạ",
                "created_at": "2026-09-20 12:00:00",
            },
        ]
        for msg in cases:
            with self.subTest(content=msg["content"]):
                res = self.engine.process_envelope(msg)
                self.assertEqual(res["action"], "escalate")
                self.assertEqual(res["intent"], "content_request")
                self.assertEqual(res["rag_sources"], [])
                self.assertNotIn("KB0023", res["rag_sources"])
                self.assertNotIn("SCH2926", res["rag_sources"])
                self.assertNotIn("Lịch phát sóng", res["reply_text"])

    def test_spam_inbox_gift_without_flag_still_ignored(self) -> None:
        res = self.engine.process_envelope({
            "content": "Nhận quà liền tay 🎁 inbox ngay ngay ngay!!!",
            "film_id": "FILM513",
            "created_at": "2026-09-21 08:59:21",
        })
        self.assertEqual(res["action"], "ignore")
        self.assertEqual(res["intent"], "spam")
        self.assertEqual(res["reply_text"], "")

    def test_general_questions_without_kb_do_not_mismatch_promo_or_frost_qa(self) -> None:
        for text in ("Trên nền tảng có phụ đề tiếng Việt chứ?", "Có bản thuyết minh không ạ?"):
            with self.subTest(text=text):
                res = self.engine.process_envelope({
                    "content": text,
                    "topic": "general_question",
                    "created_at": "2026-10-01 12:00:00",
                })
                self.assertEqual(res["action"], "escalate")
                self.assertEqual(res["rag_sources"], [])

    def test_followup_praise_without_metadata_classifies_positive_sentiment_and_inherits_film(self) -> None:
        conv_id = "POST00479-praise"
        self.engine.process_envelope({
            "message_id": "m-479-q1",
            "conversation_id": conv_id,
            "film_id": "FILM339",
            "content": "Lịch phát tập 3 của Quán nhỏ Cồn Mận là khi nào vậy?",
            "created_at": "2026-09-25 01:17:00",
        })
        for idx, praise in enumerate(("phim hay quá ta", "Phim cuốn quá!", "Nhạc phim đẹp quá 🥹")):
            with self.subTest(praise=praise):
                res = self.engine.process_envelope({
                    "message_id": f"m-479-praise-{idx}",
                    "conversation_id": conv_id,
                    "content": praise,
                    "created_at": "2026-09-25 01:17:35",
                })
                self.assertEqual(res["action"], "reply")
                self.assertEqual(res["intent"], "feedback_positive")
                self.assertEqual(res["sentiment"], "positive")
                self.assertEqual(res["rag_sources"], ["KB2247"])
                self.assertEqual(res["trace"]["resolved_context"]["film_id"], "FILM339")
                self.assertIn("Quán nhỏ Cồn Mận", res["reply_text"])
                self.assertNotIn("KB0012", res["rag_sources"])

    def test_film_name_query_and_audit_edge_cases(self) -> None:
        # "Phim này tên gì" with explicit/thread film_id returns exact film title + KB citation
        res_name = self.engine.process_envelope({
            "content": "Phim này tên gì",
            "film_id": "FILM086",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_name["action"], "reply")
        self.assertEqual(res_name["intent"], "film_information")
        self.assertEqual(res_name["rag_sources"], ["KB0479"])
        self.assertIn("Mùa nước Bãi Sậy", res_name["reply_text"])

        # "Phim này tên gì" with no film in context clarifies cleanly
        res_name_empty = self.engine.process_envelope({
            "content": "Phim này tên gì",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_name_empty["action"], "reply")
        self.assertEqual(res_name_empty["intent"], "clarification")
        self.assertEqual(res_name_empty["rag_sources"], ["POL010"])

        # Film titles containing "Đồi Chè" must not hijack to film_feedback_stats ("chê")
        res_dc = self.engine.process_envelope({
            "content": "@LumaPlay Lịch phát tập 2 của Quán nhỏ Đồi Chè là khi nào?",
            "film_id": "FILM365",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_dc["action"], "reply")
        self.assertEqual(res_dc["rag_sources"], ["SCH1795"])

        res_dc_v502 = self.engine.process_envelope({
            "content": "Đang xem Chiếc cầu Đồi Chè trên TV thì hiện V502, bực ghê.",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_dc_v502["action"], "reply")
        self.assertEqual(res_dc_v502["rag_sources"], ["KB0025"])

        # Explicit film title in text beats background post film_id
        res_fg = self.engine.process_envelope({
            "content": "Frost & Glow tap 3 hom nay khong thay, lich dau?",
            "film_id": "FILM008",
            "created_at": "2026-10-10 12:00:00",
        })
        self.assertEqual(res_fg["action"], "reply")
        self.assertEqual(res_fg["rag_sources"], ["SCH0004"])
        self.assertIn("Frost & Glow", res_fg["reply_text"])

        # "Cho xin bang gia moi nhat" retrieves pricing KB0006, not cancellation KB0011
        res_price = self.engine.process_envelope({
            "content": "Cho xin bang gia moi nhat",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_price["action"], "reply")
        self.assertEqual(res_price["rag_sources"][0], "KB0006")
        self.assertNotIn("KB0011", res_price["rag_sources"])

        # Spoiler reminder cites POL005, not THU20 promo KB0008
        res_spoil = self.engine.process_envelope({
            "content": "Đừng kể hết đoạn cuối Bức ảnh Bãi Sậy ở đây nha, mình mới xem được nửa phim.",
            "film_id": "FILM346",
            "topic": "spoiler",
            "created_at": "2026-10-01 21:27:06",
        })
        self.assertEqual(res_spoil["action"], "reply")
        self.assertEqual(res_spoil["rag_sources"], ["POL005"])
        self.assertNotIn("KB0008", res_spoil["rag_sources"])

        # "Ai đang xem điểm danh nàoooo" stays off_topic (not misclassified as positive praise)
        for text in ("Ai đang xem điểm danh nàoooo", "Ai dang xem diem danh naoooo"):
            with self.subTest(text=text):
                res_att = self.engine.process_envelope({
                    "content": text,
                    "topic": "other",
                    "film_id": "FILM018",
                    "created_at": "2026-10-01 12:00:00",
                })
                self.assertEqual(res_att["intent"], "off_topic")
                self.assertEqual(res_att["rag_sources"], ["KB0001"])

        # "Phim này có mấy tập" answers movie vs series episode count grounded to query time
        res_movie_eps = self.engine.process_envelope({
            "content": "Phim này có mấy tập",
            "film_id": "FILM002",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_movie_eps["action"], "reply")
        self.assertTrue(res_movie_eps["guardrail_passed"])
        self.assertIn("phim lẻ", res_movie_eps["reply_text"].lower())

        res_series_eps = self.engine.process_envelope({
            "content": "Phim này có mấy tập",
            "film_id": "FILM012",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_series_eps["action"], "reply")
        self.assertEqual(res_series_eps["rag_sources"], ["KB0037"])
        self.assertTrue(res_series_eps["guardrail_passed"])
        self.assertIn("5 tập", res_series_eps["reply_text"])

        # "Phim nay tengi" (typo) works, while "Nhạc này tên gì" does NOT falsely answer film name
        res_typo_name = self.engine.process_envelope({
            "content": "Phim nay tengi",
            "film_id": "FILM012",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_typo_name["action"], "reply")
        self.assertIn("Giai Điệu Mưa", res_typo_name["reply_text"])

        res_song_name = self.engine.process_envelope({
            "content": "Nhạc này tên gì",
            "film_id": "FILM086",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertNotIn("Phim này là", res_song_name["reply_text"])

        # Off-topic question posted under a film thread still returns off_topic notice
        res_dog = self.engine.process_envelope({
            "content": "Bạn có bán chó ko",
            "film_id": "FILM086",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_dog["action"], "reply")
        self.assertEqual(res_dog["intent"], "off_topic")
        self.assertIn("không liên quan", res_dog["reply_text"].lower())

        # Mild negative film critique ("Đoạn kết hơi hụt hẫng") triggers empathetic feedback_review
        res_crit = self.engine.process_envelope({
            "content": "Đoạn kết hơi hụt hẫng",
            "film_id": "FILM004",
            "topic": "feedback",
            "sentiment": "negative",
            "created_at": "2026-10-01 12:00:00",
        })
        self.assertEqual(res_crit["intent"], "feedback_review")
        self.assertNotIn("chưa tìm thấy nguồn", res_crit["reply_text"].lower())

    def test_multisource_film_and_latest_episode_rag(self) -> None:
        """Paraphrased film queries & 'Tập mới nhất là gì' resolve via time-aware RAG without keyword brittleness."""
        # 1. Movie (Quán nhỏ Bến Mây) asked about latest episode & plot paraphrases & channel & tier
        res_movie_latest = self.engine.process_envelope({
            "content": "Tập mới nhất là gì",
            "film_id": "FILM321",
            "created_at": "2026-12-06 14:40:31",
        })
        self.assertEqual(res_movie_latest["action"], "reply")
        self.assertIn("KB2124", res_movie_latest["rag_sources"])
        self.assertIn("phim lẻ", res_movie_latest["reply_text"].lower())

        res_plot = self.engine.process_envelope({
            "content": "Phim này kể về cái gì vậy?",
            "film_id": "FILM321",
            "created_at": "2026-12-06 14:40:31",
        })
        self.assertEqual(res_plot["action"], "reply")
        self.assertIn("KB2124", res_plot["rag_sources"])
        self.assertIn("Quán nhỏ Bến Mây", res_plot["reply_text"])

        res_free = self.engine.process_envelope({
            "content": "Mở được bằng gói Free không?",
            "film_id": "FILM321",
            "created_at": "2026-12-06 14:40:31",
        })
        self.assertEqual(res_free["action"], "reply")
        self.assertIn("KB2124", res_free["rag_sources"])

        # 2. Series (Frost & Glow) latest episode strictly respects point-in-time boundaries
        res_series_oct = self.engine.process_envelope({
            "content": "Tập mới nhất là gì",
            "film_id": "FILM001",
            "created_at": "2026-10-01 14:40:31",
        })
        self.assertEqual(res_series_oct["action"], "reply")
        self.assertIn("SCH0002", res_series_oct["rag_sources"])
        self.assertIn("Tập 2", res_series_oct["reply_text"])
        self.assertNotIn("Tập 8", res_series_oct["reply_text"])

        res_series_dec = self.engine.process_envelope({
            "content": "Tập mới nhất là gì",
            "film_id": "FILM001",
            "created_at": "2026-12-06 14:40:31",
        })
        self.assertEqual(res_series_dec["action"], "reply")
        self.assertEqual(res_series_dec["rag_sources"], ["SCH0009"])
        self.assertIn("Tập 8", res_series_dec["reply_text"])

        res_series_early = self.engine.process_envelope({
            "content": "Tập mới nhất là gì",
            "film_id": "FILM001",
            "created_at": "2026-09-17 10:00:00",
        })
        self.assertEqual(res_series_early["action"], "escalate")
        self.assertEqual(res_series_early["rag_sources"], [])

        # 3. Series channel & runtime RAG
        res_channel = self.engine.process_envelope({
            "content": "Xem phim này ở kênh nào?",
            "film_id": "FILM001",
            "created_at": "2026-10-01 14:40:31",
        })
        self.assertEqual(res_channel["action"], "reply")
        self.assertIn("official_app", res_channel["reply_text"])

        res_runtime = self.engine.process_envelope({
            "content": "Thời lượng bao lâu?",
            "film_id": "FILM001",
            "created_at": "2026-10-01 14:40:31",
        })
        self.assertEqual(res_runtime["action"], "reply")
        self.assertTrue(any(s in res_runtime["rag_sources"] for s in ("KB0066", "KB0067")))
        self.assertIn("phút", res_runtime["reply_text"])

        # 4. Out-of-KB facets under a film post abstain cleanly instead of returning unrelated film plot
        for missing_q in (
            "Phim này ai đóng chính vậy?",
            "Có bản thuyết minh không ạ?",
            "Trên nền tảng có phụ đề tiếng Việt chứ?",
        ):
            res_missing = self.engine.process_envelope({
                "content": missing_q,
                "film_id": "FILM001",
                "created_at": "2026-10-01 14:40:31",
            })
            self.assertEqual(res_missing["action"], "escalate", msg=missing_q)
            self.assertEqual(res_missing["rag_sources"], [], msg=missing_q)


if __name__ == "__main__":
    unittest.main()
