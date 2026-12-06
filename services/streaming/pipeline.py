import importlib
import json
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor


ACTIONS = ("reply", "ignore", "escalate")


class RetryableError(Exception):
    """A temporary AI failure. The pipeline can try the same message again."""


class RateLimiter:
    def __init__(self, requests_per_second):
        self.interval = 1 / requests_per_second if requests_per_second else 0
        self.next_start = 0
        self.lock = threading.Lock()

    def wait(self):
        if self.interval:
            with self.lock:
                now = time.monotonic()
                start = max(now, self.next_start)
                self.next_start = start + self.interval
            time.sleep(max(0, start - time.monotonic()))


def demo_handler(message, attempt):
    case = message["metadata"].get("demo_case")
    if case == "dead_letter" or (case == "retry" and attempt == 1):
        raise RetryableError("Simulated temporary failure")
    body = message["text"].casefold()
    if "quảng cáo" in body or "spam" in body:
        return {"action": "ignore"}
    if "giao thiếu" in body or "khiếu nại" in body:
        return {
            "action": "escalate",
            "reply_text": "Mình sẽ chuyển yêu cầu cho bộ phận hỗ trợ kiểm tra.",
        }
    return {"action": "reply", "reply_text": "Mình đã nhận được câu hỏi của bạn."}


def load_handler(reference):
    if reference is None:
        return demo_handler
    module, _, name = reference.partition(":")
    if not module or not name:
        raise ValueError("Use --handler module:function")
    handler = getattr(importlib.import_module(module), name)
    if not callable(handler):
        raise ValueError(f"{reference!r} is not callable")

    def call_handler(message, attempt):
        return handler(message)

    return call_handler


def http_handler(url, timeout):
    def call_handler(message, attempt):
        request = urllib.request.Request(
            url,
            data=json.dumps(message, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code in (408, 429) or 500 <= error.code < 600:
                raise RetryableError(f"HTTP {error.code}") from error
            raise
        except urllib.error.URLError as error:
            raise RetryableError("AI service unavailable") from error

    return call_handler


def validate_output(result):
    if not isinstance(result, dict) or result.get("action") not in ACTIONS:
        raise ValueError("The AI handler must return an object with a valid action")
    reply = result.get("reply_text")
    if reply is not None and not isinstance(reply, str):
        raise ValueError("reply_text must be a string or null")
    if result["action"] == "reply" and not (reply and reply.strip()):
        raise ValueError("The reply action requires non-empty reply_text")
    json.dumps(result, ensure_ascii=False, allow_nan=False)


def process_message(message, handler, limiter, max_retries, retry_delay, on_retry):
    started = time.perf_counter()
    identity = {
        "message_id": message["message_id"],
        "conversation_id": message["conversation_id"],
    }
    for retry_count in range(max_retries + 1):
        limiter.wait()
        try:
            result = handler(message, retry_count + 1)
            validate_output(result)
        except (RetryableError, TimeoutError, ConnectionError) as error:
            error_type = type(error).__name__
            if retry_count < max_retries:
                on_retry({**identity, "attempt": retry_count + 1, "error_type": error_type})
                time.sleep(retry_delay * 2 ** min(retry_count, 6))
                continue
        except Exception as error:
            error_type = type(error).__name__
        else:
            route = "escalations" if result["action"] == "escalate" else "responses"
            return route, {
                **result,
                **identity,
                "retry_count": retry_count,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            }
        return "dlq", {
            **identity,
            "status": "failed",
            "error_type": error_type,
            "retry_count": retry_count,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "input": message,
        }


def process_batch(messages, workers, process):
    conversations = defaultdict(list)
    for message in messages:
        conversations[message["conversation_id"]].append(message)

    def process_conversation(conversation):
        return [process(message) for message in conversation]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = {}
        for conversation_results in pool.map(process_conversation, conversations.values()):
            for route, payload in conversation_results:
                results[payload["message_id"]] = (route, payload)
    return [results[message["message_id"]] for message in messages]
