import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from dashboard_test_auth import sign_in_operator

from services.sync_and_eval import dashboard_api, db as db_mod


class DashboardIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.dash_db = self.tmp_dir / "dashboard.sqlite3"
        self.track_db = self.tmp_dir / "collector.sqlite3"

        with closing(sqlite3.connect(self.track_db)) as conn, conn:
            conn.execute(
                "CREATE TABLE track_events (id INTEGER PRIMARY KEY, source_url TEXT, received_at TEXT, envelope TEXT)"
            )
            conn.execute(
                "CREATE TABLE ai_results (event_row_id INTEGER PRIMARY KEY, business_key TEXT, processed_at TEXT, result_json TEXT)"
            )
            env1 = {
                "type": "event",
                "run_id": "run-1",
                "event_id": "evt-1",
                "business_event_id": "biz-1",
                "sequence_number": 10,
                "event_time": "2026-10-06T17:59:00+07:00",
                "payload": {
                    "message_id": "msg-1",
                    "conversation_id": "conv-1",
                    "social_user_id": "SOC1001",
                    "platform": "facebook",
                    "film_id": "FILM001",
                    "pipeline_stage": "ANALYZED_ONLY",
                    "content": "Frost & Glow tập 3 chiếu lúc mấy giờ?",
                    "created_at": "2026-10-06T17:59:00+07:00",
                },
            }
            res1 = {
                "status": "processed",
                "action": "reply",
                "intent": "schedule_lookup",
                "sentiment": "neutral",
                "confidence": 0.95,
                "reply_text": "Tập 3 phát sóng lúc 19:00 ngày 09/10/2026.",
                "rag_sources": ["SCH0003"],
                "guardrail_passed": True,
                "latency_ms": 15,
                "idempotent_hit": False,
                "transport": {"mode": "kafka", "topic": "track2-live-inputs", "partition": 2, "offset": 7},
            }
            env2 = {**env1, "event_id": "evt-2", "sequence_number": 11}
            res2 = {**res1, "idempotent_hit": True}
            conn.execute(
                "INSERT INTO track_events VALUES (1, 'wss://btc', '2026-12-06T01:00:00Z', ?)",
                (json.dumps(env1, ensure_ascii=False),),
            )
            conn.execute(
                "INSERT INTO ai_results VALUES (1, 'biz-1', '2026-12-06T01:00:01Z', ?)",
                (json.dumps(res1, ensure_ascii=False),),
            )
            conn.execute(
                "INSERT INTO track_events VALUES (2, 'wss://btc', '2026-12-06T01:00:02Z', ?)",
                (json.dumps(env2, ensure_ascii=False),),
            )
            conn.execute(
                "INSERT INTO ai_results VALUES (2, 'biz-1', '2026-12-06T01:00:02Z', ?)",
                (json.dumps(res2, ensure_ascii=False),),
            )

        self._orig_db = db_mod.DB_PATH
        self._orig_api_db = dashboard_api.DB_PATH
        db_mod.DB_PATH = self.dash_db
        dashboard_api.DB_PATH = self.dash_db

    def tearDown(self) -> None:
        db_mod.DB_PATH = self._orig_db
        dashboard_api.DB_PATH = self._orig_api_db
        self._tmp.cleanup()

    def test_wss_archive_logs_and_m1_m4_demo_query(self) -> None:
        async def noop_load(*_args, **_kwargs):
            return {}

        async def run_one_import():
            rows = await dashboard_api.pending_results(self.track_db)
            for row in rows:
                converted = dashboard_api.to_dashboard_result(row)
                if converted:
                    event, reference = converted
                    await dashboard_api.ingest_event(
                        dashboard_api.MockEventPayload(**event),
                        live_ref=(str(self.track_db), row["event_row_id"], reference),
                        infer_delivery=False,
                    )

        env_patch = {
            "SYNAPSE_TRACK_DB": str(self.track_db),
            "SYNAPSE_TRACK_URL": "http://127.0.0.1:59999",
        }
        with patch.dict(os.environ, env_patch), patch.object(dashboard_api, "_ensure_official_kb_loaded", noop_load):
            with TestClient(dashboard_api.app) as client:
                sign_in_operator(client)
                import asyncio

                asyncio.run(run_one_import())

                wss_status = client.get("/api/wss/status")
                self.assertEqual(wss_status.status_code, 200)
                st = wss_status.json()
                self.assertEqual(st["total_raw_events"], 2)
                self.assertEqual(st["unique_processed"], 1)
                self.assertEqual(st["duplicate_ignored"], 1)
                self.assertEqual(st["latest_sequence_number"], 11)
                self.assertFalse(st["running"])
                self.assertFalse(st["connected"])

                wss_logs = client.get("/api/wss/logs?limit=10").json()
                self.assertEqual(len(wss_logs["raw_events"]), 2)
                self.assertEqual(len(wss_logs["duplicates_blocked"]), 1)

                msgs = client.get("/api/messages?limit=10").json()
                self.assertEqual(len(msgs), 1)
                self.assertEqual(msgs[0]["track"]["transport"]["partition"], 2)
                self.assertEqual(msgs[0]["metadata"]["film_id"], "FILM001")

                # Real M1-M4 engine via /api/demo/query (pricing + multi-turn)
                q1 = client.post(
                    "/api/demo/query",
                    json={
                        "question": "Gói CINE giá bao nhiêu?",
                        "film_id": "",
                        "question_time": "2026-09-28 16:15:32",
                        "conversation_id": "conv-demo-test",
                    },
                )
                self.assertEqual(q1.status_code, 200)
                d1 = q1.json()
                self.assertEqual(d1["action"], "reply")
                self.assertEqual(d1["rag_sources"], ["KB0003"])

                q2_t1 = client.post(
                    "/api/demo/query",
                    json={
                        "question": "Lịch chiếu tập 1 phim FILM001 khi nào?",
                        "film_id": "FILM001",
                        "question_time": "2026-09-28 16:15:32",
                        "conversation_id": "conv-m3-test",
                    },
                ).json()
                self.assertIn("SCH0001", q2_t1["rag_sources"])

                q2_t2 = client.post(
                    "/api/demo/query",
                    json={
                        "question": "Tập đó chiếu trên kênh nào?",
                        "film_id": "",
                        "question_time": "2026-09-28 16:15:32",
                        "conversation_id": "conv-m3-test",
                    },
                ).json()
                self.assertTrue(q2_t2["context_applied"])
                self.assertIn("SCH0001", q2_t2["rag_sources"])

                # Server-side conversation filtering & detail endpoint
                multi = client.get("/api/conversations?multi_turn_only=true").json()
                self.assertEqual(len(multi), 1)
                self.assertEqual(multi[0]["conversation_id"], "conv-m3-test")
                self.assertEqual(multi[0]["message_count"], 2)

                detail = client.get("/api/conversations/conv-m3-test")
                self.assertEqual(detail.status_code, 200)
                self.assertEqual(len(detail.json()["messages"]), 2)

                # Module 03: Data Validation + Automated Eval Runner + Admin KB Update
                val = client.get("/api/dataset/validate").json()
                self.assertEqual(val["total_issues"], 0)
                self.assertGreaterEqual(len(val["checks"]), 9)

                ev_cases = client.get("/api/eval/cases").json()
                self.assertGreaterEqual(len(ev_cases["cases"]), 10)

                ev_run = client.post("/api/eval/run", json={}).json()
                self.assertEqual(ev_run["passed"], ev_run["total"])
                self.assertEqual(ev_run["pass_rate"], 100.0)
                self.assertGreaterEqual(ev_run["recall_at_10"], 0.9)
                self.assertGreaterEqual(ev_run["f1_score"], ev_run["baseline"]["f1_score"])

                upd = client.post(
                    "/api/kb/update",
                    json={
                        "source_id": "KB_TEST_ADMIN",
                        "topic": "promotion",
                        "title": "Ưu đãi sinh viên LumaPlay",
                        "content": "Giảm 30% gói PLUS cho sinh viên FPT trong tháng 12/2026.",
                        "valid_from": "2026-12-01 00:00:00",
                        "valid_to": "2026-12-31 23:59:59",
                    },
                )
                self.assertEqual(upd.status_code, 200)
                self.assertEqual(upd.json()["source_id"], "KB_TEST_ADMIN")


if __name__ == "__main__":
    unittest.main()
