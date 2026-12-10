"""Official BTC WebSocket ingestor with raw persistence, 2-tier idempotency, and backoff."""

import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, Awaitable, Callable

import httpx
import websockets

from services.sync_and_eval.db import get_db, init_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("synapse.wss_ingestor")

TRACK_ID = os.getenv("BTC_TRACK_ID", "abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe")
WSS_URL = os.getenv(
    "BTC_WSS_URL",
    f"wss://hackathon.devcare.io.vn/api/v1/ws/tracks/{TRACK_ID}",
)
FORWARD_URL = os.getenv("SYNAPSE_FORWARD_URL", "http://127.0.0.1:8000/mock/event")
MAX_BACKOFF_SECONDS = 30
WORKER_CONCURRENCY = 10


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


def extract_event_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize top-level BTC WSS event fields with safe fallbacks."""
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    nested_event = data.get("event") if isinstance(data.get("event"), dict) else {}

    event_id = data.get("event_id") or nested_event.get("id") or f"evt_{data.get('sequence_number', 'unknown')}"
    business_event_id = (
        data.get("business_event_id")
        or payload.get("business_event_id")
        or payload.get("message_id")
        or payload.get("id")
        or str(event_id)
    )
    pipeline_stage = (
        payload.get("pipeline_stage")
        or data.get("pipeline_stage")
        or ""
    )

    return {
        "event_id": str(event_id),
        "run_id": data.get("run_id"),
        "sequence_number": data.get("sequence_number"),
        "business_event_id": str(business_event_id),
        "event_time": data.get("event_time") or utc_now_iso(),
        "pipeline_stage": str(pipeline_stage),
        "payload": payload,
    }


def map_official_event_to_synapse(fields: dict[str, Any]) -> dict[str, Any]:
    """Map real BTC LumaPlay WSS payload into SynapseMessageContract format."""
    payload = fields["payload"]
    text = (
        payload.get("content")
        or payload.get("text")
        or payload.get("comment")
        or json.dumps(payload, ensure_ascii=False)
    )
    is_spam = bool(payload.get("spam", False))
    topic = str(payload.get("topic") or "general_inquiry")
    sentiment = str(payload.get("sentiment") or "neutral")
    priority = str(payload.get("priority") or "normal")
    film_id = payload.get("film_id")
    source_id = payload.get("source_id")
    created_at = str(payload.get("created_at") or fields["event_time"])

    if is_spam:
        action = "ignore"
        confidence = 0.99
        reason = None
    elif topic in ("refund", "complaint") or sentiment == "negative" or priority == "high":
        action = "escalate"
        confidence = float(payload.get("response_confidence") or 0.65)
        reason = f"Topic={topic}, Sentiment={sentiment}, Priority={priority}"
    else:
        action = "reply"
        confidence = float(payload.get("response_confidence") or 0.90)
        reason = None

    rag_sources: list[str] = []
    if source_id:
        rag_sources.append(str(source_id))
    elif film_id:
        rag_sources.append(str(film_id))

    return {
        "message_id": str(payload.get("message_id") or fields["business_event_id"]),
        "conversation_id": str(payload.get("conversation_id") or payload.get("post_id") or fields["business_event_id"]),
        "user_id": str(payload.get("social_user_id") or payload.get("user_id") or "viewer"),
        "channel": str(payload.get("platform") or payload.get("channel") or "lumaplay"),
        "text": str(text),
        "timestamp": created_at,
        "action": action,
        "intent": topic,
        "sentiment": sentiment,
        "confidence": confidence,
        "reply_text": str(payload.get("ai_response") or ""),
        "rag_sources": rag_sources,
        "guardrail_passed": not (action == "escalate" and topic == "refund"),
        "latency_ms": 120,
        "escalation_reason": reason,
        "metadata": {
            "film_id": film_id,
            "post_id": payload.get("post_id"),
            "parent_message_id": payload.get("parent_message_id"),
            "priority": priority,
            "spam": is_spam,
            "created_at": created_at,
            "conversation_history": payload.get("conversation_history"),
        },
    }


async def persist_and_deduplicate(fields: dict[str, Any]) -> bool:
    """Persist every raw delivery (including retries) and return True only for first-time business events."""
    now = utc_now_iso()
    payload_str = json.dumps(fields["payload"], ensure_ascii=False)

    async with get_db() as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO raw_wss_events (
                event_id, run_id, sequence_number, business_event_id,
                event_time, pipeline_stage, payload_json, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'RECEIVED', ?)
            """,
            (
                fields["event_id"],
                fields["run_id"],
                fields["sequence_number"],
                fields["business_event_id"],
                fields["event_time"],
                fields["pipeline_stage"],
                payload_str,
                now,
            ),
        )

        if fields["pipeline_stage"] != "ANALYZED_ONLY":
            await db.execute(
                "UPDATE raw_wss_events SET status = 'SKIPPED_STAGE' WHERE event_id = ?",
                (fields["event_id"],),
            )
            await db.commit()
            return False

        cursor = await db.execute(
            """
            INSERT OR IGNORE INTO processed_business_events (
                business_event_id, first_event_id, processed_at
            )
            VALUES (?, ?, ?)
            """,
            (fields["business_event_id"], fields["event_id"], now),
        )
        is_first_time = cursor.rowcount == 1
        new_status = "QUEUED" if is_first_time else "DUPLICATE_IGNORED"
        await db.execute(
            "UPDATE raw_wss_events SET status = ? WHERE event_id = ?",
            (new_status, fields["event_id"]),
        )
        await db.commit()
        return is_first_time


