import copy
import unittest

from services.streaming.sentiment_retrain import evaluate_promotion_gate


def evaluation_report():
    return {
        "evaluation": {"method": "absa-v1", "test_sha256": "a" * 64, "contrast_sha256": "b" * 64, "test_count": 12},
        "test": {
            "film6_mean_polarity_macro_f1": 0.75,
            "synapse_any_film_praise": {"f1": 0},
            "aspects": {"playback": {"classes": {"negative": {"f1": 0.8}}}},
        },
        "contrast_sets": {"groups": 12, "groups_correct": 9},
    }


class AbsaPromotionGateTests(unittest.TestCase):
    def test_rejects_missing_or_non_comparable_evidence(self):
        baseline = evaluation_report()
        for invalid in (None, {}, {"test": {}}, baseline):
            with self.subTest(invalid=invalid):
                self.assertFalse(evaluate_promotion_gate(invalid, baseline)["passed"])

    def test_validates_values_and_compares_the_same_sets(self):
        baseline = evaluation_report()
        reg = {
            "n_regression": 12, "exact_match_rate": 0.5, "escalation_rate": 0.2,
            "sha256": "c" * 64, "method": "test",
        }
        for score, passed in ((0.745, True), (0.744, False), (float("nan"), False), (float("inf"), False)):
            with self.subTest(score=score):
                candidate = copy.deepcopy(baseline)
                candidate["test"]["film6_mean_polarity_macro_f1"] = score
                self.assertEqual(
                    evaluate_promotion_gate(baseline, candidate, prev_regression=reg, new_regression=reg)["passed"], passed
                )
        candidate = copy.deepcopy(baseline)
        candidate["evaluation"]["test_sha256"] = "d" * 64
        self.assertFalse(evaluate_promotion_gate(baseline, candidate, prev_regression=reg, new_regression=reg)["passed"])
