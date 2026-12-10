from io import BytesIO
import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from dashboard_test_auth import register_viewer, sign_in_operator
import openpyxl

from services.ai_engine.context import _detect_intent
from services.ai_engine.generator import _build_llm_prompts
from services.ai_engine.kb import KnowledgeBase
from services.ai_engine.text_utils import mask_pii
from services.sync_and_eval import dashboard_api, db as db_mod
from services.sync_and_eval.evaluation import load_testset, retrieval_metrics, run_evaluation


class ModuleApiAndEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.dash_db = self.tmp_dir / "module_dash.sqlite3"
        self._orig_db = db_mod.DB_PATH
        self._orig_api_db = dashboard_api.DB_PATH
        db_mod.DB_PATH = self.dash_db
        dashboard_api.DB_PATH = self.dash_db

    def tearDown(self) -> None:
        db_mod.DB_PATH = self._orig_db
        dashboard_api.DB_PATH = self._orig_api_db
        self._tmp.cleanup()

    def test_viewer_permissions_and_film_comment_history(self) -> None:
        with patch.dict(os.environ, {"SYNAPSE_TRACK_URL": "", "SYNAPSE_LLM_URL": "",
                                     "SYNAPSE_FILM_VIDEOS": '{"FILM002":"/media/demo.mp4"}'}):
            with TestClient(dashboard_api.app) as client:
                self.assertEqual(client.get("/api/films").status_code, 401)
                viewer = register_viewer(client)
                self.assertEqual(viewer["user"]["role"], "viewer")
                headers = {"Authorization": f"Bearer {viewer['token']}"}
                self.assertEqual(client.get("/api/stats", headers=headers).status_code, 403)
                self.assertEqual(client.post("/api/chat/send", headers=headers, json={}).status_code, 403)
                films = client.get("/api/films", headers=headers).raise_for_status().json()
                film = next(item for item in films if item["film_id"] == "FILM002")
                self.assertEqual(film["video_url"], "/media/demo.mp4")
                url = "/api/films/FILM002/comments"
                result = client.post(url, headers=headers, json={
                    "text": "Phim hay", "request_id": str(uuid4()),
                }).raise_for_status().json()
                self.assertEqual(client.get(url, headers=headers).json()[0]["id"], result["id"])
                other = register_viewer(client)
                other_headers = {"Authorization": f"Bearer {other['token']}"}
                public = client.get(url, headers=other_headers).raise_for_status().json()
                self.assertEqual(public[0]["id"], result["id"])
                support = "/api/films/FILM002/support"
                client.post(support, headers=headers, json={
                    "text": "Hỗ trợ mình với", "request_id": str(uuid4()),
                }).raise_for_status()
                self.assertEqual(len(client.get(support, headers=headers).json()), 1)
                self.assertEqual(client.get(support, headers=other_headers).json(), [])
                self.assertEqual(client.get(url, headers=other_headers).json(), public)
                reply = {"request_id": str(uuid4()), "text": "Đồng ý", "parent_id": result["id"]}
                client.post(url, headers=other_headers, json=reply).raise_for_status()
                self.assertEqual(client.get(url, headers=headers).json()[-1]["parent_id"], result["id"])
                self.assertEqual(client.post("/api/films/FILM001/comments", headers=headers, json=reply).status_code, 404)
                report_url = f"{url}/{result['id']}/report"
                for _ in range(2):
                    client.post(report_url, headers=other_headers, json={"reason": "spoiler"}).raise_for_status()
                import sqlite3
                with sqlite3.connect(self.dash_db) as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM film_comment_reports").fetchone()[0], 1)
                connection.close()
                sign_in_operator(client)
                self.assertEqual(client.get("/api/stats").status_code, 200)

    def test_retrieval_metrics_hand_computed(self) -> None:
        res = retrieval_metrics(["A", "B", "C"], ["A", "D"], k=10)
        self.assertAlmostEqual(res["precision"], 1 / 3, places=4)
        self.assertAlmostEqual(res["recall"], 1 / 2, places=4)
        self.assertAlmostEqual(res["f1"], 0.4, places=4)

        prefixed = retrieval_metrics(["kb://lumaplay/A", "kb://lumaplay/B"], ["A"], k=10)
        self.assertAlmostEqual(prefixed["precision"], 0.5, places=4)
        self.assertAlmostEqual(prefixed["recall"], 1.0, places=4)

        empty = retrieval_metrics([], ["A"], k=10)
        self.assertEqual(empty, {"precision": 0.0, "recall": 0.0, "f1": 0.0})

    def test_mask_pii_positive_and_negative_cases(self) -> None:
        raw = (
            "Liên hệ user@example.com hoặc 0912345678 / +84 987 654 321, "
            "CCCD 079200012345, thẻ 4111 2222 3333 4444 hoặc 5500112233445566."
        )
        masked = mask_pii(raw)
        self.assertIn("[email]", masked)
        self.assertIn("[sđt]", masked)
        self.assertIn("[cccd]", masked)
        self.assertIn("[số thẻ]", masked)
        self.assertNotIn("user@example.com", masked)
        self.assertNotIn("0912345678", masked)
        self.assertNotIn("079200012345", masked)
        self.assertNotIn("4111 2222 3333 4444", masked)
        self.assertNotIn("5500112233445566", masked)

        safe_text = "Gói CINE giá 79.000 và gói PLUS giá 129.000đ chiếu lúc 19:00 ngày 09/10/2026 cho FILM001 (MSG007731)."
        self.assertEqual(mask_pii(safe_text), safe_text)

    def test_prompt_excludes_policy_ids_and_detects_extra_safety_intents(self) -> None:
        self.assertEqual(_detect_intent("Việc nhẹ lương cao bấm theo dõi nhận quà", False, False), "spam")
        self.assertEqual(_detect_intent("Bên mình muốn xin quyền chiếu phim tại hội thảo", True, False), "legal")
        self.assertEqual(_detect_intent("Có thiết bị lạ đăng nhập và đổi mật khẩu của mình", False, False), "security")

        kb = KnowledgeBase.load_default()
        from services.ai_engine.context import ConversationMemory, resolve_context
        from services.ai_engine.retriever import retrieve

        ctx = resolve_context({"content": "Mã lỗi V502 xử lý thế nào?", "created_at": "2026-10-05T10:00:00+07:00"}, kb, ConversationMemory())
        ret = retrieve(ctx, kb)
        sys_p, usr_p = _build_llm_prompts(ctx, ret.valid_sources[:1], ret.policies)
        self.assertIn("0.92", sys_p)
        self.assertIn("AUTO001", sys_p)
        self.assertNotIn('"POL00', usr_p)

    def test_regression_core_v1_deterministic(self) -> None:
        cases = load_testset("core_v1")
        out = run_evaluation(cases, engine_config="deterministic", include_baseline=True, testset_name="core_v1")
        self.assertGreaterEqual(out["system"]["pass_rate"], 90.0)
        self.assertGreaterEqual(out["system"]["f1_score"], out["baseline"]["f1_score"])
        self.assertGreater(out["baseline"]["passed"], 0)

    def test_film_reviews_and_conversation_use_the_same_engagement_counts(self) -> None:
        with patch.dict(os.environ, {"SYNAPSE_TRACK_DB": "", "SYNAPSE_TRACK_URL": "", "SYNAPSE_LLM_URL": ""}):
            with TestClient(dashboard_api.app) as client:
                sign_in_operator(client)
                def send(text, film_id="FILM002", time="2026-09-28 16:15:32", request_id=None):
                    payload = {
                        "conversation_id": "film-feedback-demo",
                        "text": text,
                        "film_id": film_id,
                        "question_time": time,
                    }
                    if request_id:
                        payload["request_id"] = request_id
                    return client.post("/api/chat/send", json=payload).raise_for_status().json()

                legacy = client.post("/api/events", json={
                    "message_id": "DEMO_legacy_review", "conversation_id": "legacy",
                    "user_id": "SOC_DEMO_ANON", "channel": "youtube", "text": "Phim rất hay",
                    "timestamp": "2026-09-28T16:15:32+07:00", "action": "escalate",
                    "intent": "general_inquiry", "sentiment": "neutral", "metadata": {"film_id": "FILM002"},
                }).raise_for_status()
                self.assertEqual(legacy.status_code, 200)
                self.assertEqual(asyncio.run(dashboard_api.repair_demo_film_responses()), 1)
                self.assertEqual(asyncio.run(dashboard_api.repair_demo_film_responses()), 0)
                fixed = client.get("/api/conversations/legacy").raise_for_status().json()["messages"][0]
                self.assertEqual(fixed["sentiment"], "positive")
                self.assertIn("Chuyến Xe Cuối", fixed["reply_text"])

                request_id = str(uuid4())
                praise = send("Phim hay", request_id=request_id)
                self.assertEqual(praise["intent"], "feedback_positive")
                self.assertEqual(praise["sentiment"], "positive")
                self.assertEqual(send("Phim hay", request_id=request_id)["message_id"], praise["message_id"])
                self.assertEqual(send("Phim không hay")["sentiment"], "negative")
                self.assertEqual(send("Phim bình thường")["sentiment"], "neutral")
                client.post("/api/events", json={
                    "message_id": "DEMO_legacy_question", "conversation_id": "legacy",
                    "user_id": "SOC_DEMO_ANON", "channel": "youtube", "text": "Phim này có hay ko bạn ?",
                    "timestamp": "2026-09-28T16:15:32+07:00", "action": "escalate",
                    "intent": "general_inquiry", "sentiment": "neutral", "metadata": {"film_id": "FILM002"},
                }).raise_for_status()
                self.assertEqual(asyncio.run(dashboard_api.repair_demo_film_responses()), 1)
                history = client.get("/api/conversations/legacy").raise_for_status().json()["messages"]
                repaired_question = next(m for m in history if m["message_id"] == "DEMO_legacy_question")
                self.assertIn("4 bình luận", repaired_question["reply_text"])
                self.assertEqual(repaired_question["intent"], "film_feedback_stats")
                opinion = send("Phim này có hay ko bạn ?", film_id="")
                self.assertEqual(opinion["intent"], "film_feedback_stats")
                self.assertIn("4 bình luận (2 tích cực, 1 trung tính, 1 tiêu cực)", opinion["reply_text"])
                self.assertIn("50.0%", opinion["reply_text"])
                self.assertIn("4 bình luận giả lập", opinion["reply_text"])
                source = client.get(f"/api/kb/source/{opinion['rag_sources'][0]}").raise_for_status().json()
                self.assertIn("4 bình luận", source["content"])
                self.assertTrue(opinion["guardrail_passed"])
                historical = send("Bao nhiêu lượt tương tác?", time="2026-09-27 12:00:00")
                self.assertIn("Chưa ghi nhận bình luận", historical["reply_text"])
                self.assertEqual(send("Bao nhiêu lượt tương tác?")["intent"], "film_feedback_stats")
                self.assertEqual(send("Phim này đang hot không?")["intent"], "film_feedback_stats")
                film = client.get("/api/analytics/trends").raise_for_status().json()["top_films"][0]
                self.assertEqual((film["film_id"], film["total"], film["positive"], film["demo"]), ("FILM002", 4, 2, 4))

    def test_api_eval_validate_kb_update_overview_and_export(self) -> None:
        async def noop_load(*_args, **_kwargs):
            return {}

        with patch.dict(os.environ, {"SYNAPSE_TRACK_URL": "", "SYNAPSE_LLM_URL": ""}), patch.object(
            dashboard_api, "_ensure_official_kb_loaded", noop_load
        ):
            with TestClient(dashboard_api.app) as client:
                sign_in_operator(client)
                # 1. /api/eval/testsets & /api/eval/run (core_v1 + deterministic)
                ts_resp = client.get("/api/eval/testsets")
                self.assertEqual(ts_resp.status_code, 200)
                names = {t["name"] for t in ts_resp.json()["testsets"]}
                self.assertIn("core_v1", names)
                self.assertIn("policy_v1", names)

                ev_resp = client.post("/api/eval/run", json={"testset": "core_v1", "engine_config": "deterministic"})
                self.assertEqual(ev_resp.status_code, 200)
                ev = ev_resp.json()
                self.assertIn("system", ev)
                self.assertIn("baseline", ev)
                self.assertGreater(ev["baseline"]["passed"], 0)
                first_res = ev["results"][0]
                self.assertIn("assertions", first_res)
                self.assertTrue(all({"name", "expected", "actual", "passed"}.issubset(a.keys()) for a in first_res["assertions"]))

                # 2. Custom cases: flip expected_action -> FAIL
                cases = client.get("/api/eval/cases?testset=core_v1").json()["cases"]
                custom_cases = [dict(cases[0], expected_action="escalate")]
                bad_ev = client.post(
                    "/api/eval/run",
                    json={"cases": custom_cases, "testset": "custom", "engine_config": "deterministic"},
                ).json()
                self.assertEqual(bad_ev["results"][0]["status"], "FAIL")
                self.assertEqual(bad_ev["failed"], 1)

                # 3. /api/kb/update + /api/demo/query cites new source
                upd = client.post(
                    "/api/kb/update",
                    json={
                        "source_id": "KB_TEST_M02_99",
                        "topic": "promotion",
                        "title": "Khuyến mãi Mùa Đông LumaPlay",
                        "content": "Mã DONG50 giảm 50% gói PLUS trong tháng 12/2026 trên LumaPlay.",
                        "valid_from": "2026-12-01 00:00:00",
                        "valid_to": "2026-12-31 23:59:59",
                    },
                )
                self.assertEqual(upd.status_code, 200)
                q_res = client.post(
                    "/api/demo/query",
                    json={
                        "question": "Mã khuyến mãi DONG50 giảm bao nhiêu trong tháng 12?",
                        "film_id": "",
                        "question_time": "2026-12-10 10:00:00",
                    },
                ).json()
                self.assertEqual(q_res["action"], "reply")
                self.assertIn("KB_TEST_M02_99", q_res["rag_sources"])

                # 4. /api/dataset/validate returns >= 9 checks each with samples list
                val = client.get("/api/dataset/validate").json()
                self.assertGreaterEqual(len(val["checks"]), 9)
                for chk in val["checks"]:
                    self.assertIn("samples", chk)
                    self.assertIsInstance(chk["samples"], list)

                # 5. Seed 20 messages across youtube/facebook/tiktok (with PII + episode) for overview & xlsx export
                for idx in range(20):
                    plat = "tiktok" if idx % 3 == 0 else ("facebook" if idx % 3 == 1 else "youtube")
                    ep_txt = f" tập {3 if idx % 2 == 0 else 1}"
                    pii_txt = " liên hệ user@test.vn sđt 0912345678" if idx == 0 else ""
                    r = client.post(
                        "/api/events",
                        json={
                            "message_id": f"M01_TEST_{idx}",
                            "conversation_id": f"CONV_M01_{idx}",
                            "user_id": f"U_{idx}",
                            "channel": plat,
                            "text": f"Cho hỏi lịch chiếu FILM001{ep_txt}{pii_txt}",
                            "timestamp": f"2026-10-06T{(10 + idx % 10):02d}:15:00+07:00",
                            "action": "reply" if idx % 4 != 0 else "escalate",
                            "intent": "schedule_lookup",
                            "sentiment": "positive" if idx % 2 == 0 else "neutral",
                            "confidence": 0.92 if idx % 4 != 0 else 0.35,
                            "reply_text": "Lịch phát sóng tập phim.",
                            "rag_sources": ["SCH0001"] if idx % 4 != 0 else [],
                            "guardrail_passed": True,
                            "latency_ms": 12,
                            "metadata": {"film_id": "FILM001", "created_at": f"2026-10-06T{(10 + idx % 10):02d}:15:00+07:00"},
                        },
                    )
                    self.assertEqual(r.status_code, 200)

                ov_all = client.get("/api/analytics/overview").json()
                self.assertGreaterEqual(ov_all["total"], 20)
                self.assertIn("tiktok", ov_all["by_platform"])
                self.assertTrue(any(ep["episode"] == 3 for ep in ov_all["by_episode"]))
                self.assertIn("avg_confidence", ov_all["response"])
                self.assertIn("confidence_buckets", ov_all["response"])

                ov_tiktok = client.get("/api/analytics/overview?platform=tiktok&episode=3").json()
                self.assertGreater(ov_tiktok["total"], 0)

                msgs = client.get("/api/messages?limit=30").json()
                pii_msg = next(m for m in msgs if m["message_id"] == "M01_TEST_0")
                self.assertIn("[email]", pii_msg["raw_text"])
                self.assertIn("[sđt]", pii_msg["raw_text"])
                self.assertNotIn("0912345678", pii_msg["raw_text"])

                xlsx_resp = client.get("/api/reports/export?format=xlsx&report=messages")
                self.assertEqual(xlsx_resp.status_code, 200)
                wb = openpyxl.load_workbook(BytesIO(xlsx_resp.content))
                self.assertEqual(wb.sheetnames, ["Tong quan", "Chi tiet"])
                # Confirm more than 15 rows exported (header + >=20 data rows)
                self.assertGreaterEqual(wb["Chi tiet"].max_row, 21)

                csv_resp = client.get("/api/reports/export?format=csv&report=messages")
                self.assertEqual(csv_resp.status_code, 200)
                csv_text = csv_resp.content.decode("utf-8-sig")
                self.assertIn("[email]", csv_text)
                self.assertNotIn("user@test.vn", csv_text)


if __name__ == "__main__":
    unittest.main()
