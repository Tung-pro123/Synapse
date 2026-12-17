import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
from uuid import uuid4

from fastapi.testclient import TestClient

from dashboard_test_auth import register_viewer, sign_in_operator
from services.ai_engine.llm_client import RotatingLLMClient
from services.streaming.classification import classify_review_with_absa
from services.streaming.real_comments import (
    _records_from_human_reviews,
    build_gold_batch,
    evaluate_gold_set,
    export_active_learning_from_db,
    fetch_appstore_reviews,
    fetch_youtube_comments,
    import_store_reviews_csv,
)
from services.streaming.review_store import save_reviews
from services.streaming.sentiment_router import (
    RouteLLMClassifier,
    evaluate_hybrid_contrasts,
    evaluate_routing_strategies,
    normalize_teacher_prediction,
    query_teacher_llm,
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
                "SYNAPSE_COMMUNITY_ABSA_REPLY": "0",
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
    def test_runtime_conflicting_clauses_do_not_count_as_praise(self) -> None:
        text = "Phim này tôi xem hay nha có thể ngủ hết phim"
        with patch.dict(os.environ, {"SYNAPSE_ABSA_ENABLED": "1", "SYNAPSE_ABSA_DEVICE": "cpu"}), patch(
            "services.streaming.sentiment_runtime.query_teacher_llm", return_value={"valid": False}
        ) as teacher:
            for comment in (text, text.replace("nha ", "nha, ")):
                result = analyze_comment_absa(comment, allow_llm=False)
                self.assertEqual(result["status"], "uncertain")
                self.assertFalse(result["has_film_praise"])
                self.assertEqual(result["opinions"], [])
            praise = analyze_comment_absa("Phim này hay nha, tôi xem hết mà không buồn ngủ", allow_llm=False)
            self.assertTrue(praise["has_film_praise"])
            mixed = analyze_comment_absa("Phim hay nhưng app cứ đứng hình", allow_llm=False)
            self.assertTrue(mixed["has_film_praise"])
            self.assertTrue(mixed["has_playback_issue"])
            analyze_comment_absa(text, allow_llm=True, routing_mode="off")
            teacher.assert_not_called()
            fallback = analyze_comment_absa(text, allow_llm=True, routing_mode="selective")
            teacher.assert_called_once()
            self.assertEqual(fallback["status"], "uncertain")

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

    def test_gemini_teacher_llm_rotation_and_list_unwrap(self) -> None:
        seen_urls: list[str] = []

        def fake_urlopen(req, timeout=0):  # noqa: ARG001
            seen_urls.append(req.full_url)
            if len(seen_urls) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
            payload = json.dumps({
                "usageMetadata": {"promptTokenCount": 420, "candidatesTokenCount": 55},
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps([{
                                "status": "labeled",
                                "intents": ["opinion"],
                                "opinions": [{
                                    "aspect": "acting",
                                    "sentiment": "negative",
                                    "evidence": "Không thể khen được diễn xuất này",
                                }],
                            }], ensure_ascii=False)
                        }]
                    }
                }],
            }).encode("utf-8")
            return io.BytesIO(payload)

        client = RotatingLLMClient(
            provider="gemini",
            model="gemini-3.5-flash-lite",
            api_keys=["AQ.key1", "AIzaKey2"],
            timeout=5.0,
        )
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = query_teacher_llm(
                {
                    "id": "c_neg",
                    "source": "contrast",
                    "text": "Không thể khen được diễn xuất này",
                    "parent_text": "",
                },
                llm_client=client,
            )

        self.assertTrue(res["valid"])
        self.assertEqual(res["model"], "gemini-3.5-flash-lite")
        self.assertEqual(res["prompt_tokens"], 420)
        self.assertEqual(res["completion_tokens"], 55)
        self.assertEqual(res["aspects"]["acting"]["label"], "negative")
        self.assertEqual(len(seen_urls), 2)
        self.assertIn("key=AQ.key1", seen_urls[0])
        self.assertIn("key=AIzaKey2", seen_urls[1])

    def test_runtime_escalates_to_gemini_via_routellm(self) -> None:
        class StubGeminiClient(RotatingLLMClient):
            def __init__(self) -> None:
                super().__init__(provider="gemini", model="gemini-3.5-flash-lite", api_keys=["AIzaStub"])

            def generate_json(self, system_prompt, user_prompt, timeout=None, *, temperature=None, max_output_tokens=None):  # noqa: ARG002
                self.last_provider = "gemini"
                self.last_usage = {"prompt_tokens": 300, "completion_tokens": 45}
                return {
                    "status": "labeled",
                    "intents": ["opinion"],
                    "opinions": [{
                        "aspect": "playback",
                        "sentiment": "negative",
                        "evidence": "app văng ba lần",
                    }],
                }

        fake_router = RouteLLMClassifier(
            weights=[0.0] * 28,
            bias=3.0,
            means=[0.0] * 28,
            stds=[1.0] * 28,
        )
        fake_bundle = {
            "model": object(),
            "tokenizer": object(),
            "device": "cpu",
            "logit_bias": None,
            "temperature": 1.0,
            "model_version": "visobert-absa-v2-ep3",
            "router": fake_router,
            "router_meta": {
                "teacher_provider": "gemini",
                "teacher_model": "gemini-3.5-flash-lite",
                "routellm_default_prob": 0.5,
            },
        }
        fake_local = {
            "id": "rt:1",
            "source": "runtime",
            "aspects": {
                asp: {
                    "label": ("positive" if asp == "overall" else "none"),
                    "confidence": 0.55,
                    "probs": {"none": 0.35, "positive": 0.55, "negative": 0.05, "neutral": 0.05}
                    if asp == "overall"
                    else {"none": 0.9, "positive": 0.04, "negative": 0.03, "neutral": 0.03},
                }
                for asp in ("overall", "plot", "acting", "director", "music", "visual", "playback")
            },
            "intents": ["opinion"],
            "uncertain": False,
            "min_film_aspect_confidence": 0.55,
        }
        with patch("services.streaming.sentiment_runtime._load_runtime_bundle", return_value=fake_bundle), \
             patch("services.streaming.sentiment_runtime.collect_raw_logits", return_value=([], [], [], [])), \
             patch("services.streaming.sentiment_runtime._predictions_from_raw_logits", return_value=[fake_local]):
            res = analyze_comment_absa(
                "Hay ghê, app văng ba lần 🙃",
                allow_llm=True,
                routing_mode="routellm",
                llm_client=StubGeminiClient(),
            )

        self.assertEqual(res["routing"], "escalated_routellm")
        self.assertIn("gemini-3.5-flash-lite", res["model_version"])
        self.assertFalse(res["has_film_praise"])
        self.assertTrue(res["has_playback_issue"])
        self.assertEqual(res["opinions"][0]["evidence"], "app văng ba lần")

        # Auto mode honors router recommendation=use_selective_threshold when confidence < tau
        fake_bundle["router_meta"]["recommendation"] = "use_selective_threshold"
        fake_bundle["router_meta"]["selective_default_tau"] = 0.7
        with patch("services.streaming.sentiment_runtime._load_runtime_bundle", return_value=fake_bundle), \
             patch("services.streaming.sentiment_runtime.collect_raw_logits", return_value=([], [], [], [])), \
             patch("services.streaming.sentiment_runtime._predictions_from_raw_logits", return_value=[fake_local]):
            res_auto = analyze_comment_absa(
                "Hay ghê, app văng ba lần 🙃",
                allow_llm=True,
                routing_mode="auto",
                llm_client=StubGeminiClient(),
            )
        self.assertEqual(res_auto["routing"], "escalated_selective")
        self.assertIn("gemini-3.5-flash-lite", res_auto["model_version"])

    def test_real_comment_collectors_and_gold_batch(self) -> None:
        def fake_appstore_get(url: str, *, timeout: int = 15):  # noqa: ARG001
            if "page=1/" in url:
                return {
                    "feed": {
                        "entry": [
                            {"content": {"label": "Should skip feed header if no id"}},
                            {
                                "id": {"label": "r1"},
                                "title": {"label": "Xem hay"},
                                "content": {"label": "App hay văng khi tua nhanh"},
                                "im:rating": {"label": "2"},
                                "updated": {"label": "2026-12-10T10:00:00-07:00"},
                            },
                            {
                                "id": {"label": "r2"},
                                "title": {"label": "Tốt"},
                                "content": {"label": "Ok"},
                                "im:rating": {"label": "5"},
                            },
                        ]
                    }
                }
            return {"feed": {"entry": []}}

        # Remove entry without id properly for realistic feed check
        def fake_appstore_get_clean(url: str, *, timeout: int = 15):  # noqa: ARG001
            if "page=1/" in url:
                return {
                    "feed": {
                        "entry": [
                            {"content": {"label": "TooShort"}},
                            {
                                "id": {"label": "r1"},
                                "title": {"label": "Xem hay"},
                                "content": {"label": "App hay văng khi tua nhanh"},
                                "im:rating": {"label": "2"},
                                "updated": {"label": "2026-12-10T10:00:00-07:00"},
                            },
                        ]
                    }
                }
            return {"feed": {"entry": []}}

        store_rows = fetch_appstore_reviews("646297996", app_name="FPT Play", max_pages=2, http_get_json=fake_appstore_get_clean)
        self.assertEqual(len(store_rows), 1)
        self.assertEqual(store_rows[0]["source"], "appstore_vn")
        self.assertEqual(store_rows[0]["rating"], 2)
        self.assertIn("App hay văng", store_rows[0]["text"])

        csv_path = self.tmp_dir / "play.csv"
        csv_path.write_text("id,app,rating,content\np1,VieON,1,Mở tập 3 toàn báo lỗi phát video\n", encoding="utf-8")
        csv_rows = import_store_reviews_csv(csv_path)
        self.assertEqual(len(csv_rows), 1)
        self.assertEqual(csv_rows[0]["source"], "playstore_vn")

        def fake_yt_get(url: str, *, timeout: int = 15):  # noqa: ARG001
            if "pageToken" not in url:
                return {
                    "nextPageToken": "p2",
                    "items": [{
                        "snippet": {
                            "topLevelComment": {
                                "id": "yt1",
                                "snippet": {"textDisplay": "Nhạc phim quá đỉnh luôn", "publishedAt": "2026-12-01T00:00:00Z"},
                            }
                        },
                        "replies": {
                            "comments": [{
                                "id": "yt1r",
                                "snippet": {"textDisplay": "Đúng vậy nghe mãi không chán", "publishedAt": "2026-12-01T01:00:00Z"},
                            }]
                        },
                    }],
                }
            return {"items": []}

        yt_rows = fetch_youtube_comments("https://www.youtube.com/watch?v=abc123", api_key="AIzaTest", max_comments=10, http_get_json=fake_yt_get)
        self.assertEqual(len(yt_rows), 2)
        self.assertEqual(yt_rows[1]["parent_id"], "youtube:abc123:yt1")
        self.assertEqual(yt_rows[1]["parent_text"], "Nhạc phim quá đỉnh luôn")

        with self.assertRaises(ValueError):
            fetch_youtube_comments("abc123", api_key="")

        seen_train = self.tmp_dir / "train.jsonl"
        seen_train.write_text(json.dumps({"text": "Mở tập 3 toàn báo lỗi phát video"}, ensure_ascii=False) + "\n", encoding="utf-8")
        batch = build_gold_batch(
            extra_real_rows=[*store_rows, *csv_rows, *yt_rows],
            exclude_paths=(seen_train,),
            limit=10,
            seed=7,
        )
        batch_texts = {r["text"] for r in batch}
        self.assertNotIn("Mở tập 3 toàn báo lỗi phát video", batch_texts)
        self.assertEqual(len(batch), 3)

        gold_file = self.tmp_dir / "gold.json"
        gold_file.write_text(json.dumps([
            {
                "state": "agreed",
                "item": {"id": "g1", "source": "appstore_vn", "text": "App hay văng khi tua nhanh"},
                "reviews": {
                    "tung": {
                        "status": "labeled",
                        "intents": ["opinion"],
                        "opinions": [{"aspect": "playback", "sentiment": "negative", "start": 0, "end": 12, "evidence": "App hay văng"}],
                    }
                },
            },
            {
                "state": "pending",
                "item": {"id": "g2", "source": "youtube_comment", "text": "Nhạc phim quá đỉnh luôn"},
                "reviews": {},
            },
        ], ensure_ascii=False), encoding="utf-8")
        human_rows = _records_from_human_reviews(json.loads(gold_file.read_text(encoding="utf-8")), agreed_only=True)
        self.assertEqual(len(human_rows), 1)
        with patch.dict(os.environ, {"SYNAPSE_ABSA_ENABLED": "0"}):
            gold_metrics = evaluate_gold_set(gold_file, model_dir=None, agreed_only=True, allow_llm=False)
        self.assertEqual(gold_metrics["n_records"], 1)

    def test_durable_absa_worker_restart_recovery_and_active_learning(self) -> None:
        with patch.dict(
            os.environ,
            {
                "SYNAPSE_TRACK_DB": "",
                "SYNAPSE_TRACK_URL": "",
                "SYNAPSE_LLM_URL": "",
                "SYNAPSE_ABSA_ENABLED": "0",
                "SYNAPSE_ABSA_TEACHER_ENABLED": "0",
            },
        ):
            with TestClient(dashboard_api.app) as client:
                viewer_info = register_viewer(client)
                viewer_h = {"Authorization": f"Bearer {viewer_info['token']}"}
                op_h = sign_in_operator(client)

                created = client.post(
                    "/api/films/FILM002/comments",
                    headers=viewer_h,
                    json={"text": "🎬 Nhạc phim quá đỉnh luôn, mà app cứ đứng hình. Tập sau ra khi nào?", "request_id": str(uuid4())},
                ).raise_for_status().json()
                msg_id = created["id"]

            # Server #1 shut down cleanly; now simulate a crash-interrupted job directly on disk with zero workers running
            async def _simulate_crash_state() -> None:
                async with db_mod.get_db(self.dash_db) as db:
                    await db.execute(
                        "UPDATE absa_jobs SET status = 'processing' WHERE message_id = ?",
                        (msg_id,),
                    )
                    await db.execute(
                        "UPDATE comment_sentiment_analyses SET status = 'pending', routing = 'queued' WHERE message_id = ?",
                        (msg_id,),
                    )
                    await db.commit()

            asyncio.run(_simulate_crash_state())
            # Also verify standalone recover_absa_jobs directly OR Server #2 startup lifespan recovery
            with TestClient(dashboard_api.app) as client2:
                op_h = sign_in_operator(client2)
                client2.post("/api/analytics/absa/flush", headers=op_h).raise_for_status()
                absa = client2.get("/api/films/FILM002/absa", headers=op_h).raise_for_status().json()
                self.assertEqual(absa["film_praise_comments"], 1)

                # Create an uncertain comment so it enters operator Active Learning review queue
                unc = client2.post(
                    "/api/films/FILM002/comments",
                    headers=viewer_h,
                    json={"text": "Cái đó thì sao nhỉ?", "request_id": str(uuid4())},
                ).raise_for_status().json()
                unc_id = unc["id"]
                client2.post("/api/analytics/absa/flush", headers=op_h).raise_for_status()

                rq = client2.get("/api/analytics/absa/review-queue", headers=op_h).raise_for_status().json()
                ids_in_q = {r["message_id"] for r in rq["items"]}
                self.assertIn(unc_id, ids_in_q)

                # Viewer cannot access review queue or active learning export
                self.assertEqual(client2.get("/api/analytics/absa/review-queue", headers=viewer_h).status_code, 403)

                # Two operators use the same displayed revision. Only the first write can succeed.
                items = client2.get("/api/analytics/absa/comments", headers=op_h).raise_for_status().json()["items"]
                viewed = next(item for item in items if item["message_id"] == msg_id)
                correction = {
                    "content_version": viewed["content_version"],
                    "label_updated_at": viewed["updated_at"],
                    "status": "labeled",
                    "intents": ["opinion", "schedule_question"],
                    "opinions": [
                        {"aspect": "music", "sentiment": "positive", "evidence": "Nhạc phim quá đỉnh"},
                        {"aspect": "playback", "sentiment": "negative", "evidence": "app cứ đứng hình"},
                    ],
                }
                url = f"/api/analytics/absa/{msg_id}"
                response = client2.put(url, headers=op_h, json=correction)
                self.assertEqual(response.status_code, 200, response.text)
                corr = response.json()
                self.assertTrue(corr["human_verified"])
                self.assertEqual(corr["routing"], "human_corrected")
                self.assertEqual(set(corr["intents"]), {"opinion", "schedule_question"})
                self.assertEqual({op["aspect"] for op in corr["opinions"]}, {"music", "playback"})
                self.assertEqual(client2.put(url, headers=op_h, json=correction).status_code, 409)

                # Reprocess on same content_version MUST NOT clobber operator human correction
                client2.post(
                    "/api/analytics/absa/reprocess",
                    headers=op_h,
                    json={"film_id": "FILM002", "only_pending": False, "allow_llm": False},
                ).raise_for_status()

                al_api = client2.get("/api/analytics/absa/active-learning", headers=op_h).raise_for_status().json()
                self.assertGreaterEqual(al_api["count"], 1)
                al_rows = export_active_learning_from_db(self.dash_db)
                self.assertEqual(al_rows[0]["label_origin"], "human_verified")
                self.assertEqual(al_rows[0]["annotation"]["opinions"][0]["aspect"], "music")

                # Feed exported Active Learning JSONL directly into corpus preparation (ViSoBERT v3 loop)
                from services.streaming.sentiment_corpus import prepare as prepare_corpus
                mini_vm = self.tmp_dir / "vm.csv"
                mini_vm.write_text(
                    "comment_id,source,text,overall,plot,acting,director,music,visual\n"
                    "1,yt,Phim hay,positive,none,none,none,none,none\n",
                    encoding="utf-8",
                )
                mini_pilot = self.tmp_dir / "pilot.json"
                mini_pilot.write_text("[]", encoding="utf-8")
                mini_auth = self.tmp_dir / "auth.jsonl"
                mini_auth.write_text("", encoding="utf-8")
                al_path = self.tmp_dir / "al.jsonl"
                al_path.write_text(json.dumps(al_rows[0], ensure_ascii=False) + "\n", encoding="utf-8")
                merged = prepare_corpus(mini_vm, mini_pilot, mini_auth, extra_active=(al_path,))
                self.assertEqual(len(merged), 2)
                self.assertEqual(merged[1]["source"], "active_learning")
                self.assertEqual(merged[1]["label_origin"], "human_verified")


if __name__ == "__main__":
    unittest.main()
