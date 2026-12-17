import unittest

from scripts.plan_irony_experiment import select_train


class IronyExperimentTests(unittest.TestCase):
    def test_keeps_reviewed_null_for_absa(self):
        row = dict(id="known-absa", family="f", split="train", reviewed=True,
                   label_origin="human_agreed", ironic=None)
        self.assertEqual(select_train([row], seed=1)[0]["sample_weight"], 1.0)

    def test_leakage_and_training_weight(self):
        row = dict(id="x", family="f", split="train", reviewed=False,
                   label_origin="synthetic_irony_v1", ironic=True)
        self.assertEqual(select_train([row], seed=1), [])
        self.assertEqual(select_train([row], seed=1, weak_weight=.25)[0]["sample_weight"], .25)
        for altered in (dict(row, split="test"), dict(row, reviewed=True, ironic=None)):
            with self.assertRaises(ValueError):
                select_train([altered], seed=1)
        with self.assertRaises(ValueError):
            select_train([row], seed=1, weak_weight=1)
