import copy
import unittest
from pathlib import Path

from scripts.audit_irony_dataset import audit, validate
from scripts.build_irony_dataset import generate


class IronyAuditTests(unittest.TestCase):
    def test_saved_files(self):
        manifest, report, _ = audit(Path("data/sentiment/irony_v1"))
        self.assertEqual(report["pairs"], 5000)
        self.assertEqual(manifest["test"]["families"], 20)

    def test_rejects_mutations(self):
        pair = list(generate())[:20:10]
        validate([("test", r) for r in pair])
        for mistake in ("offset", "missing", "duplicate", "split", "reviewed"):
            with self.subTest(mistake=mistake):
                a, b = copy.deepcopy(pair)
                rows = [("test", a), ("test", b)]
                if mistake == "offset":
                    a["annotation"]["opinions"][0]["start"] += 1
                elif mistake == "missing":
                    rows.pop()
                elif mistake == "duplicate":
                    b["id"] = a["id"]
                elif mistake == "split":
                    b["split"] = "train"
                    rows[1] = ("train", b)
                else:
                    a["reviewed"] = "false"
                with self.assertRaisesRegex(ValueError, a["family"]):
                    validate(rows)
