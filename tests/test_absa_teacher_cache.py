import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services.streaming.sentiment_router import (
    TeacherBudgetExhausted,
    collect_teacher_cache,
    normalize_teacher_prediction,
    plan_teacher_cache,
    should_route_to_teacher,
)


class AbsaTeacherCacheTests(unittest.TestCase):
    def test_content_context_model_and_prompt_are_part_of_cache_identity(self):
        row = {"id": "same", "text": "Great score", "parent_text": "A film"}
        with tempfile.TemporaryDirectory() as root:
            cache = Path(root) / "teacher.jsonl"
            with patch("services.streaming.sentiment_router.query_teacher_llm") as teacher:
                teacher.side_effect = lambda row, **kwargs: normalize_teacher_prediction(
                    row, {"status": "labeled", "intents": ["other"], "opinions": []}, model_name=kwargs["model"]
                )
                collect_teacher_cache([row], cache, provider="ollama", model="test")
                self.assertEqual(plan_teacher_cache([row], cache, provider="ollama", model="test")["cache_hits"], 1)
                collect_teacher_cache([dict(row, id="other")], cache, provider="ollama", model="test", max_calls=0)
                self.assertEqual(teacher.call_count, 1)
                changes = [
                    (dict(row, text="Different text"), "test"),
                    (dict(row, parent_text="A song"), "test"),
                    (row, "another-model"),
                ]
                for changed, model in changes:
                    self.assertEqual(plan_teacher_cache([changed], cache, provider="ollama", model=model)["cache_misses"], 1)
                with patch("services.streaming.sentiment_router.TEACHER_PROMPT", "New prompt"):
                    self.assertEqual(plan_teacher_cache([row], cache, provider="ollama", model="test")["cache_misses"], 1)

    def test_retry_and_next_row_share_budget(self):
        rows = [{"id": str(i), "text": f"Message {i}"} for i in range(2)]
        with tempfile.TemporaryDirectory() as root:
            cache = Path(root) / "teacher.jsonl"
            good = normalize_teacher_prediction(
                rows[0], {"status": "labeled", "intents": ["other"], "opinions": []}, model_name="test",
            )
            with (
                patch("services.streaming.sentiment_router.query_teacher_llm", side_effect=[{"error": "429"}, good]) as teacher,
                patch("services.streaming.sentiment_router.time.sleep"),
            ):
                with self.assertRaises(TeacherBudgetExhausted):
                    collect_teacher_cache(rows, cache, provider="ollama", model="test", max_calls=2)
                self.assertEqual(teacher.call_count, 2)
            self.assertEqual(plan_teacher_cache(rows, cache, provider="ollama", model="test")["cache_hits"], 1)

    def test_live_routing_boundaries(self):
        pred = {
            "min_film_aspect_confidence": 0.65, "uncertain": False,
            "aspects": {"playback": {"confidence": 0.54}}, "intent_probs": {"opinion": 0.78},
        }
        self.assertFalse(should_route_to_teacher(pred, mode="selective", threshold=0.65))
        self.assertTrue(should_route_to_teacher(pred, mode="extended", threshold=0.65))
        self.assertTrue(should_route_to_teacher(pred, mode="routellm", threshold=0.65, router_score=0.65))
        self.assertTrue(should_route_to_teacher(dict(pred, uncertain=True), mode="selective", threshold=0))
        self.assertFalse(should_route_to_teacher(pred, mode="extended", threshold=0.65, enabled=False))
