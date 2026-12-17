import unittest

from scripts.shadow_irony_router import shadow


class IronyShadowTests(unittest.TestCase):
    def test_disabled_cache_failure_and_budget(self):
        rows = [
            dict(id="a", status="labeled", confidence=.99, irony_probability=.98),
            dict(id="b", status="uncertain", confidence=.95),
            dict(id="c", status="labeled", confidence=.33),
            dict(id="d", status="labeled", confidence=.98),
        ]
        snapshots = {"a": {"status": "labeled", "cached": True}, "b": {"status": "error"}}
        result = shadow(rows, snapshots, mode="irony", budget=1)
        self.assertEqual(result["snapshot_calls"], 1)
        self.assertEqual(result["cached"], 1)
        self.assertEqual(result["outcomes"], {"a": "teacher", "b": "uncertain", "c": "uncertain", "d": "local"})
        self.assertEqual(shadow(rows, snapshots, mode="off", budget=1)["snapshot_calls"], 0)
        self.assertEqual(shadow(rows, {}, mode="irony", budget=1)["snapshot_calls"], 0)
        with self.assertRaises(ValueError):
            shadow(rows + rows[:1], snapshots, mode="irony", budget=1)
