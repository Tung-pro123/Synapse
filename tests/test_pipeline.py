import io
import threading
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from services.streaming.data_io import load_messages, write_rows
from services.streaming.pipeline import (
    RateLimiter,
    RetryableError,
    http_handler,
    process_batch,
    process_message,
)
from services.streaming.store import ResultStore
from services.sync_and_eval.dataset import evaluate


class PipelineTests(unittest.TestCase):
    def test_csv_adapter_uses_only_explicit_context(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "input.csv"
            write_rows(path, [{"id": "001", "comment": "Giao thiếu hàng 😡", "hint": "order", "label": "x"}])
            messages = load_messages(path, ["message_id=id", "text=comment"], ["hint"], "test")
        self.assertEqual(messages[0]["message_id"], "001")
        self.assertEqual(messages[0]["conversation_id"], "001")
        self.assertEqual(messages[0]["text"], "Giao thiếu hàng 😡")
        self.assertEqual(messages[0]["metadata"], {"hint": "order"})

    def test_http_rate_limit_retries_and_routes_result(self):
        message = {"message_id": "1", "conversation_id": "group"}
        rate_limited = HTTPError("http://localhost/respond", 429, "Too Many Requests", {}, None)
        response = io.BytesIO(b'{"action":"escalate"}')
        retry_events = []
        with patch("urllib.request.urlopen", side_effect=[rate_limited, response]) as request:
            route, result = process_message(
                message, http_handler("http://localhost/respond", 1),
                RateLimiter(0), 1, 0, retry_events.append,
            )
        self.assertEqual(request.call_count, 2)
        self.assertEqual(route, "escalations")
        self.assertEqual(result["retry_count"], 1)
        self.assertEqual(retry_events[0]["attempt"], 1)

    def test_dlq_contains_input_after_retries_exhausted(self):
        def fail(message, attempt):
            raise RetryableError()

        message = {"message_id": "1", "conversation_id": "group"}
        retry_events = []
        route, result = process_message(message, fail, RateLimiter(0), 2, 0, retry_events.append)
        self.assertEqual(route, "dlq")
        self.assertEqual(result["input"], message)
        self.assertEqual(result["retry_count"], 2)
        self.assertEqual([event["attempt"] for event in retry_events], [1, 2])

    def test_batch_preserves_conversation_order_and_returns_input_order(self):
        first_two = threading.Barrier(2, timeout=5)
        messages = [
            {"message_id": "1", "conversation_id": "a"},
            {"message_id": "2", "conversation_id": "b"},
            {"message_id": "3", "conversation_id": "a"},
        ]
        finished = []

        def process(message):
            if message["message_id"] in ("1", "2"):
                first_two.wait()
            finished.append(message["message_id"])
            return "responses", message

        result = process_batch(messages, 2, process)
        self.assertLess(finished.index("1"), finished.index("3"))
        self.assertEqual([payload["message_id"] for _, payload in result], ["1", "2", "3"])

    def test_store_retains_first_write_across_reopen_and_isolates_runs(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "results.sqlite3"
            result = {"message_id": "1", "action": "reply"}
            replacement = {"message_id": "1", "action": "ignore"}
            with closing(ResultStore(path)) as store:
                store.save("first", "responses", result)
            with closing(ResultStore(path)) as store:
                self.assertEqual(store.save("first", "responses", replacement), ("responses", result))
                store.save("second", "responses", replacement)
                self.assertEqual(store.export("first", failures=False), [result])
                self.assertEqual(store.export("second", failures=False), [replacement])

    def test_missing_predictions_count_toward_label_accuracy(self):
        predictions = [{"message_id": "1", "action": "reply"}]
        labels = [{"id": "1", "route": "reply"}, {"id": "2", "route": "ignore"}]
        result = evaluate(predictions, labels, "id", "route")
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(result["missing"], 1)
