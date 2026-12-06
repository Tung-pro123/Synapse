"""Read results already persisted by the Track 2 Kafka consumer."""

import json
from pathlib import Path

from services.ai_engine.text_utils import parse_iso_datetime
from services.sync_and_eval.db import get_db


async def pending_results(source: Path):
    if not source.is_file():
        return []
    async with get_db() as db:
        await db.execute("ATTACH DATABASE ? AS collector", (str(source),))
        cursor = await db.execute("""
            SELECT a.event_row_id, t.envelope, a.processed_at, a.result_json
            FROM collector.ai_results a JOIN collector.track_events t ON t.id = a.event_row_id
            LEFT JOIN track_imports i ON i.source = ? AND i.event_row_id = a.event_row_id
            WHERE i.event_row_id IS NULL
            ORDER BY a.processed_at, a.event_row_id LIMIT 100
        """, (str(source),))
        return await cursor.fetchall()


def to_dashboard_result(row):
    envelope = json.loads(row["envelope"])
    result = json.loads(row["result_json"])
    payload = envelope.get("payload")
    if not isinstance(payload, dict) or result.get("status") not in {"processed", "failed"}:
        return None
    failure = result["status"] == "failed"
    message_id = payload.get("message_id") or result.get("message_id") or envelope.get("event_id")
    if not message_id:
        return None
    timestamp = parse_iso_datetime(payload.get("created_at") or envelope.get("event_time"))
    data = {
        "message_id": str(message_id),
        "conversation_id": str(payload.get("conversation_id") or message_id),
        "user_id": str(payload.get("social_user_id") or "unknown"),
        "channel": str(payload.get("platform") or "unknown"),
        "text": str(payload.get("content") or payload.get("text") or ""),
        "timestamp": timestamp.isoformat() if timestamp else row["processed_at"],
        "action": "escalate" if failure else result.get("action"),
        "intent": result.get("intent") or "unknown",
        "sentiment": result.get("sentiment") or "unknown",
        "confidence": result.get("confidence", 0),
        "reply_text": result.get("reply_text") or "",
        "rag_sources": result.get("rag_sources") or [],
        "guardrail_passed": bool(result.get("guardrail_passed", False)),
        "latency_ms": result.get("latency_ms", 0),
        "retry_count": result.get("retry_count", 0),
        "escalation_reason": result.get("escalation_reason") or ("AI xử lý thất bại" if failure else None),
        "delivery_status": "dlq" if failure else None,
        "last_error": result.get("error_type"),
    }
    reference = {
        "archive_row_id": row["event_row_id"],
        "event_id": envelope.get("event_id"),
        "film_id": payload.get("film_id"),
        "processed_at": row["processed_at"],
        "transport": result.get("transport"),
        "context_resolution": result.get("trace", {}).get("resolved_context", {}).get("context_resolution"),
    }
    return data, reference
