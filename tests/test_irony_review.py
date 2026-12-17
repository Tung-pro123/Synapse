import json
import unittest
from pathlib import Path

from scripts.audit_irony_dataset import read
from scripts.review_irony_dataset import blind_queue, reconcile


class IronyReviewTests(unittest.TestCase):
    def test_seeded_review_batch_varies_without_changing_split_size(self):
        root = Path("data/sentiment/irony_v1")
        first = blind_queue(root, "dev", seed=42)
        self.assertEqual(first, blind_queue(root, "dev", seed=42))
        self.assertEqual(len(first), 20)
        self.assertNotEqual(first, blind_queue(root, "dev", seed=43))

    def test_blind_queue(self):
        queue = blind_queue(Path("data/sentiment/irony_v1"))
        self.assertEqual(len(queue), 200)
        self.assertTrue(all(set(item) == {"id", "text", "parent_text"} for item in queue))
        self.assertEqual(queue, json.loads(json.dumps(queue, ensure_ascii=False)))

    def test_unknown_conflict_and_agreement(self):
        item = read(Path("data/sentiment/irony_v1/test.jsonl"))[0]
        queue = {item["id"]: item}
        first = dict(id=item["id"], reviewer="a", annotation=item["annotation"], ironic=None, reason="ambiguous")
        second = dict(first, reviewer="b", ironic=False)
        self.assertEqual(reconcile(queue, [first, second])[1], [item["id"]])
        result, conflicts = reconcile(queue, [first, dict(first, reviewer="b")])
        self.assertFalse(conflicts)
        self.assertIsNone(result[0]["ironic"])
        self.assertEqual(result[0]["split"], "test")
