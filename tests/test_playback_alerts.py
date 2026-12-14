from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from services.sync_and_eval import db
from services.sync_and_eval.playback_alerts import refresh_playback_alert


class PlaybackAlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_counts_distinct_viewers_and_revises_existing_alert(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "alerts.sqlite3"
            await db.init_db(path)
            async with db.get_db(path) as connection:
                async def add(message, viewer, second, *, source="film_community", film="FILM001"):
                    time = f"2026-12-14T03:00:{second:02}+00:00"
                    await connection.execute(
                        "INSERT INTO messages(message_id,conversation_id,user_id,channel,raw_text,created_at)"
                        " VALUES (?,?,?,?,?,?)",
                        (message, "discussion", f"WEB_{viewer}", source, "Video đứng hình", time),
                    )
                    await connection.execute(
                        """INSERT INTO comment_sentiment_analyses
                        (message_id,source,film_id,analysis_version,status,routing,has_playback_issue,created_at,updated_at)
                        VALUES (?,?,?,'test','labeled','test',1,?,?)""", (message, source, film, time, time),
                    )

                async def refresh():
                    await refresh_playback_alert(connection, "FILM001", "2026-12-14T03:01:00+00:00", 3, 60)
                    return await (await connection.execute(
                        "SELECT alert_id,status,viewer_count FROM film_playback_alerts ORDER BY alert_id"
                    )).fetchall()

                await add("one", 1, 0)
                await add("repeat", 1, 15)
                await add("two", 2, 20)
                await add("other-film", 3, 25, film="FILM002")
                await add("private", 3, 26, source="film_support")
                self.assertEqual(await refresh(), [])
                await add("three", 3, 30)
                first = [tuple(row) for row in await refresh()]
                self.assertEqual(first[0][1:], ("active", 3))
                await add("four", 4, 40)
                self.assertEqual([tuple(row) for row in await refresh()], [(first[0][0], "active", 4)])
                await connection.commit()
            async with db.get_db(path) as connection:
                await connection.execute("BEGIN IMMEDIATE")
                self.assertEqual([tuple(row) for row in await refresh()], [(first[0][0], "active", 4)])
                await connection.execute("UPDATE messages SET content_version=2 WHERE message_id='three'")
                await connection.execute("UPDATE messages SET moderation_status='removed' WHERE message_id='four'")
                self.assertEqual([tuple(row) for row in await refresh()], [(first[0][0], "cleared", 2)])
