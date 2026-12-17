import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts.sample_irony_audit import enqueue, resolve


class AuditSamplingTests(unittest.TestCase):
    def test_rate_retry_revision_and_privacy(self):
        item = dict(source="web", id="c", revision=1, model_version="v2",
                    text="user@example.com", user_id="secret")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.sqlite"
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(enqueue(db, item, rate=0), 0)
                self.assertEqual(enqueue(db, item, rate=1), 1)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(enqueue(db, item, rate=1), 0)
                self.assertEqual(enqueue(db, dict(item, revision=2), rate=1), 1)
                self.assertFalse(resolve(db, "web", "c", 1, current_revision=2))
                self.assertFalse(resolve(db, "web", "c", 2, current_revision=3))
                self.assertTrue(resolve(db, "web", "c", 2, current_revision=2))
                self.assertNotIn("example.com", str(list(db.iterdump())))
                self.assertNotIn("secret", str(list(db.iterdump())))