async def forward_worker(
    queue: asyncio.Queue[dict[str, Any]],
    semaphore: asyncio.Semaphore,
    client: httpx.AsyncClient,
) -> None:
    """Consume queued unique ANALYZED_ONLY events and forward without blocking WSS reader."""
    while True:
        fields = await queue.get()
        try:
            async with semaphore:
                mapped = map_official_event_to_synapse(fields)
                token = os.getenv("SYNAPSE_INGEST_TOKEN")
                headers = {"Authorization": f"Bearer {token}"} if token else None
                res = await client.post(FORWARD_URL, json=mapped, timeout=10.0, headers=headers)
                status = "FORWARDED" if res.status_code == 200 else f"FORWARD_ERR_{res.status_code}"
                async with get_db() as db:
                    await db.execute(
                        "UPDATE raw_wss_events SET status = ? WHERE event_id = ?",
                        (status, fields["event_id"]),
                    )
                    await db.commit()
                logger.info("Forwarded %s (%s) -> %s", fields["business_event_id"], fields["event_id"], status)
        except Exception as exc:
            logger.error("Forward error for %s: %s", fields["event_id"], exc)
        finally:
            queue.task_done()


async def run_ingestor(duration_seconds: int | None = None) -> None:
    """Connect to the official read-only WSS stream with exponential backoff reconnect."""
    await init_db()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    semaphore = asyncio.Semaphore(WORKER_CONCURRENCY)
    backoff = 1
    deadline = (asyncio.get_running_loop().time() + duration_seconds) if duration_seconds else None

    async with httpx.AsyncClient() as client:
        workers = [
            asyncio.create_task(forward_worker(queue, semaphore, client))
            for _ in range(WORKER_CONCURRENCY)
        ]
        try:
            while True:
                if deadline and asyncio.get_running_loop().time() >= deadline:
                    break
                try:
                    logger.info("Connecting to BTC WSS: %s", WSS_URL)
                    async with websockets.connect(WSS_URL, ping_interval=20, ping_timeout=20) as ws:
                        backoff = 1
                        while True:
                            timeout = max(0.5, deadline - asyncio.get_running_loop().time()) if deadline else None
                            if deadline and timeout <= 0:
                                break
                            try:
                                raw_msg = await asyncio.wait_for(ws.recv(), timeout=timeout)
                            except asyncio.TimeoutError:
                                break

                            data = json.loads(raw_msg)
                            msg_type = data.get("type")

                            if msg_type == "connection_established":
                                logger.info("CONNECTED: %s", json.dumps(data, ensure_ascii=False))
                            elif msg_type == "event":
                                fields = extract_event_fields(data)
                                logger.info(
                                    "RAW EVENT [%s | stage=%s | biz=%s]: %s",
                                    fields["event_id"],
                                    fields["pipeline_stage"],
                                    fields["business_event_id"],
                                    json.dumps(fields["payload"], ensure_ascii=False),
                                )
                                should_forward = await persist_and_deduplicate(fields)
                                if should_forward:
                                    await queue.put(fields)
                            elif msg_type == "error":
                                logger.error("BTC WSS ERROR: %s", json.dumps(data, ensure_ascii=False))
                            else:
                                logger.info("OTHER WSS MSG: %s", json.dumps(data, ensure_ascii=False))
                except websockets.exceptions.ConnectionClosed as exc:
                    logger.warning("WSS closed (%s). Reconnecting in %ss...", exc, backoff)
                except Exception as exc:
                    logger.error("WSS error (%s). Reconnecting in %ss...", exc, backoff)

                if deadline and asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
        finally:
            for worker in workers:
                worker.cancel()


