import json
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from services.streaming.sentiment_pilot import canonical, contrast_report, draft_labels, make_batch, reconcile


class SentimentPilotTests(unittest.TestCase):
    def test_selection_uses_code_points_and_verbatim_evidence(self):
        text = "🎵 Nhạc hay"
        label = dict(status="labeled", intents=["opinion"], opinions=[
            dict(aspect="music", sentiment="positive", start=2, end=10, evidence="Nhạc hay")])
        self.assertEqual(canonical(label, text), label)
        label["opinions"][0]["start"] = 3
        with self.assertRaisesRegex(ValueError, "Evidence"):
            canonical(label, text)

    def test_review_separates_pending_disagreement_and_assistance(self):
        a, b = dict(id="a", text="Tập sau khi nào?"), dict(id="b", text="Phim gì?")
        label = dict(status="labeled", intents=["schedule_question"], opinions=[])
        first = [dict(id="a", item=a, reviewer="A", annotation=label)]
        second = [dict(first[0], reviewer="B")]
        def states():
            return [r["state"] for r in reconcile([a,b], first, second)]
        self.assertEqual(states(), ["agreed", "pending"])
        second[0]["assisted"] = True
        self.assertEqual(states()[0], "assisted_agreement")
        second[0]["annotation"] = dict(label, intents=["question"])
        self.assertEqual(states()[0], "needs_review")
        with self.assertRaisesRegex(ValueError, "independent"):
            reconcile([a,b], first, first)
        second[0]["item"] = dict(a, text="changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            states()

    def test_private_messages_and_replays_excluded(self):
        with TemporaryDirectory() as temp:
            community, archive = (Path(temp) / file for file in ("community.db", "archive.db"))
            with closing(sqlite3.connect(community)) as db, db:
                db.executescript("""
                    CREATE TABLE users (id INTEGER);
                    INSERT INTO users VALUES (1);
                    CREATE TABLE messages(message_id, metadata_json, raw_text, user_id, channel, conversation_id, created_at);
                """)
                for i, channel in enumerate(("film_community", "film_support")):
                    db.execute("INSERT INTO messages VALUES (?, ?, ?, 'WEB_1', ?, 'community:F:1', '')",
                               (str(i), '{"film_id":"F"}', channel, channel))
            with closing(sqlite3.connect(archive)) as db, db:
                db.execute("CREATE TABLE track_events(id INTEGER PRIMARY KEY, envelope)")
                payload = dict(message_id="btc01", film_id="F", content="Nhạc phim hay",
                               pipeline_stage="ANALYZED_ONLY")
                for _ in range(2):
                    db.execute("INSERT INTO track_events(envelope) VALUES (?)",
                               (json.dumps(dict(type="event", payload=payload)),))
            rows = make_batch(community, archive, 5, 42)
            self.assertEqual({r["id"] for r in rows}, {"film_community:0", "btc_synthetic:btc01"})
            self.assertTrue(all("sentiment" not in row for row in rows))

    def test_bad_machine_evidence_is_not_a_label(self):
        class Client:
            model = "test"
            def generate_json(self, system, user):
                return dict(status="labeled", intents=["opinion"], opinions=[
                    dict(aspect="music", sentiment="positive", evidence="invented")])
        row, = draft_labels([dict(id="a", text="Nhạc hay", parent_text="")], Client())
        self.assertIn("error", row)
        self.assertNotIn("annotation", row)

    def test_contrasts_report_counts_whole_groups(self):
        corpus = Path(__file__).resolve().parents[1] / "data/eval/sentiment_contrasts.csv"
        result = contrast_report(corpus)
        self.assertEqual((result["cases"], result["groups"]), (60, 30))
        self.assertGreaterEqual(result["cases_correct"], 2 * result["groups_correct"])
