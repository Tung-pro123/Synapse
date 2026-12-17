"""Automated verification suite for Active Learning dual-snapshot, incremental split, weighted loss & cron retrain."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from dashboard_test_auth import register_viewer, sign_in_operator
from services.streaming.data_io import read_rows, write_rows
from services.streaming.real_comments import (
    export_active_learning_from_db,
    export_router_feedback_pairs_from_db,
)
from services.streaming.sentiment_absa import (
    ASPECT_CLASSES,
    ASPECTS,
    INTENTS,
    build_training_schedule_rows,
    is_silver_row,
    resolve_device_and_batching,
    row_sample_weight,
)
from services.streaming.sentiment_retrain import (
    _mark_consumed_watermark_chunked,
    _single_instance_lock,
    count_unconsumed_active_samples,
    run_retrain_pipeline,
)
from services.streaming.sentiment_router import partition_router_validation, train_routellm_router
from services.streaming import sentiment_runtime
from services.streaming.sentiment_split import (
    _source_bucket,
    build_incremental_splits,
    normalized_text_key,
    verify_split_integrity,
)
from services.sync_and_eval import dashboard_api, db as db_mod


def _fake_local_pred(
    rid: str,
    *,
    acting_label: str = "positive",
    acting_conf: float = 0.42,
    uncertain: bool = False,
    intents: list[str] | None = None,
) -> dict:
    aspects = {}
    for asp in ASPECTS:
        lbl = acting_label if asp == "acting" else "none"
        conf = acting_conf if asp == "acting" else 0.92
        rem = round((1.0 - conf) / 3.0, 4)
        aspects[asp] = {
            "label": lbl,
            "confidence": conf,
            "probs": {c: (conf if c == lbl else rem) for c in ASPECT_CLASSES},
        }
    return {
        "id": rid,
        "source": "film_community",
        "aspects": aspects,
        "intents": intents or ["opinion"],
        "intent_probs": {name: (0.8 if name in (intents or ["opinion"]) else 0.05) for name in INTENTS},
        "uncertain": uncertain,
        "uncertain_prob": 0.85 if uncertain else 0.05,
        "min_film_aspect_confidence": acting_conf,
    }


def _seed_frozen_splits(base_dir: Path, contrasts_path: Path) -> None:
    base_dir.mkdir(parents=True, exist_ok=True)
    train_rows = [
        {
            "id": "vm:train:1",
            "source": "vimovieabsa",
            "text": "Phim xem ổn, hình ảnh đẹp.",
            "text_key": normalized_text_key("Phim xem ổn, hình ảnh đẹp."),
            "parent_text": "",
            "aspect_labels": {"overall": "positive", "plot": "none", "acting": "none", "director": "none", "music": "none", "visual": "positive"},
            "annotation": None,
            "label_origin": "upstream",
            "split": "train",
        },
        {
            "id": "active:silver_old:111",
            "source": "active_learning",
            "upstream_message_id": "MSG_UPGRADE_ME",
            "conversation_id": "conv_train_1",
            "text": "App mở chậm nhưng xem tạm ổn.",
            "text_key": normalized_text_key("App mở chậm nhưng xem tạm ổn."),
            "parent_text": "",
            "aspect_labels": None,
            "annotation": {
                "status": "labeled",
                "intents": ["opinion"],
                "opinions": [{"aspect": "playback", "sentiment": "negative", "start": 0, "end": 11, "evidence": "App mở chậm"}],
            },
            "label_origin": "gemini_silver",
            "quality_tier": "silver",
            "sample_weight": 0.35,
            "family": "active:silver_old",
            "split": "train",
        },
    ]
    val_rows = [
        {
            "id": "vm:val:1",
            "source": "vimovieabsa",
            "text": "Cốt truyện khá cuốn hút và dễ theo dõi.",
            "text_key": normalized_text_key("Cốt truyện khá cuốn hút và dễ theo dõi."),
            "parent_text": "",
            "aspect_labels": {"overall": "none", "plot": "positive", "acting": "none", "director": "none", "music": "none", "visual": "none"},
            "annotation": None,
            "label_origin": "upstream",
            "split": "validation",
        },
    ]
    test_rows = [
        {
            "id": "syn:test:1",
            "source": "synapse_authored",
            "conversation_id": "conv_frozen_test_99",
            "text": "Âm thanh bị rè liên tục rất khó chịu.",
            "text_key": normalized_text_key("Âm thanh bị rè liên tục rất khó chịu."),
            "parent_text": "",
            "aspect_labels": None,
            "annotation": {
                "status": "labeled",
                "intents": ["opinion"],
                "opinions": [{"aspect": "playback", "sentiment": "negative", "start": 0, "end": 36, "evidence": "Âm thanh bị rè liên tục rất khó chịu"}],
            },
            "label_origin": "codex_authored",
            "family": "syn_test_fam",
            "split": "test",
        },
    ]
    write_rows(base_dir / "train.jsonl", train_rows)
    write_rows(base_dir / "validation.jsonl", val_rows)
    write_rows(base_dir / "test.jsonl", test_rows)

    contrasts_path.parent.mkdir(parents=True, exist_ok=True)
    contrasts_path.write_text(
        "group,text,film_praise,question\n"
        "g1,\"Phim này có hay không?\",0,1\n"
        "g1,\"Phim này hay lắm luôn!\",1,0\n",
        encoding="utf-8",
    )


def _seed_db_absa_rows(
    db_path: Path,
    *,
    n_gold: int = 0,
    n_silver: int = 0,
    prefix: str = "M",
) -> list[str]:
    asyncio.run(db_mod.init_db(db_path))
    ids: list[str] = []
    now = "2026-12-14T00:15:00+00:00"
    conn = sqlite3.connect(str(db_path))
    try:
        for i in range(n_gold):
            mid = f"{prefix}_GOLD_{i}"
            txt = f"Không thể khen được diễn xuất tập {prefix}-{i} chút nào cả."
            op = [{"aspect": "acting", "sentiment": "negative", "start": 0, "end": len(txt), "evidence": txt}]
            conn.execute(
                """
                INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, created_at, content_version, moderation_status)
                VALUES (?, ?, 'u1', 'film_community', ?, ?, 1, 'visible')
                """,
                (mid, f"conv_{mid}", txt, now),
            )
            conn.execute(
                """
                INSERT INTO comment_sentiment_analyses (
                    message_id, source, film_id, content_version, analysis_version,
                    parent_id, parent_text, status, routing, intents_json, opinions_json,
                    has_film_praise, has_overall_praise, has_playback_issue,
                    confidence, latency_ms, human_verified, reviewed_by, reviewed_at,
                    initial_routing, router_score, local_pred_json, teacher_pred_json,
                    disagreement, consumed_by_run_id, created_at, updated_at
                )
                VALUES (?, 'film_community', 'FILM002', 1, 'human_verified_v1',
                        NULL, '', 'labeled', 'human_corrected', '["opinion"]', ?,
                        0, 0, 0, 1.0, 20, 1, 'op1', ?,
                        'escalated_selective', 0.82, ?, ?, 1, NULL, ?, ?)
                """,
                (
                    mid,
                    json.dumps(op, ensure_ascii=False),
                    now,
                    json.dumps(_fake_local_pred(mid, acting_label="positive", acting_conf=0.45), ensure_ascii=False),
                    json.dumps({"provider": "gemini", "model": "gemini-2.5-flash", "status": "labeled", "intents": ["opinion"], "opinions": op}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            ids.append(mid)

        for i in range(n_silver):
            mid = f"{prefix}_SILV_{i}"
            txt = f"App tự nhiên văng màn hình đen ở tập {prefix}-{i} bực ghê."
            op = [{"aspect": "playback", "sentiment": "negative", "start": 0, "end": len(txt), "evidence": txt}]
            conn.execute(
                """
                INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, created_at, content_version, moderation_status)
                VALUES (?, ?, 'u2', 'film_community', ?, ?, 1, 'visible')
                """,
                (mid, f"conv_{mid}", txt, now),
            )
            conn.execute(
                """
                INSERT INTO comment_sentiment_analyses (
                    message_id, source, film_id, content_version, analysis_version,
                    parent_id, parent_text, status, routing, intents_json, opinions_json,
                    has_film_praise, has_overall_praise, has_playback_issue,
                    confidence, latency_ms, human_verified, reviewed_by, reviewed_at,
                    initial_routing, router_score, local_pred_json, teacher_pred_json,
                    disagreement, consumed_by_run_id, created_at, updated_at
                )
                VALUES (?, 'film_community', 'FILM002', 1, 'visobert-absa-v2+gemini',
                        NULL, '', 'labeled', 'escalated_selective', '["opinion"]', ?,
                        0, 0, 1, 0.9, 650, 0, NULL, NULL,
                        'escalated_selective', 0.78, ?, ?, 1, NULL, ?, ?)
                """,
                (
                    mid,
                    json.dumps(op, ensure_ascii=False),
                    json.dumps(_fake_local_pred(mid, acting_label="none", acting_conf=0.51), ensure_ascii=False),
                    json.dumps({"provider": "gemini", "model": "gemini-2.5-flash", "status": "labeled", "intents": ["opinion"], "opinions": op}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            ids.append(mid)
        conn.commit()
    finally:
        conn.close()
    return ids


class ActiveLearningRetrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.dash_db = self.tmp_dir / "al_dash.sqlite3"
        self._orig_db = db_mod.DB_PATH
        self._orig_api_db = dashboard_api.DB_PATH
        db_mod.DB_PATH = self.dash_db
        dashboard_api.DB_PATH = self.dash_db
        with sentiment_runtime._RUNTIME_LOCK:
            self._saved_cache = dict(sentiment_runtime._CACHED_BUNDLE)
            sentiment_runtime._CACHED_BUNDLE.clear()

    def tearDown(self) -> None:
        db_mod.DB_PATH = self._orig_db
        dashboard_api.DB_PATH = self._orig_api_db
        with sentiment_runtime._RUNTIME_LOCK:
            sentiment_runtime._CACHED_BUNDLE.clear()
            sentiment_runtime._CACHED_BUNDLE.update(self._saved_cache)
        self._tmp.cleanup()

    def test_retrain_lock_excludes_another_process_and_releases(self) -> None:
        lock_path = self.tmp_dir / "retrain.lock"
        program = (
            "from pathlib import Path; import sys\n"
            "from services.streaming.sentiment_retrain import _single_instance_lock\n"
            "with _single_instance_lock(Path(sys.argv[1])) as acquired:\n"
            "    print('acquired' if acquired else 'busy')\n"
        )
        with _single_instance_lock(lock_path) as acquired:
            self.assertTrue(acquired)
            result = subprocess.run(
                [sys.executable, "-c", program, str(lock_path)], capture_output=True, text=True,
                check=True, timeout=15,
            )
            self.assertEqual(result.stdout.strip(), "busy")
        result = subprocess.run(
            [sys.executable, "-c", program, str(lock_path)], capture_output=True, text=True,
            check=True, timeout=15,
        )
        self.assertEqual(result.stdout.strip(), "acquired")

    def test_consumption_skips_stale_or_removed_labels(self) -> None:
        first, stale, removed = _seed_db_absa_rows(self.dash_db, n_gold=3, n_silver=0, prefix="REV")
        samples = export_active_learning_from_db(self.dash_db, exclude_paths=())
        with sqlite3.connect(self.dash_db) as conn:
            conn.execute(
                "UPDATE comment_sentiment_analyses SET updated_at = 'changed' WHERE message_id = ?", (stale,)
            )
            conn.execute("UPDATE messages SET moderation_status = 'removed' WHERE message_id = ?", (removed,))
        self.assertEqual(_mark_consumed_watermark_chunked(self.dash_db, samples, "run-1"), 1)
        self.assertEqual(_mark_consumed_watermark_chunked(self.dash_db, samples, "run-2"), 0)
        with sqlite3.connect(self.dash_db) as conn:
            actual = dict(conn.execute("SELECT message_id, consumed_by_run_id FROM comment_sentiment_analyses"))
        self.assertEqual(actual, {first: "run-1", stale: None, removed: None})

    def test_dual_snapshot_preserved_across_escalation_and_human_edit(self) -> None:
        text_v1 = "Không thể khen được diễn xuất này"
        fake_bundle = {
            "model": object(),
            "tokenizer": object(),
            "device": "cpu",
            "logit_bias": None,
            "temperature": 1.0,
            "model_version": "visobert-absa-v2-ep4",
            "router": None,
            "router_meta": {"recommendation": "use_selective_threshold", "selective_default_tau": 0.72},
        }
        fake_local_v1 = _fake_local_pred("runtime:1", acting_label="positive", acting_conf=0.42)
        fake_teacher_v1 = {
            "valid": True,
            "provider": "gemini",
            "model": "gemini-2.5-flash",
            "uncertain": False,
            "intents": ["opinion"],
            "opinions": [{"aspect": "acting", "sentiment": "negative", "start": 0, "end": len(text_v1), "evidence": text_v1}],
        }
        fake_local_v2 = _fake_local_pred("runtime:2", acting_label="positive", acting_conf=0.95)
        call_counter = {"n": 0}

        def fake_preds_from_logits(rows, *_args, **_kwargs):
            call_counter["n"] += 1
            return [fake_local_v1 if call_counter["n"] == 1 else fake_local_v2]

        with (
            patch.dict(os.environ, {"SYNAPSE_ABSA_ENABLED": "1", "SYNAPSE_ABSA_TEACHER_ENABLED": "1"}),
            patch.object(sentiment_runtime, "_load_runtime_bundle", return_value=fake_bundle),
            patch.object(sentiment_runtime, "collect_raw_logits", return_value=(None, None, None, 12.0)),
            patch.object(sentiment_runtime, "_predictions_from_raw_logits", side_effect=fake_preds_from_logits),
            patch.object(sentiment_runtime, "query_teacher_llm", return_value=fake_teacher_v1),
            patch.object(dashboard_api, "load_official_kb", return_value={}),
            patch.object(dashboard_api, "sync_if_excel_changed", return_value=None),
        ):
            with TestClient(dashboard_api.app) as client:
                viewer_acct = register_viewer(client)
                viewer_h = {"Authorization": f"Bearer {viewer_acct['token']}"}
                sign_in_operator(client)
                op_h = {"Authorization": client.headers.pop("Authorization")}

                # Seed FILM002 so comment endpoint succeeds cleanly
                conn = sqlite3.connect(str(self.dash_db))
                conn.execute(
                    "INSERT OR REPLACE INTO kb_films (film_id, title, genre, synopsis, access_tier, runtime_minutes) "
                    "VALUES ('FILM002', 'Bức ảnh Bãi Sậy', 'Tâm lý', 'Mô tả phim', 'PLUS', 102)"
                )
                conn.commit()
                conn.close()

                res = client.post(
                    "/api/films/FILM002/comments",
                    headers=viewer_h,
                    json={"request_id": str(uuid4()), "text": text_v1},
                )
                self.assertEqual(res.status_code, 200, res.text)
                msg_id = res.json()["id"]

                fl = client.post("/api/analytics/absa/flush", headers=op_h)
                self.assertEqual(fl.status_code, 200)

                conn = sqlite3.connect(str(self.dash_db))
                conn.row_factory = sqlite3.Row
                row1 = conn.execute("SELECT * FROM comment_sentiment_analyses WHERE message_id = ?", (msg_id,)).fetchone()
                conn.close()
                self.assertIsNotNone(row1)
                self.assertEqual(row1["routing"], "escalated_selective")
                self.assertEqual(row1["initial_routing"], "escalated_selective")
                self.assertEqual(int(row1["disagreement"]), 1)
                local_snap = json.loads(row1["local_pred_json"])
                teacher_snap = json.loads(row1["teacher_pred_json"])
                self.assertAlmostEqual(local_snap["min_film_aspect_confidence"], 0.42, places=2)
                self.assertEqual(local_snap["aspects"]["acting"]["label"], "positive")
                self.assertEqual(teacher_snap["opinions"][0]["aspect"], "acting")
                self.assertEqual(teacher_snap["opinions"][0]["sentiment"], "negative")

                # Operator verifies/corrects -> snapshots & initial_routing MUST stay immutable!
                put_res = client.put(
                    f"/api/analytics/absa/{msg_id}",
                    headers=op_h,
                    json={
                        "content_version": row1["content_version"],
                        "label_updated_at": row1["updated_at"],
                        "status": "labeled",
                        "intents": ["opinion"],
                        "opinions": [{"aspect": "acting", "sentiment": "negative", "evidence": text_v1}],
                    },
                )
                self.assertEqual(put_res.status_code, 200, put_res.text)

                conn = sqlite3.connect(str(self.dash_db))
                conn.row_factory = sqlite3.Row
                row2 = conn.execute("SELECT * FROM comment_sentiment_analyses WHERE message_id = ?", (msg_id,)).fetchone()
                conn.close()
                self.assertEqual(int(row2["human_verified"]), 1)
                self.assertEqual(row2["routing"], "human_corrected")
                self.assertEqual(row2["initial_routing"], "escalated_selective")
                self.assertEqual(row2["local_pred_json"], row1["local_pred_json"])
                self.assertEqual(row2["teacher_pred_json"], row1["teacher_pred_json"])

                # Viewer edits comment -> content_version 1 -> 2 resets snapshot & human_verified
                text_v2 = "Diễn xuất tập sau rất hay"
                with patch.dict(os.environ, {"SYNAPSE_ABSA_AUDIT_RATE": "1"}):
                    patch_res = client.patch(
                        f"/api/films/FILM002/comments/{msg_id}",
                        headers=viewer_h,
                        json={"text": text_v2},
                    )
                    self.assertEqual(patch_res.status_code, 200, patch_res.text)
                    client.post("/api/analytics/absa/flush", headers=op_h)

                conn = sqlite3.connect(str(self.dash_db))
                conn.row_factory = sqlite3.Row
                row3 = conn.execute("SELECT * FROM comment_sentiment_analyses WHERE message_id = ?", (msg_id,)).fetchone()
                conn.close()
                self.assertEqual(int(row3["content_version"]), 2)
                self.assertEqual(int(row3["human_verified"]), 0)
                self.assertEqual(row3["initial_routing"], "local_visobert")
                self.assertIsNone(row3["teacher_pred_json"])
                self.assertAlmostEqual(json.loads(row3["local_pred_json"])["min_film_aspect_confidence"], 0.95, places=2)
                path = "/api/analytics/absa/review-queue"
                self.assertEqual(client.get(path, headers=viewer_h).status_code, 403)
                with patch.dict(os.environ, {"SYNAPSE_ABSA_AUDIT_RATE": "1"}):
                    queue = client.get(path, headers=op_h).json()["items"]
                matches = [item for item in queue if item["message_id"] == msg_id]
                self.assertEqual(len(matches), 1)
                self.assertEqual(matches[0]["content_version"], 2)
                self.assertTrue(matches[0]["random_audit"])

    def test_tiered_export_excludes_removed_and_assigns_gold_silver_weights(self) -> None:
        _seed_db_absa_rows(self.dash_db, n_gold=1, n_silver=1, prefix="T2")
        now = "2026-12-14T00:16:00+00:00"
        conn = sqlite3.connect(str(self.dash_db))
        try:
            # 1) Removed comment (must be excluded)
            conn.execute(
                "INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, created_at, content_version, moderation_status) "
                "VALUES ('M_REM', 'c_rem', 'u1', 'film_community', 'Bình luận spam bị xóa rồi nha', ?, 1, 'removed')",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO comment_sentiment_analyses (
                    message_id, source, film_id, content_version, analysis_version,
                    parent_id, parent_text, status, routing, intents_json, opinions_json,
                    has_film_praise, has_overall_praise, has_playback_issue,
                    confidence, latency_ms, human_verified, initial_routing, local_pred_json, created_at, updated_at
                )
                VALUES ('M_REM', 'film_community', 'FILM002', 1, 'v2', NULL, '', 'labeled', 'escalated_selective',
                        '["other"]', '[]', 0, 0, 0, 0.9, 10, 1, 'escalated_selective', ?, ?, ?)
                """,
                (json.dumps(_fake_local_pred("M_REM")), now, now),
            )
            # 2) Private support message (must be excluded)
            conn.execute(
                "INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, created_at, content_version, moderation_status) "
                "VALUES ('M_SUP', 'c_sup', 'u1', 'film_support', 'Cho em hỏi hoàn tiền gói VIP ạ', ?, 1, 'visible')",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO comment_sentiment_analyses (
                    message_id, source, film_id, content_version, analysis_version,
                    parent_id, parent_text, status, routing, intents_json, opinions_json,
                    has_film_praise, has_overall_praise, has_playback_issue,
                    confidence, latency_ms, human_verified, initial_routing, local_pred_json, created_at, updated_at
                )
                VALUES ('M_SUP', 'film_support', 'FILM002', 1, 'v2', NULL, '', 'labeled', 'escalated_selective',
                        '["question"]', '[]', 0, 0, 0, 0.9, 10, 1, 'escalated_selective', ?, ?, ?)
                """,
                (json.dumps(_fake_local_pred("M_SUP")), now, now),
            )
            # 3) Very short unverified Silver comment (< 6 chars, no parent -> excluded)
            conn.execute(
                "INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, created_at, content_version, moderation_status) "
                "VALUES ('M_SHORT', 'c_sh', 'u1', 'film_community', 'Hay!', ?, 1, 'visible')",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO comment_sentiment_analyses (
                    message_id, source, film_id, content_version, analysis_version,
                    parent_id, parent_text, status, routing, intents_json, opinions_json,
                    has_film_praise, has_overall_praise, has_playback_issue,
                    confidence, latency_ms, human_verified, initial_routing, created_at, updated_at
                )
                VALUES ('M_SHORT', 'film_community', 'FILM002', 1, 'v2', NULL, '', 'labeled', 'escalated_selective',
                        '["other"]', '[]', 0, 0, 0, 0.9, 10, 0, 'escalated_selective', ?, ?)
                """,
                (now, now),
            )
            # 4) Local-only review has no evidence that Gemini would fix the label
            txt_loc = "App chạy mượt mà nhưng diễn xuất hơi đơ một chút."
            op_loc = [{"aspect": "acting", "sentiment": "negative", "start": 23, "end": 48, "evidence": "diễn xuất hơi đơ một chút"}]
            conn.execute(
                "INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, created_at, content_version, moderation_status) "
                "VALUES ('M_LOC_FIX', 'c_lf', 'u1', 'film_community', ?, ?, 1, 'visible')",
                (txt_loc, now),
            )
            conn.execute(
                """
                INSERT INTO comment_sentiment_analyses (
                    message_id, source, film_id, content_version, analysis_version,
                    parent_id, parent_text, status, routing, intents_json, opinions_json,
                    has_film_praise, has_overall_praise, has_playback_issue,
                    confidence, latency_ms, human_verified, initial_routing, local_pred_json, teacher_pred_json, created_at, updated_at
                )
                VALUES ('M_LOC_FIX', 'film_community', 'FILM002', 1, 'human_verified_v1', NULL, '', 'labeled', 'human_corrected',
                        '["opinion"]', ?, 0, 0, 0, 1.0, 10, 1, 'local_visobert', ?, NULL, ?, ?)
                """,
                (
                    json.dumps(op_loc, ensure_ascii=False),
                    json.dumps(_fake_local_pred("M_LOC_FIX", acting_label="positive", acting_conf=0.88), ensure_ascii=False),
                    now,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        exported = export_active_learning_from_db(self.dash_db, exclude_paths=())
        by_msg = {r["upstream_message_id"]: r for r in exported}
        self.assertNotIn("M_REM", by_msg)
        self.assertNotIn("M_SUP", by_msg)
        self.assertNotIn("M_SHORT", by_msg)
        self.assertIn("T2_GOLD_0", by_msg)
        self.assertIn("T2_SILV_0", by_msg)
        self.assertEqual(by_msg["T2_GOLD_0"]["quality_tier"], "gold")
        self.assertEqual(by_msg["T2_GOLD_0"]["label_origin"], "human_verified")
        self.assertAlmostEqual(by_msg["T2_GOLD_0"]["sample_weight"], 1.0)
        self.assertEqual(by_msg["T2_SILV_0"]["quality_tier"], "silver")
        self.assertEqual(by_msg["T2_SILV_0"]["label_origin"], "gemini_silver")
        self.assertAlmostEqual(by_msg["T2_SILV_0"]["sample_weight"], 0.35)

        pairs = export_router_feedback_pairs_from_db(self.dash_db, exclude_paths=())
        pairs_by_msg = {p["upstream_message_id"]: p for p in pairs}
        self.assertNotIn("M_REM", pairs_by_msg)
        self.assertNotIn("M_SUP", pairs_by_msg)
        self.assertIn("T2_GOLD_0", pairs_by_msg)
        self.assertNotIn("T2_SILV_0", pairs_by_msg)
        self.assertNotIn("M_LOC_FIX", pairs_by_msg)

        # Verify RouteLLM trains cleanly with feedback_rows + feedback_local_preds
        router, meta = train_routellm_router(
            [],
            [],
            [],
            feedback_rows=pairs,
            feedback_local_preds=[p["local_pred"] for p in pairs],
        )
        self.assertEqual(meta["n_feedback_train"], len(pairs))
        self.assertGreaterEqual(meta["feedback_positive"], 1)
        self.assertEqual(len(router.weights), 28)

    def test_router_partition_keeps_conversation_and_parent_groups_together(self) -> None:
        rows = [
            {"id": "a", "source": "active_learning", "text": "Comment one"},
            {"id": "b", "source": "active_learning", "text": "Reply", "parent_id": "a", "conversation_id": "2"},
            {"id": "c", "source": "active_learning", "text": "Reply again", "conversation_id": "2"},
            {"id": "d", "source": "active_learning", "text": "Another conversation"},
        ]
        fit, calibration = partition_router_validation(rows, seed=42)
        self.assertEqual({frozenset(row["id"] for row in group) for group in (fit, calibration)},
                         {frozenset({"a", "b", "c"}), frozenset({"d"})})

    def test_frozen_eval_incremental_split_zero_leakage(self) -> None:
        base_dir = self.tmp_dir / "splits-v2"
        contrasts_path = self.tmp_dir / "contrasts.csv"
        _seed_frozen_splits(base_dir, contrasts_path)
        original_test = read_rows(base_dir / "test.jsonl")

        new_records = [
            # 1) Exact text overlap with frozen test -> must be blocked
            {
                "id": "active:leak_text",
                "source": "active_learning",
                "text": "Âm thanh bị rè liên tục rất khó chịu.",
                "parent_text": "",
                "annotation": {"status": "labeled", "intents": ["other"], "opinions": []},
                "label_origin": "human_verified",
                "quality_tier": "gold",
                "sample_weight": 1.0,
            },
            # 2) Same conversation_id as frozen test -> must be blocked
            {
                "id": "active:leak_conv",
                "source": "active_learning",
                "conversation_id": "conv_frozen_test_99",
                "text": "Đúng rồi mình cũng bị giống bạn ở đoạn đó luôn.",
                "parent_text": "",
                "annotation": {"status": "labeled", "intents": ["other"], "opinions": []},
                "label_origin": "human_verified",
                "quality_tier": "gold",
                "sample_weight": 1.0,
            },
            # 3) Text overlap with contrast set -> must be blocked
            {
                "id": "active:leak_contrast",
                "source": "active_learning",
                "text": "Phim này có hay không?",
                "parent_text": "",
                "annotation": {"status": "labeled", "intents": ["question"], "opinions": []},
                "label_origin": "human_verified",
                "quality_tier": "gold",
                "sample_weight": 1.0,
            },
            # 4) In-place Gold upgrade of existing Silver row in train.jsonl
            {
                "id": "active:upgrade_gold",
                "source": "active_learning",
                "upstream_message_id": "MSG_UPGRADE_ME",
                "conversation_id": "conv_train_1",
                "text": "App mở chậm nhưng xem tạm ổn.",
                "parent_text": "",
                "annotation": {
                    "status": "labeled",
                    "intents": ["opinion"],
                    "opinions": [{"aspect": "playback", "sentiment": "neutral", "start": 0, "end": 28, "evidence": "App mở chậm nhưng xem tạm ổn"}],
                },
                "label_origin": "human_verified",
                "quality_tier": "gold",
                "sample_weight": 1.0,
            },
        ]
        # 5) 10 genuinely new unseen comments (2 sharing one conversation_id)
        for i in range(10):
            conv = "conv_shared_pair" if i in (0, 1) else f"conv_new_{i}"
            txt = f"Bình luận thực tế mới số {i} khen nhạc phim rất hay."
            new_records.append({
                "id": f"active:new_{i}",
                "source": "active_learning",
                "conversation_id": conv,
                "text": txt,
                "parent_text": "",
                "annotation": {
                    "status": "labeled",
                    "intents": ["opinion"],
                    "opinions": [{"aspect": "music", "sentiment": "positive", "start": 0, "end": len(txt), "evidence": txt}],
                },
                "label_origin": "human_verified" if i % 2 == 0 else "gemini_silver",
                "quality_tier": "gold" if i % 2 == 0 else "silver",
                "sample_weight": 1.0 if i % 2 == 0 else 0.35,
            })

        splits, manifest = build_incremental_splits(
            base_dir,
            new_records,
            seed=42,
            val_ratio=0.2,
            contrast_path=contrasts_path,
        )
        # Frozen test is 100% identical
        self.assertEqual(splits["test"], original_test)
        self.assertEqual(manifest["added_counts"]["test"], 0)
        self.assertEqual(manifest["blocked_leakage_count"], 3)
        self.assertEqual(manifest["upgraded_in_place_count"], 1)
        self.assertEqual(manifest["added_counts"]["train"] + manifest["added_counts"]["validation"], 10)

        # Upgraded train row is now gold with sample_weight=1.0
        upgraded = next(r for r in splits["train"] if r.get("upstream_message_id") == "MSG_UPGRADE_ME")
        self.assertEqual(upgraded["label_origin"], "human_verified")
        self.assertEqual(upgraded["quality_tier"], "gold")
        self.assertAlmostEqual(upgraded["sample_weight"], 1.0)

        # Shared conversation_id stayed on the exact same side and integrity passes
        pair_splits = {
            sp
            for sp in ("train", "validation")
            for r in splits[sp]
            if r.get("conversation_id") == "conv_shared_pair"
        }
        self.assertEqual(len(pair_splits), 1)
        integrity = verify_split_integrity(splits, contrast_path=contrasts_path)
        self.assertTrue(all(integrity["checks"].values()))

    def test_weighted_loss_and_silver_excluded_from_validation_selection(self) -> None:
        self.assertEqual(_source_bucket([{"source": "active_learning"}]), "synapse_btc")
        self.assertEqual(_source_bucket([{"source": "vimovieabsa"}]), "vimovieabsa")

        rows = [
            {"id": "1", "source": "vimovieabsa", "text": "a", "label_origin": "upstream"},
            {"id": "2", "source": "active_learning", "text": "b", "label_origin": "human_verified", "quality_tier": "gold"},
            {"id": "3", "source": "active_learning", "text": "c", "label_origin": "gemini_silver", "quality_tier": "silver"},
        ]
        sched = build_training_schedule_rows(rows, synapse_oversample=8, silver_oversample=2)
        self.assertEqual(sum(1 for r in sched if r["id"] == "1"), 1)
        self.assertEqual(sum(1 for r in sched if r["id"] == "2"), 8)
        self.assertEqual(sum(1 for r in sched if r["id"] == "3"), 2)
        self.assertAlmostEqual(row_sample_weight(rows[1]), 1.0)
        self.assertAlmostEqual(row_sample_weight(rows[2]), 0.35)
        self.assertFalse(is_silver_row(rows[1]))
        self.assertTrue(is_silver_row(rows[2]))

        # Validation Gold-only filter excludes silver
        val_only_gold = [r for r in rows if not is_silver_row(r)]
        self.assertEqual([r["id"] for r in val_only_gold], ["1", "2"])

        if importlib.util.find_spec("torch") is not None:
            import torch
            from services.streaming.sentiment_absa import focal_cross_entropy

            # Construct asymmetric logits so sample 0 (gold, w=1.0) has larger loss than sample 1 (silver, w=0.35)
            logits_w = torch.tensor([[0.1, 0.2, 2.0, 0.1], [0.1, 2.0, 0.2, 0.1]], dtype=torch.float32, requires_grad=True)
            logits_u = logits_w.detach().clone().requires_grad_(True)
            targets = torch.tensor([1, 1], dtype=torch.long)
            weights = torch.tensor([1.0, 0.35], dtype=torch.float32)

            loss_w = focal_cross_entropy(logits_w, targets, gamma=0.0, sample_weights=weights)
            loss_u = focal_cross_entropy(logits_u, targets, gamma=0.0, sample_weights=None)
            self.assertGreater(float(loss_w.item()), float(loss_u.item()))
            loss_w.backward()
            # Gradient norm on gold sample (w=1.0) exceeds silver sample scaled down to 0.35
            self.assertGreater(float(logits_w.grad[0].abs().sum().item()), float(logits_w.grad[1].abs().sum().item()))

            # Verify VRAM Headroom Guard branches cleanly
            class _FakeCudaTorch:
                class cuda:
                    @staticmethod
                    def is_available() -> bool:
                        return True

                    @staticmethod
                    def mem_get_info() -> tuple[int, int]:
                        return (int(1.5 * 1024**3), int(8 * 1024**3))

                @staticmethod
                def device(name: str) -> str:
                    return name

            dev, micro_bs, accum, policy = resolve_device_and_batching(_FakeCudaTorch, 32, vram_guard=True)
            self.assertEqual(dev, "cuda")
            self.assertEqual(micro_bs, 8)
            self.assertEqual(accum, 4)
            self.assertIn("cuda_microbatch_guard", policy)

            class _FakeLowVramTorch(_FakeCudaTorch):
                class cuda(_FakeCudaTorch.cuda):
                    @staticmethod
                    def mem_get_info() -> tuple[int, int]:
                        return (int(0.8 * 1024**3), int(8 * 1024**3))

            dev2, _, _, policy2 = resolve_device_and_batching(_FakeLowVramTorch, 32, vram_guard=True)
            self.assertEqual(dev2, "cpu")
            self.assertIn("cpu_vram_guard", policy2)

    def test_promotion_gate_blocks_degraded_model_and_hot_reloads_winner(self) -> None:
        base_splits = self.tmp_dir / "splits-v2"
        contrasts_path = self.tmp_dir / "contrasts.csv"
        models_root = self.tmp_dir / "models"
        prev_model = models_root / "visobert-absa-v2"
        prev_model.mkdir(parents=True, exist_ok=True)
        _seed_frozen_splits(base_splits, contrasts_path)
        _seed_db_absa_rows(self.dash_db, n_gold=10, n_silver=195, prefix="PG")

        prev_report = {
            "test": {
                "film6_mean_polarity_macro_f1": 0.72,
                "synapse_any_film_praise": {"f1": 0.85},
                "aspects": {"playback": {"classes": {"negative": {"f1": 0.80}}}},
            },
            "contrast_sets": {"groups_correct": 25},
        }
        gold_path = self.tmp_dir / "gold.jsonl"
        write_rows(gold_path, [{
            "id": "gold:held-out", "source": "active_learning", "text": "Canh hanh dong doan mo dau kha guong",
            "quality_tier": "gold", "label_origin": "human_verified",
            "annotation": {"status": "labeled", "intents": ["opinion"], "opinions": []},
        }])
        (prev_model / "best_model.pt").touch()
        prev_report["evaluation"] = {
            "method": "absa-v1", "test_sha256": "a" * 64, "contrast_sha256": "b" * 64, "test_count": 2,
        }
        prev_report["contrast_sets"]["groups"] = 30
        eval_mock = patch(
            "services.streaming.sentiment_retrain.evaluate_checkpoint",
            side_effect=lambda model_dir, *_: json.loads((model_dir / "eval_report.json").read_text(encoding="utf-8")),
        )
        eval_mock.start()
        self.addCleanup(eval_mock.stop)
        (prev_model / "eval_report.json").write_text(json.dumps(prev_report), encoding="utf-8")

        def make_fake_train(film6: float, praise: float, pb_neg: float, contrasts_ok: int):
            def _train(*, output_dir: Path, **_kw):
                output_dir.mkdir(parents=True, exist_ok=True)
                rep = {
                    "test": {
                        "film6_mean_polarity_macro_f1": film6,
                        "synapse_any_film_praise": {"f1": praise},
                        "aspects": {"playback": {"classes": {"negative": {"f1": pb_neg}}}},
                    },
                    "contrast_sets": {"groups_correct": contrasts_ok, "groups": 30},
                    "evaluation": prev_report["evaluation"],
                }
                (output_dir / "best_model.pt").touch()
                (output_dir / "tokenizer").mkdir()
                (output_dir / "tokenizer" / "tokenizer.json").write_text("{}", encoding="utf-8")
                (output_dir / "eval_report.json").write_text(json.dumps(rep), encoding="utf-8")
                return rep

            return _train

        def fake_router(*, router_out_path: Path, model_dir: Path, **_kw):
            router_out_path.parent.mkdir(parents=True, exist_ok=True)
            router_out_path.write_text(json.dumps({"recommendation": "adopt_routellm", "backbone_model_dir": str(model_dir)}), encoding="utf-8")
            return {"recommendation": "adopt_routellm"}

        manifest_path = models_root / "active_manifest.json"

        # 1) Degraded candidate MUST be rejected; manifest & consumed watermark untouched
        rej = run_retrain_pipeline(
            db_path=self.dash_db,
            base_splits_dir=base_splits,
            contrasts_path=contrasts_path,
            models_root=models_root,
            prev_model_dir=prev_model,
            gold_path=gold_path,
            manifest_path=manifest_path,
            out_version="v3_bad",
            train_fn=make_fake_train(0.68, 0.86, 0.81, 24),
            router_fn=fake_router,
            regression_eval_fn=lambda _d, rows: {"n_regression": len(rows), "exact_match_rate": 0.9, "escalation_rate": 0.1},
        )
        self.assertEqual(rej["status"], "rejected")
        self.assertFalse(manifest_path.exists())
        self.assertEqual(count_unconsumed_active_samples(self.dash_db)["total"], 205)

        # 2) Winning candidate passes all 4 gates -> manifest swapped, watermark stamped, reload invoked
        reload_called = {"count": 0}

        def fake_reload():
            reload_called["count"] += 1
            if reload_called["count"] == 1:
                return {"ok": False, "status_code": 422}
            def fake_bundle(model_dir, router_path, device, *, run_id, warmup):
                self.assertTrue(warmup)
                return {"model_dir": str(model_dir), "router_path": str(router_path), "run_id": run_id}
            with (
                patch.dict(os.environ, {"SYNAPSE_ABSA_MANIFEST_PATH": str(manifest_path)}),
                patch.object(sentiment_runtime, "_build_bundle_from_disk", side_effect=fake_bundle),
            ):
                return sentiment_runtime.activate_prepared_candidate("v3_good")

        def reg_eval(model_dir: Path, rows: list[dict]):
            if "visobert-absa-v2" in str(model_dir):
                return {"n_regression": len(rows), "exact_match_rate": 0.50, "escalation_rate": 0.80}
            return {"n_regression": len(rows), "exact_match_rate": 0.90, "escalation_rate": 0.20}

        win = run_retrain_pipeline(
            db_path=self.dash_db,
            base_splits_dir=base_splits,
            contrasts_path=contrasts_path,
            models_root=models_root,
            prev_model_dir=prev_model,
            gold_path=gold_path,
            manifest_path=manifest_path,
            out_version="v3_good",
            train_fn=make_fake_train(0.735, 0.88, 0.84, 27),
            router_fn=fake_router,
            regression_eval_fn=reg_eval,
            reload_fn=fake_reload,
            promote=True,
        )
        self.assertEqual(win["status"], "pending_confirmation")
        self.assertFalse(manifest_path.exists())
        self.assertEqual(count_unconsumed_active_samples(self.dash_db)["total"], 205)
        win = run_retrain_pipeline(
            db_path=self.dash_db, models_root=models_root, manifest_path=manifest_path,
            resume_run="v3_good", reload_fn=fake_reload,
        )
        self.assertEqual(win["status"], "promoted")
        self.assertTrue(manifest_path.is_file())
        self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8"))["run_id"], "v3_good")
        self.assertEqual(reload_called["count"], 2)
        self.assertEqual(count_unconsumed_active_samples(self.dash_db)["total"], 0)

        # Verify POST /api/analytics/absa/reload-model RBAC + loopback token
        with (
            patch.dict(os.environ, {"SYNAPSE_RELOAD_TOKEN": "secret-cron-token"}),
            patch.object(dashboard_api, "reload_runtime_bundle", return_value={"reloaded": True, "model_version": "visobert-absa-v3_good-ep4"}),
            patch.object(dashboard_api, "load_official_kb", return_value={}),
            patch.object(dashboard_api, "sync_if_excel_changed", return_value=None),
        ):
            with TestClient(dashboard_api.app) as client:
                viewer_acct = register_viewer(client)
                viewer_h = {"Authorization": f"Bearer {viewer_acct['token']}"}
                sign_in_operator(client)
                op_h = {"Authorization": client.headers.pop("Authorization")}
                self.assertEqual(client.post("/api/analytics/absa/reload-model", headers=viewer_h).status_code, 403)
                ok_op = client.post("/api/analytics/absa/reload-model", headers=op_h)
                self.assertEqual(ok_op.status_code, 200)
                self.assertTrue(ok_op.json()["reloaded"])
                ok_tok = client.post(
                    "/api/analytics/absa/reload-model",
                    headers={"X-Synapse-Reload-Token": "secret-cron-token"},
                )
                self.assertEqual(ok_tok.status_code, 200)

    def test_cron_batch_threshold_fast_skip_and_consumed_watermark(self) -> None:
        base_splits = self.tmp_dir / "splits-v2"
        contrasts_path = self.tmp_dir / "contrasts.csv"
        models_root = self.tmp_dir / "models"
        _seed_frozen_splits(base_splits, contrasts_path)
        _seed_db_absa_rows(self.dash_db, n_gold=5, n_silver=10, prefix="C1")

        def fail_if_train_called(**_kw):
            raise AssertionError("PyTorch training must NOT run when batch is below threshold")

        # 1) 15 rows (< 200 total and < 50 Gold) -> fast skip, 0 GPU training
        skip1 = run_retrain_pipeline(
            db_path=self.dash_db,
            base_splits_dir=base_splits,
            contrasts_path=contrasts_path,
            models_root=models_root,
            out_version="cron_day1",
            train_fn=fail_if_train_called,
            router_fn=fail_if_train_called,
        )
        self.assertEqual(skip1["status"], "skipped")
        self.assertIn("SKIPPED_BATCH_TOO_SMALL", skip1["reason"])

        conn = sqlite3.connect(str(self.dash_db))
        run_row = conn.execute("SELECT status, unconsumed_gold_count, unconsumed_silver_count FROM absa_retrain_runs WHERE run_id = 'cron_day1'").fetchone()
        conn.close()
        self.assertEqual(run_row, ("skipped", 5, 10))

        # 2) Batch qualifies, but missing baseline evidence blocks promotion.
        _seed_db_absa_rows(self.dash_db, n_gold=0, n_silver=190, prefix="C2")
        def fake_cron_router(*, router_out_path: Path, **_kw):
            router_out_path.parent.mkdir(parents=True, exist_ok=True)
            router_out_path.write_text("{}", encoding="utf-8")
            return {"recommendation": "adopt_routellm"}

        promo = run_retrain_pipeline(
            db_path=self.dash_db,
            base_splits_dir=base_splits,
            contrasts_path=contrasts_path,
            models_root=models_root,
            prev_model_dir=models_root / "no_prev_model",
            out_version="cron_day2",
            train_fn=lambda *, output_dir, **_kw: (
                output_dir.mkdir(parents=True, exist_ok=True)
                or {
                    "test": {
                        "film6_mean_polarity_macro_f1": 0.74,
                        "synapse_any_film_praise": {"f1": 0.87},
                        "aspects": {"playback": {"classes": {"negative": {"f1": 0.82}}}},
                    },
                    "contrast_sets": {"groups_correct": 27},
                }
            ),
            router_fn=fake_cron_router,
            regression_eval_fn=lambda _d, rows: {"n_regression": len(rows), "exact_match_rate": 0.9, "escalation_rate": 0.1},
        )
        self.assertEqual(promo["status"], "rejected")
        self.assertIn("INVALID_EVALUATION_EVIDENCE", promo["reason"])
        self.assertEqual(count_unconsumed_active_samples(self.dash_db)["total"], 205)
        self.assertFalse((models_root / "active_manifest.json").exists())

        # 4) Active single-instance lock prevents overlapping cron runs
        lock_file = models_root / "retrain.lock"
        lock_file.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        try:
            locked = run_retrain_pipeline(
                db_path=self.dash_db,
                base_splits_dir=base_splits,
                contrasts_path=contrasts_path,
                models_root=models_root,
                force=True,
                train_fn=fail_if_train_called,
            )
            self.assertEqual(locked["reason"], "SKIPPED_ALREADY_RUNNING")
        finally:
            lock_file.unlink(missing_ok=True)

    def test_warm_swap_reload_zero_request_drop_and_rollback_on_corrupt_ckpt(self) -> None:
        manifest_path = self.tmp_dir / "active_manifest.json"
        dir_v2 = self.tmp_dir / "v2"
        dir_v3 = self.tmp_dir / "v3"
        dir_corrupt = self.tmp_dir / "corrupt"
        for d in (dir_v2, dir_v3):
            (d / "tokenizer").mkdir(parents=True, exist_ok=True)
            (d / "best_model.pt").write_bytes(b"mock")
        manifest_path.write_text(
            json.dumps({"run_id": "v2", "model_dir": str(dir_v2), "router_path": str(dir_v2 / "r.json")}),
            encoding="utf-8",
        )

        def fake_build_bundle(resolved_model_dir: Path, resolved_router_path: Path, req_dev: str, *, run_id=None, warmup=False):
            if "corrupt" in str(resolved_model_dir):
                raise ValueError("Simulated corrupt checkpoint during warm preload")
            if warmup:
                # Simulate realistic disk load + warmup latency OFF _RUNTIME_LOCK
                time.sleep(0.05)
            ver = "visobert-absa-v3-ep4" if "v3" in str(resolved_model_dir) else "visobert-absa-v2-ep4"
            return {
                "model": ver,
                "tokenizer": object(),
                "device": "cpu",
                "logit_bias": None,
                "temperature": 1.0,
                "model_version": ver,
                "model_dir": str(resolved_model_dir),
                "router_path": str(resolved_router_path),
                "run_id": run_id,
                "router": None,
                "router_meta": {},
            }

        def fake_collect(model_tag, _tok, rows, **_kw):
            return (model_tag, None, None, 1.0)

        def fake_preds(rows, raw_a, *_args, **_kw):
            return [_fake_local_pred(rows[0]["id"], acting_label="positive", acting_conf=0.92)]

        with (
            patch.dict(os.environ, {"SYNAPSE_ABSA_ENABLED": "1", "SYNAPSE_ABSA_TEACHER_ENABLED": "0"}),
            patch.object(sentiment_runtime, "_build_bundle_from_disk", side_effect=fake_build_bundle),
            patch.object(sentiment_runtime, "collect_raw_logits", side_effect=fake_collect),
            patch.object(sentiment_runtime, "_predictions_from_raw_logits", side_effect=fake_preds),
        ):
            # Initial load hits v2
            first = sentiment_runtime.analyze_comment_absa("Phim diễn xuất hay", manifest_path=manifest_path)
            self.assertEqual(first["model_version"], "visobert-absa-v2-ep4")

            # Point manifest to v3 and run 20 concurrent reader threads DURING warm reload
            manifest_path.write_text(
                json.dumps({"run_id": "v3", "model_dir": str(dir_v3), "router_path": str(dir_v3 / "r.json")}),
                encoding="utf-8",
            )
            results: list[str] = []

            def reader_task(idx: int) -> str:
                out = sentiment_runtime.analyze_comment_absa(
                    f"Diễn xuất rất hay {idx}",
                    manifest_path=manifest_path,
                )
                return out["model_version"]

            with ThreadPoolExecutor(max_workers=21) as pool:
                reload_fut = pool.submit(sentiment_runtime.reload_runtime_bundle, manifest_path=manifest_path, warmup=True)
                read_futs = [pool.submit(reader_task, i) for i in range(20)]
                reload_info = reload_fut.result(timeout=10)
                results = [f.result(timeout=10) for f in read_futs]

            self.assertTrue(reload_info["reloaded"])
            self.assertEqual(reload_info["model_version"], "visobert-absa-v3-ep4")
            self.assertEqual(len(results), 20)
            self.assertTrue(all(v in {"visobert-absa-v2-ep4", "visobert-absa-v3-ep4"} for v in results))

            # Post-swap reads serve v3 immediately
            after = sentiment_runtime.analyze_comment_absa("Phim diễn xuất hay", manifest_path=manifest_path)
            self.assertEqual(after["model_version"], "visobert-absa-v3-ep4")

            # Corrupt checkpoint reload MUST fail cleanly while keeping active v3 alive!
            manifest_path.write_text(
                json.dumps({"run_id": "v4_bad", "model_dir": str(dir_corrupt), "router_path": str(dir_corrupt / "r.json")}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                sentiment_runtime.reload_runtime_bundle(manifest_path=manifest_path, warmup=True)

            still_v3 = sentiment_runtime.analyze_comment_absa("Phim diễn xuất hay", manifest_path=manifest_path)
            self.assertEqual(still_v3["model_version"], "visobert-absa-v3-ep4")


if __name__ == "__main__":
    unittest.main()
