import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from services.streaming.sentiment_retrain import _ensure_retrain_tables_sync
from services.sync_and_eval import dashboard_api
from services.sync_and_eval.db import get_db, init_db


LEGACY_ABSA_SCHEMA = """
CREATE TABLE comment_sentiment_analyses (
    message_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    film_id TEXT,
    content_version INTEGER NOT NULL DEFAULT 1,
    analysis_version TEXT NOT NULL,
    parent_id TEXT,
    parent_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    routing TEXT NOT NULL,
    intents_json TEXT NOT NULL DEFAULT '[]',
    opinions_json TEXT NOT NULL DEFAULT '[]',
    has_film_praise INTEGER NOT NULL DEFAULT 0,
    has_overall_praise INTEGER NOT NULL DEFAULT 0,
    has_playback_issue INTEGER NOT NULL DEFAULT 0,
    confidence REAL NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    human_verified INTEGER NOT NULL DEFAULT 0,
    reviewed_by TEXT,
    reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO comment_sentiment_analyses (
    message_id, source, film_id, analysis_version, status, routing,
    intents_json, opinions_json, has_film_praise, human_verified, reviewed_by, created_at, updated_at
) VALUES (
    'old', 'film_community', 'FILM002', 'v2', 'labeled', 'human_corrected',
    '["opinion"]', '[{"aspect":"overall","sentiment":"positive","evidence":"Phim hay","start":0,"end":8}]',
    1, 1, 'reviewer', '2026-12-14', '2026-12-14'
);
"""


class AbsaDbMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_init_is_repeatable_and_worker_can_write(self):
        for state in ("fresh", "legacy", "partial", "nightly_first"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as folder:
                db_path = Path(folder) / "dashboard.sqlite3"
                original = None
                if state != "fresh":
                    with closing(sqlite3.connect(db_path)) as db:
                        db.executescript(LEGACY_ABSA_SCHEMA)
                        original = db.execute("SELECT * FROM comment_sentiment_analyses").fetchone()
                        if state == "partial":
                            db.execute("ALTER TABLE comment_sentiment_analyses ADD COLUMN consumed_by_run_id TEXT")
                            db.execute("UPDATE comment_sentiment_analyses SET consumed_by_run_id = 'earlier-run'")
                        db.commit()
                if state == "nightly_first":
                    for _ in range(2):
                        _ensure_retrain_tables_sync(db_path)
                    with closing(sqlite3.connect(db_path)) as db:
                        self.assert_batch_index(db)

                for _ in range(2):
                    await init_db(db_path)
                with closing(sqlite3.connect(db_path)) as db:
                    self.assert_batch_index(db)
                    columns = {r[1] for r in db.execute("PRAGMA table_info(comment_sentiment_analyses)")}
                    self.assertTrue(
                        {"initial_routing", "router_score", "local_pred_json", "teacher_pred_json", "disagreement",
                         "consumed_by_run_id"} <= columns
                    )
                    if original is not None:
                        stored = db.execute("SELECT * FROM comment_sentiment_analyses WHERE message_id = 'old'").fetchone()
                        self.assertEqual(stored[:len(original)], original)
                        self.assertEqual(
                            db.execute("SELECT consumed_by_run_id FROM comment_sentiment_analyses").fetchone()[0],
                            "earlier-run" if state == "partial" else None,
                        )

                async with get_db(db_path) as db:
                    await dashboard_api.enqueue_absa_job(
                        db, message_id="new", source="film_community", film_id="FILM002",
                        text="Phim hay", parent_id=None, parent_text="", content_version=1,
                        created_at="2026-12-14T00:00:00+00:00", allow_llm=False,
                    )
                    await db.commit()
                prediction = {
                    "model_version": "test-model", "status": "labeled", "routing": "local_visobert",
                    "intents": ["opinion"], "opinions": [], "has_film_praise": False,
                    "has_overall_praise": False, "has_playback_issue": False, "confidence": 0.8,
                    "latency_ms": 1, "local_prediction": {"aspects": {}},
                }
                with patch.object(dashboard_api, "analyze_comment_absa", return_value=prediction):
                    self.assertTrue(await dashboard_api.process_next_absa_job(db_path, ignore_available_at=True))
                with closing(sqlite3.connect(db_path)) as db:
                    self.assertEqual(
                        db.execute("SELECT status FROM absa_jobs WHERE message_id = 'new'").fetchone(), ("done",)
                    )
                    self.assertEqual(
                        db.execute(
                            "SELECT initial_routing, local_pred_json, consumed_by_run_id "
                            "FROM comment_sentiment_analyses WHERE message_id = 'new'"
                        ).fetchone(),
                        ("local_visobert", '{"aspects": {}}', None),
                    )

    def assert_batch_index(self, db):
        self.assertEqual(
            [r[2] for r in db.execute("PRAGMA index_info(idx_comment_absa_al_batch)")],
            ["consumed_by_run_id", "human_verified", "routing", "status"],
        )