class WssStreamManager:
    """Manage a dynamic, background production WebSocket ingestion task for the API."""

    def __init__(
        self,
        default_url: str = WSS_URL,
        on_event: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None,
        on_state_change: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.wss_url = default_url
        self.running = False
        self.connected = False
        self.last_error: str | None = None
        self.connected_at: str | None = None
        self.reconnect_attempts = 0
        self.events_received_session = 0
        self._task: asyncio.Task[None] | None = None
        self.on_event = on_event
        self.on_state_change = on_state_change
        self._pending: asyncio.Queue[str] = asyncio.Queue()

    def get_state(self) -> dict[str, Any]:
        """Return current WebSocket ingestor runtime state."""
        return {
            "running": self.running,
            "connected": self.connected,
            "wss_url": self.wss_url,
            "last_error": self.last_error,
            "connected_at": self.connected_at,
            "reconnect_attempts": self.reconnect_attempts,
            "events_received_session": self.events_received_session,
        }

    async def _notify_state(self) -> None:
        if self.on_state_change:
            try:
                await self.on_state_change(self.get_state())
            except Exception as exc:
                logger.warning("State change callback failed: %s", exc)

    async def start(self, wss_url: str | None = None) -> dict[str, Any]:
        """Start or restart the background WSS ingestor with a target URL."""
        await self.stop()
        if wss_url:
            self.wss_url = wss_url.strip()
        self.running = True
        self.connected = False
        self.last_error = None
        self.connected_at = None
        self.reconnect_attempts = 0
        self.events_received_session = 0
        self._task = asyncio.create_task(self._run_loop())
        await self._notify_state()
        return self.get_state()

    async def stop(self) -> dict[str, Any]:
        """Stop the background WSS ingestor cleanly."""
        self.running = False
        self.connected = False
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._notify_state()
        return self.get_state()

    async def _run_loop(self) -> None:
        """Read the track socket immediately and apply each frame on a side queue.

        Persisting and enriching a comment is slower than the live stream. Doing that
        work inside recv made this client fall behind Postman and miss frames when the
        sender dropped a slow consumer. The reader only enqueues; nothing is discarded.
        """
        worker = asyncio.create_task(self._drain_pending())
        backoff = 1
        try:
            while self.running:
                try:
                    logger.info("Connecting to production WSS: %s", self.wss_url)
                    async with websockets.connect(self.wss_url, ping_interval=20, ping_timeout=20) as ws:
                        self.connected = True
                        self.connected_at = utc_now_iso()
                        self.last_error = None
                        self.reconnect_attempts = 0
                        backoff = 1
                        await self._notify_state()

                        while self.running:
                            raw_msg = await ws.recv()
                            await self._pending.put(raw_msg)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.connected = False
                    self.last_error = str(exc)
                    self.reconnect_attempts += 1
                    logger.warning("WSS disconnected (%s). Reconnecting in %ss...", exc, backoff)
                    await self._notify_state()

                if not self.running:
                    break
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    async def _drain_pending(self) -> None:
        """Apply every queued frame in order. A duplicate id updates the same comment."""
        while True:
            raw_msg = await self._pending.get()
            try:
                await self._handle_raw_frame(raw_msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Failed to apply WSS frame: %s", exc)
            finally:
                self._pending.task_done()

    async def _handle_raw_frame(self, raw_msg: str) -> None:
        data = json.loads(raw_msg)
        msg_type = data.get("type")

        if msg_type == "connection_established":
            logger.info("CONNECTED: %s", json.dumps(data, ensure_ascii=False))
            return
        if msg_type == "error":
            err_msg = str(data.get("message") or data)
            self.last_error = err_msg
            logger.error("BTC WSS ERROR: %s", err_msg)
            await self._notify_state()
            return
        if msg_type != "event":
            return

        fields = extract_event_fields(data)
        should_forward = await persist_and_deduplicate(fields)
        self.events_received_session += 1
        if not should_forward:
            await self._notify_state()
            return

        mapped = map_official_event_to_synapse(fields)
        async with get_db() as db:
            await db.execute(
                "UPDATE raw_wss_events SET status = 'FORWARDED' WHERE event_id = ?",
                (fields["event_id"],),
            )
            await db.commit()
        if self.on_event:
            await self.on_event(mapped, fields)


if __name__ == "__main__":
    asyncio.run(run_ingestor())
