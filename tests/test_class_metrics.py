import unittest

from services.sync_and_eval.dataset import evaluate


class ClassMetricsTests(unittest.TestCase):
    def test_missing_rare_label_and_unexpected_prediction(self):
        labels = [{"id": str(i), "gold": value} for i, value in enumerate(["A", "A", "B"])]
        predictions = [{"message_id": "0", "action": "A"}, {"message_id": "1", "action": "C"}]
        report = evaluate(predictions, labels, "id", "gold")
        scores = {row["label"]: row for row in report["per_class"]}
        self.assertEqual(report["missing"], 1)
        self.assertEqual(scores["A"]["precision"], 1)
        self.assertEqual(scores["A"]["recall"], 0.5)
        self.assertEqual(scores["B"]["recall"], 0)
        self.assertEqual(scores["C"]["support"], 0)
        self.assertAlmostEqual(report["macro_f1"], 2 / 9)
