import unittest

from scripts.evaluate_demo_absa import score_predictions


class DemoAbsaEvaluationTests(unittest.TestCase):
    def test_correct_schedule_does_not_hide_missing_playback(self):
        case = {"id": "demo", "expected": {
            "intents": ["opinion", "schedule_question"],
            "labels": ["overall:positive", "playback:negative"],
        }}
        prediction = {"status": "labeled", "intents": ["opinion", "schedule_question"],
                      "opinions": [{"aspect": "overall", "sentiment": "positive"}],
                      "routing": "local_visobert", "latency_ms": 4}
        report = score_predictions([case], [prediction])
        self.assertEqual(report["exact_match_rate"], 0)
        self.assertEqual(report["by_label"]["intent:schedule_question"]["recall"], 1)
        self.assertEqual(report["playback_missed"], 1)
        self.assertEqual(report["false_film_praise"], 0)
