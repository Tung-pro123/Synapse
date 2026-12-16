from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from services.ai_engine.trends import TrendQuery, _dashboard_absa_summary
from services.sync_and_eval import dashboard_api as api, db


class AbsaStatisticsTests(unittest.IsolatedAsyncioTestCase):
    async def test_pending_and_obsolete_labels_are_consistent(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "statistics.sqlite3"
            when = "2026-12-14T03:00:00+00:00"
            with patch.object(api, "DB_PATH", path), patch.object(db, "DB_PATH", path):
                await db.init_db(path)
                async with db.get_db(path) as connection:
                    for idx, version, message_version, moderation, source, status in (
                        ("pending", 1, 1, "visible", "film_community", "pending"),
                        ("valid", 1, 1, "visible", "film_community", "labeled"),
                        ("uncertain", 1, 1, "visible", "film_community", "uncertain"),
                        ("stale", 1, 2, "visible", "film_community", "labeled"),
                        ("removed", 1, 1, "removed", "film_community", "labeled"),
                        ("private", 1, 1, "visible", "film_support", "labeled"),
                    ):
                        await connection.execute(
                            "INSERT INTO messages (message_id,conversation_id,user_id,channel,raw_text,created_at,content_version,moderation_status) VALUES (?,?,?,?,?,?,?,?)",
                            (idx, "conversation", "WEB_1", source, idx, when, message_version, moderation),
                        )
                        await api.upsert_comment_sentiment_analysis(
                            connection, message_id=idx, source=source, film_id="FILM001",
                            content_version=version, analysis_version="test", status=status, routing="test",
                            parent_id=None, parent_text="", intents=[], opinions=[], has_film_praise=True, has_overall_praise=True,
                            has_playback_issue=True, confidence=0.8, latency_ms=0, created_at=when, updated_at=when,
                        )
                    await connection.commit()
                film = await api.get_film_absa_summary("FILM001")
                dashboard = (await api.get_film_sentiment_trends(None, None))["absa_summary"]
                outside = (await api.get_film_sentiment_trends("2026-12-15", "2026-12-16"))["absa_summary"]
                self.assertEqual(outside["processed_comments"] + outside["pending_comments"], 0)
                labels = await api.get_absa_labeled_comments(
                    film_id="FILM001", limit=40, user={"role": "operator"}
                )
                self.assertEqual({row["message_id"] for row in labels["items"]}, {"pending", "valid", "uncertain"})
                stop = datetime(2026, 12, 14, 4, tzinfo=timezone.utc).timestamp()
                answer = _dashboard_absa_summary(path, "FILM001", TrendQuery("total", "all", 0, stop, 10))
                async with db.get_db(path) as connection:
                    await connection.execute(
                        "UPDATE comment_sentiment_analyses SET updated_at='2026-12-15T00:00:00+00:00' WHERE message_id='valid'"
                    )
                    await connection.commit()
                earlier = _dashboard_absa_summary(path, "FILM001", TrendQuery("total", "all", 0, stop, 10))
                async with db.get_db(path) as connection:
                    await api.enqueue_absa_job(
                        connection, message_id="pending", source="film_community", film_id="FILM001",
                        text="pending", parent_id=None, parent_text="", content_version=1, created_at=when,
                    )
                    await connection.execute("UPDATE absa_jobs SET status='failed' WHERE message_id='pending'")
                    await connection.commit()
                failed = await api.get_absa_labeled_comments(
                    q="FILM001", status="failed", newest_first=True, limit=40, user={"role": "operator"}
                )
                self.assertEqual([(row["message_id"], row["status"]) for row in failed["items"]],
                                 [("pending", "failed")])
                pending = await api.get_absa_labeled_comments(
                    status="pending", limit=40, user={"role": "operator"}
                )
                self.assertEqual(pending["items"], [])
            for summary in (film, dashboard):
                self.assertEqual(summary["denominator_public_comments"], 2)
                self.assertEqual(summary["pending_comments"], 1)
                self.assertEqual(summary["film_praise_comments"], 1)
                self.assertEqual(summary["playback_issue_comments"], 1)
            self.assertEqual((answer["total"], answer["pending"], answer["film_praise"]), (2, 1, 1))
            self.assertEqual((earlier["total"], earlier["pending"], earlier["film_praise"]), (1, 2, 0))
