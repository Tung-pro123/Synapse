import unittest

from scripts.evaluate_irony import score


class IronyEvalTests(unittest.TestCase):
    def test_independent_manifest_requires_real_review_and_disjoint_history(self):
        from scripts.evaluate_irony import certify_cohort

        row = dict(id="r", text="A natural comment.", split="test", irony_source="real",
                   reviewed=True, label_origin="human_agreed",
                   review_votes={"a": {"ironic": False}, "b": {"ironic": False}}, ironic=False)
        manifest = dict(input_sha256="sha", test_ids=["r"], history_sha256="prior")
        self.assertEqual(certify_cohort([row], manifest, "sha", [], "prior"),
                         "independent_human_reviewed")
        for altered, history in ((dict(row, irony_source="synthetic"), []), (row, [dict(row, id="old")])):
            with self.assertRaises(ValueError):
                certify_cohort([altered], manifest, "sha", history, "prior")

    def test_materializer_removes_other_when_it_adds_opinion(self):
        from services.streaming.sentiment_runtime import _materialize_local_output
        from services.streaming.sentiment_pilot import ASPECTS

        pred = dict(intents=["other"], aspects={
            name: dict(label="positive" if name == "overall" else "none", confidence=.9, probs={})
            for name in ASPECTS
        })
        result = _materialize_local_output("Phim hay", pred, {"model_version": "fixture"})
        self.assertEqual(result["intents"], ["opinion"])

    def test_praise_error_and_abstention(self):
        rows = [
            dict(id="a", pair_id="p", theme="watch", target_aspect="overall", target_sentiment="negative"),
            dict(id="b", pair_id="p", theme="watch", target_aspect="overall", target_sentiment="positive"),
        ]
        predictions = [
            dict(id="a", status="labeled", opinions=[dict(aspect="overall", sentiment="positive", confidence=.96)]),
            dict(id="b", status="uncertain", opinions=[]),
        ]
        result = score(rows, predictions)
        self.assertEqual(result["false_praise"], 1)
        self.assertEqual(result["high_confidence_false_praise"], 1)
        self.assertEqual(result["coverage"], 0.5)
        self.assertEqual(result["pairs_correct"], 0)
        with self.assertRaises(ValueError):
            score(rows, predictions[:1])
        with self.assertRaises(ValueError):
            score(rows, predictions + predictions[:1])
