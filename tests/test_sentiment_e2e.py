import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from dashboard_test_auth import register_viewer, sign_in_operator
from services.streaming.classification import classify_review_with_absa
from services.streaming.review_store import save_reviews
from services.streaming.sentiment_router import (
    evaluate_hybrid_contrasts,
    evaluate_routing_strategies,
    normalize_teacher_prediction,
    train_routellm_router,
)
from services.streaming.sentiment_runtime import (
    analyze_comment_absa,
    deterministic_absa,
)
from services.sync_and_eval import dashboard_api, db as db_mod


class SentimentEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.dash_db = self.tmp_dir / "e2e_dash.sqlite3"
        self._orig_db = db_mod.DB_PATH
        self._orig_api_db = dashboard_api.DB_PATH
        db_mod.DB_PATH = self.dash_db
        dashboard_api.DB_PATH = self.dash_db

    def tearDown(self) -> None:
        db_mod.DB_PATH = self._orig_db
        dashboard_api.DB_PATH = self._orig_api_db
        self._tmp.cleanup()

    def test_runtime_deterministic_clause_evidence_and_guards(self) -> None:
        with patch.dict(os.environ, {"SYNAPSE_ABSA_ENABLED": "0"}):
            mixed = analyze_comment_absa("Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?")
            self.assertEqual(mixed["status"], "labeled")
            self.assertEqual(mixed["intents"], ["opinion", "schedule_question"])
            self.assertTrue(mixed["has_film_praise"])
            self.assertFalse(mixed["has_overall_praise"])
            self.assertTrue(mixed["has_playback_issue"])
            by_asp = {op["aspect"]: op for op in mixed["opinions"]}
            self.assertEqual(by_asp["music"]["sentiment"], "positive")
            self.assertEqual(by_asp["music"]["evidence"], "Nhạc phim cuốn thật")
            self.assertEqual(by_asp["playback"]["sentiment"], "negative")
            self.assertEqual(by_asp["playback"]["evidence"], "app cứ đứng hình")

            q_only = deterministic_absa("Phim này có hay không?")
            self.assertEqual(q_only["intents"], ["question"])
            self.assertEqual(q_only["opinions"], [])

            sarcasm = analyze_comment_absa("Hay ghê, app văng ba lần 🙃")
            self.assertFalse(sarcasm["has_film_praise"])
            self.assertTrue(sarcasm["has_playback_issue"])

            app_only = analyze_comment_absa("Đáng tiền vì app chạy rất ổn")
            self.assertFalse(app_only["has_film_praise"])
            self.assertEqual(app_only["opinions"][0]["aspect"], "playback")
            self.assertEqual(app_only["opinions"][0]["sentiment"], "positive")

            ambig = analyze_comment_absa("Cái đó thì sao nhỉ?")
            self.assertEqual(ambig["status"], "uncertain")
            self.assertEqual(ambig["intents"], [])
            self.assertEqual(ambig["opinions"], [])

    def test_router_normalization_training_and_budget_evaluation(self) -> None:
        from services.streaming.sentiment_absa import ASPECTS

        # Verify invalid intent leaked into opinions is caught cleanly
        bad_teacher = normalize_teacher_prediction(
            {"id": "c1", "source": "contrast", "text": "Hay quá, tập sau khi nào ra?"},
            {"status": "labeled", "intents": ["opinion", "schedule_question"], "opinions": [
                {"aspect": "schedule_question", "sentiment": "neutral", "evidence": "tập sau khi nào ra"}
            ]},
        )
        self.assertFalse(bad_teacher["valid"])

        good_teacher = normalize_teacher_prediction(
            {"id": "c2", "source": "contrast", "text": "Hay quá, tập sau khi nào ra?"},
            {"status": "labeled", "intents": ["opinion", "schedule_question"], "opinions": [
                {"aspect": "overall", "sentiment": "positive", "evidence": "hay quá"}
            ]},
        )
        self.assertTrue(good_teacher["valid"])
        self.assertEqual(good_teacher["opinions"][0]["evidence"], "Hay quá")

        # Synthetic validation pool where local misses praise+question while teacher succeeds
        def _mk_pred(rid, overall_lbl, conf, pb_lbl="none", intents=("opinion",)):
            aspects = {}
            for asp in ASPECTS:
                lbl = overall_lbl if asp == "overall" else (pb_lbl if asp == "playback" else "none")
                probs = {c: (conf if c == lbl else (1.0 - conf) / 3.0) for c in ("none", "positive", "negative", "neutral")}
                aspects[asp] = {"label": lbl, "confidence": conf, "probs": probs}
            return {
                "id": rid,
                "source": "synapse_authored",
                "valid": True,
                "aspects": aspects,
                "intents": list(intents),
                "intent_probs": {"opinion": 0.6, "question": 0.2, "schedule_question": 0.4, "other": 0.1},
                "uncertain": False,
                "uncertain_prob": 0.05,
                "min_film_aspect_confidence": conf,
                "prompt_tokens": 120,
                "completion_tokens": 25,
                "latency_ms": 500.0,
            }

        rows = [
            {"id": "r1", "source": "synapse_authored", "text": "Hay quá, tập sau khi nào ra?", "parent_text": "",
             "annotation": {"status": "labeled", "intents": ["opinion", "schedule_question"], "opinions": [{"aspect": "overall", "sentiment": "positive"}]}},
            {"id": "r2", "source": "synapse_authored", "text": "Phim này hay lắm", "parent_text": "",
             "annotation": {"status": "labeled", "intents": ["opinion"], "opinions": [{"aspect": "overall", "sentiment": "positive"}]}},
            {"id": "r3", "source": "synapse_authored", "text": "App văng liên tục", "parent_text": "",
             "annotation": {"status": "labeled", "intents": ["opinion"], "opinions": [{"aspect": "playback", "sentiment": "negative"}]}},
            {"id": "r4", "source": "synapse_authored", "text": "Tập 3 mấy giờ chiếu?", "parent_text": "",
             "annotation": {"status": "labeled", "intents": ["schedule_question"], "opinions": []}},
        ]
        local_preds = [
            _mk_pred("r1", "none", 0.58, intents=("opinion", "schedule_question")),
            _mk_pred("r2", "positive", 0.94),
            _mk_pred("r3", "none", 0.91, pb_lbl="negative"),
            _mk_pred("r4", "none", 0.95, intents=("schedule_question",)),
        ]
        teacher_preds = [
            _mk_pred("r1", "positive", 0.9, intents=("opinion", "schedule_question")),
            _mk_pred("r2", "positive", 0.9),
            _mk_pred("r3", "none", 0.9, pb_lbl="negative"),
            _mk_pred("r4", "none", 0.9, intents=("schedule_question",)),
        ]
        router, meta = train_routellm_router(rows, local_preds, teacher_preds)
        self.assertEqual(meta["teacher_wins"], 1)
        curve = evaluate_routing_strategies(rows, local_preds, teacher_preds, router, budgets=(0.0, 0.25, 1.0))
        b25 = curve["budget_curve"][1]["routellm"]
        self.assertEqual(b25["wins_fixed"], 1)

        contrast_csv = self.tmp_dir / "contrasts.csv"
        contrast_csv.write_text(
            "group,text,film_praise,question\n01,Hay quá tập sau khi nào?,1,1\n01,Phim này hay lắm,1,0\n",
            encoding="utf-8",
        )
        con_res = evaluate_hybrid_contrasts(
            contrast_csv, local_preds[:2], teacher_preds[:2], router, budgets=(0.0, 0.5, 1.0)
        )
        self.assertEqual(con_res["budget_curve"][1]["routellm"]["groups_correct"], 1)

    def test_tmdb_classification_preserves_baseline_and_handles_edits(self) -> None:
        with patch.dict(os.environ, {"SYNAPSE_ABSA_ENABLED": "0"}):
            en = classify_review_with_absa("Terrible pacing and bad ending", language="en")
            self.assertEqual(en["language_scope"], "non_vi")
            self.assertIsNone(en["absa"])
            self.assertEqual(en["sentiment"], "negative")

            vi = classify_review_with_absa("Nhạc phim đỉnh lắm nhưng app hơi lag", language="vi")
            self.assertEqual(vi["language_scope"], "vi")
            self.assertEqual(vi["sentiment"], "positive")
            self.assertTrue(vi["absa"]["has_film_praise"])
            self.assertTrue(vi["absa"]["has_playback_issue"])
            self.assertEqual(len(vi["absa"]["opinions"]), 2)

            tmdb_db = self.tmp_dir / "tmdb.sqlite3"
            msg_v1 = {
                "message_id": "tmdb:review:R1",
                "conversation_id": "tmdb:review:R1",
                "channel": "tmdb",
                "text": "Phim rất hay",
                "timestamp": "2026-10-01T10:00:00Z",
                "metadata": {
                    "film_id": "tmdb:movie:550",
                    "updated_at": "2026-10-01T10:00:00Z",
                    "classification": classify_review_with_absa("Phim rất hay", language="vi"),
                },
            }
            self.assertEqual(save_reviews(tmdb_db, [msg_v1]), 1)
            msg_v2 = {
                **msg_v1,
                "text": "Xem lại thấy app lag quá",
                "metadata": {
                    "film_id": "tmdb:movie:550",
                    "updated_at": "2026-10-02T10:00:00Z",
                    "classification": classify_review_with_absa("Xem lại thấy app lag quá", language="vi"),
                },
            }
            save_reviews(tmdb_db, [msg_v2])
            with sqlite3.connect(tmdb_db) as db:
                row = db.execute("SELECT sentiment FROM tmdb_reviews WHERE review_id='tmdb:review:R1'").fetchone()
            self.assertEqual(row[0], "negative")

    def test_end_to_end_public_comments_idempotency_edits_privacy_and_offline_llm(self) -> None:
        with patch.dict(
            os.environ,
            {
                "SYNAPSE_TRACK_DB": "",
                "SYNAPSE_TRACK_URL": "",
                "SYNAPSE_LLM_URL": "",
                "SYNAPSE_ABSA_ENABLED": "0",
                "SYNAPSE_ABSA_TEACHER_ENABLED": "1",
                "OLLAMA_BASE_URL": "http://127.0.0.1:19999",
            },
        ):
            with TestClient(dashboard_api.app) as client:
                viewer_a = register_viewer(client)
                viewer_b = register_viewer(client)
                headers_a = {"Authorization": f"Bearer {viewer_a['token']}"}
                headers_b = {"Authorization": f"Bearer {viewer_b['token']}"}
                op_headers = sign_in_operator(client)

                # Ca 1: Multi-aspect + schedule question public comment
                req1 = str(uuid4())
                c1 = client.post(
                    "/api/films/FILM002/comments",
                    headers=headers_a,
                    json={"text": "Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?", "request_id": req1},
                ).raise_for_status().json()
                client.post("/api/analytics/absa/flush", headers=op_headers).raise_for_status()

                # Ca 3a: Duplicate request_id stays idempotent
                c1_dup = client.post(
                    "/api/films/FILM002/comments",
                    headers=headers_a,
                    json={"text": "Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?", "request_id": req1},
                ).raise_for_status().json()
                self.assertEqual(c1["id"], c1_dup["id"])

                # Ca 2: Question without praise adds discussion count, NOT film praise
                client.post(
                    "/api/films/FILM002/comments",
                    headers=headers_b,
                    json={"text": "Phim này có hay không?", "request_id": str(uuid4())},
                ).raise_for_status()

                # Ca 3b: Two distinct users with same sentence both count
                client.post(
                    "/api/films/FILM002/comments",
                    headers=headers_b,
                    json={"text": "Phim này đáng xem", "request_id": str(uuid4())},
                ).raise_for_status()
                client.post(
                    "/api/films/FILM002/comments",
                    headers=headers_a,
                    json={"text": "Phim này đáng xem", "request_id": str(uuid4())},
                ).raise_for_status()

                # Ca 5: Private support message MUST stay outside public ABSA counters
                client.post(
                    "/api/films/FILM002/support",
                    headers=headers_a,
                    json={"text": "Phim tuyệt vời lắm hỗ trợ ơi!", "request_id": str(uuid4())},
                ).raise_for_status()
                client.post("/api/analytics/absa/flush", headers=op_headers).raise_for_status()

                film_absa = client.get("/api/films/FILM002/absa", headers=op_headers).raise_for_status().json()
                self.assertEqual(film_absa["denominator_public_comments"], 4)
                self.assertEqual(film_absa["film_praise_comments"], 3)
                self.assertEqual(film_absa["overall_praise_comments"], 2)
                self.assertEqual(film_absa["playback_issue_comments"], 1)
                self.assertEqual(film_absa["aspect_counts"]["music"]["positive"], 1)
                self.assertEqual(film_absa["aspect_counts"]["playback"]["negative"], 1)

                trends = client.get("/api/analytics/trends", headers=op_headers).raise_for_status().json()
                self.assertEqual(trends["absa_summary"]["denominator_public_comments"], 4)
                self.assertEqual(trends["absa_summary"]["playback_issue_comments"], 1)

                # Unified AI Q&A reads exact same public ABSA breakdown at query time
                qa = client.post(
                    "/api/chat/send",
                    headers=op_headers,
                    json={
                        "conversation_id": "qa-absa-check",
                        "text": "Phim này được khen gì?",
                        "film_id": "FILM002",
                        "question_time": dashboard_api.utc_now_iso(),
                    },
                ).raise_for_status().json()
                self.assertIn("Phân tích ABSA trên 4 bình luận công khai", qa["reply_text"])
                self.assertIn("3 lượt khen phim", qa["reply_text"])

                # Ca 4: Edit comment #1 from film praise to playback-only complaint & block stale v1 write
                edited = client.patch(
                    f"/api/films/FILM002/comments/{c1['id']}",
                    headers=headers_a,
                    json={"text": "App cứ đứng hình thôi"},
                ).raise_for_status().json()
                self.assertEqual(edited["content_version"], 2)
                client.post("/api/analytics/absa/flush", headers=op_headers).raise_for_status()

                async def _attempt_stale_write() -> bool:
                    async with db_mod.get_db() as db:
                        wrote = await dashboard_api.upsert_comment_sentiment_analysis(
                            db,
                            message_id=c1["id"],
                            source="film_community",
                            film_id="FILM002",
                            content_version=1,
                            analysis_version="stale_worker_v1",
                            parent_id=None,
                            parent_text="",
                            status="labeled",
                            routing="stale",
                            intents=["opinion"],
                            opinions=[{"aspect": "overall", "sentiment": "positive", "start": 0, "end": 4, "evidence": "Phim"}],
                            has_film_praise=True,
                            has_overall_praise=True,
                            has_playback_issue=False,
                            confidence=0.9,
                            latency_ms=1,
                            created_at="2026-10-01T00:00:00+00:00",
                            updated_at="2026-12-11T00:00:00+00:00",
                        )
                        await db.commit()
                        return wrote

                self.assertFalse(asyncio.run(_attempt_stale_write()))

                film_absa_after = client.get("/api/films/FILM002/absa", headers=op_headers).raise_for_status().json()
                self.assertEqual(film_absa_after["denominator_public_comments"], 4)
                self.assertEqual(film_absa_after["film_praise_comments"], 2)
                self.assertEqual(film_absa_after["aspect_counts"]["music"]["positive"], 0)
                self.assertEqual(film_absa_after["playback_issue_comments"], 1)

                # Ca 6: Reprocess endpoint succeeds cleanly even while offline LLM fallback active
                rep = client.post(
                    "/api/analytics/absa/reprocess",
                    headers=op_headers,
                    json={"film_id": "FILM002", "only_pending": False, "allow_llm": False},
                ).raise_for_status().json()
                self.assertEqual(rep["processed"], 4)
                # Viewer cannot call operator reprocess endpoint
                self.assertEqual(
                    client.post("/api/analytics/absa/reprocess", headers=headers_a, json={}).status_code,
                    403,
                )

    @unittest.skipUnless(
        importlib.util.find_spec("torch")
        and importlib.util.find_spec("transformers")
        and Path("tmp/sentiment-models/visobert-absa-v2/best_model.pt").is_file(),
        "Requires local torch/transformers and trained ViSoBERT v2 checkpoint",
    )
    def test_runtime_uses_trained_visobert_v2_with_verbatim_clause_evidence(self) -> None:
        with patch.dict(
            os.environ,
            {
                "SYNAPSE_ABSA_ENABLED": "1",
                "SYNAPSE_ABSA_DEVICE": "cpu",
                "SYNAPSE_ABSA_TEACHER_ENABLED": "0",
            },
        ):
            res = analyze_comment_absa(
                "Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?",
                allow_llm=False,
            )
            self.assertEqual(res["schema_version"], "absa_v2")
            self.assertIn("visobert-absa-v2", res["model_version"])
            self.assertEqual(res["status"], "labeled")
            self.assertIn("opinion", res["intents"])
            self.assertIn("schedule_question", res["intents"])
            self.assertTrue(res["has_film_praise"])
            self.assertTrue(res["has_playback_issue"])
            by_asp = {op["aspect"]: op for op in res["opinions"]}
            self.assertEqual(by_asp.get("music", {}).get("sentiment"), "positive")
            self.assertEqual(by_asp.get("playback", {}).get("sentiment"), "negative")
            for op in res["opinions"]:
                self.assertTrue(op["evidence"])
                self.assertEqual(
                    "Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?"[op["start"] : op["end"]],
                    op["evidence"],
                )

            # Pure question should NOT count as film praise
            q_res = analyze_comment_absa("Phim này có hay không?", allow_llm=False)
            self.assertFalse(q_res["has_film_praise"])
            self.assertIn("question", q_res["intents"])


if __name__ == "__main__":
    unittest.main()
