import re
import unittest
from collections import Counter

from services.streaming.sentiment_pilot import canonical
from scripts.build_irony_dataset import generate


class IronyDatasetTests(unittest.TestCase):
    def test_contrasts(self):
        rows = list(generate())
        self.assertEqual(Counter(r["split"] for r in rows), {"train": 7000, "dev": 1000, "test": 2000})
        self.assertEqual(len({r["id"] for r in rows}), 10000)
        self.assertEqual(len({tuple(re.findall(r"\w+", r["text"].casefold())) for r in rows}), 10000)
        splits, pairs = {}, {}
        for r in rows:
            self.assertEqual(canonical(r["annotation"], r["text"]), r["annotation"])
            for key in (r["family"], r["cue"]):
                self.assertEqual(splits.setdefault(key, r["split"]), r["split"])
            pairs.setdefault(r["pair_id"], set()).add(r["ironic"])
        self.assertEqual(len(pairs), 5000)
        self.assertTrue(all(v == {False, True} for v in pairs.values()))
        sample = next(r for r in rows if r["text"] == "Phim này tôi xem hay nha có thể ngủ hết phim")
        self.assertEqual(sample["split"], "test")
        self.assertTrue(sample["ironic"])
        self.assertEqual(sample["annotation"]["opinions"][0]["sentiment"], "negative")
