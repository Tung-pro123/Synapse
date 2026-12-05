import unittest
from pathlib import Path
from unittest.mock import patch

from services.ai_engine.faq import respond
from services.sync_and_eval.submission import project


class PreparationTests(unittest.TestCase):
    def test_faq_replies_only_to_known_question(self):
        path = Path(__file__).resolve().parents[1] / "data/samples/demo-faq.jsonl"
        with patch.dict("os.environ", SYNAPSE_FAQ_FILE=str(path)):
            exact = respond({"text": "SHOP MỞ CỬA LÚC MẤY GIỜ?"})
            related = respond({"text": "Mình muốn đổi áo sai kích cỡ"})
            unknown = respond({"text": "Wifi?"})
        self.assertEqual(exact["rag_sources"], ["demo-hours"])
        self.assertEqual(related["action"], "escalate")
        self.assertEqual(related["candidate_sources"][0], "demo-return")
        self.assertEqual(unknown["candidate_sources"], [])

    def test_submission_order_and_coverage(self):
        inputs = [{"id": "002"}, {"id": "001"}]
        predictions = [{"key": "001", "action": "reply"}, {"key": "002", "action": "ignore"}]
        def export(rows):
            return project(inputs, rows, "id", "key", ["id=key", "label=action"])
        self.assertEqual(export(predictions), [{"id": "002", "label": "ignore"}, {"id": "001", "label": "reply"}])
        for invalid in (predictions[:1], predictions + predictions, predictions + [{"key": "003"}],
                        [predictions[0], {"key": "002"}]):
            with self.assertRaises(ValueError):
                export(invalid)
