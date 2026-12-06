"""Comprehensive test suite for LumaPlay Track 2 AI Response Engine (M1–M4)."""

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from apps.dashboard.__main__ import DashboardHandler
from apps.dashboard.track2 import TrackReceiver
from services.ai_engine import LumaResponseEngine, respond
from services.ai_engine.kb import DEFAULT_MOCK_KB, KnowledgeBase
from services.ai_engine.llm_client import RotatingLLMClient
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
    def setUp(self) -> None:
        self.kb = KnowledgeBase.load_from_json(DEFAULT_MOCK_KB)
        self.engine = LumaResponseEngine(kb=self.kb, llm_client=RotatingLLMClient(provider="none", api_keys=[]))

    def test_official_workbook_schedule_changes_at_cutoff(self) -> None:
        kb = KnowledgeBase.load_default(next(
            (Path(__file__).resolve().parents[1] / "docs").glob("*Social_Responder_02_Films.xlsm")
        ))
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


if __name__ == "__main__":
    unittest.main()
