import unittest

from scripts.compare_irony import compare


class IronyGateTests(unittest.TestCase):
    def test_rejects_bad_comparisons(self):
        base = dict(input_sha256="same", source="independent_human_reviewed",
                    runtime=dict(coverage=.85, false_praise_rate=.2, negative_rows=100))
        opt = dict(base, runtime=dict(base["runtime"], false_praise_rate=.1))
        self.assertTrue(compare(base, opt, legacy_passed=True, operating_limits_passed=True)["eligible"])
        for candidate in (dict(opt, input_sha256="other"), dict(opt, runtime={"coverage": 0}), base):
            self.assertFalse(compare(base, candidate, legacy_passed=True, operating_limits_passed=True)["eligible"])
        self.assertFalse(compare(base, dict(opt, source="synthetic_unreviewed"),
                                 legacy_passed=True, operating_limits_passed=True)["eligible"])
