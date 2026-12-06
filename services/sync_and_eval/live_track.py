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
    trace = result.get("trace") or {}
    gen_mode = trace.get("generation_mode")
    ctx_res = (trace.get("resolved_context") or {}).get("context_resolution") or "rule"
    sources = result.get("rag_sources") or []
    act = str(result.get("action") or "escalate")
    conf_pct = int((result.get("confidence", 0) or 0) * 100)
    raw_content = str(payload.get("content") or payload.get("text") or "")
    data = {
        "message_id": str(message_id),
        "conversation_id": str(payload.get("conversation_id") or message_id),
        "user_id": str(payload.get("social_user_id") or "unknown"),
        "channel": str(payload.get("platform") or "unknown"),
        "text": raw_content,
        "timestamp": timestamp.isoformat() if timestamp else row["processed_at"],
        "action": "escalate" if failure else act,
        "intent": result.get("intent") or "unknown",
        "sentiment": result.get("sentiment") or "unknown",
        "confidence": result.get("confidence", 0),
        "reply_text": result.get("reply_text") or "",
        "rag_sources": sources,
        "guardrail_passed": bool(result.get("guardrail_passed", False)),
        "latency_ms": result.get("latency_ms", 0),
        "retry_count": result.get("retry_count", 0),
        "escalation_reason": result.get("escalation_reason") or ("AI xử lý thất bại" if failure else None),
        "delivery_status": "dlq" if failure else None,
        "last_error": result.get("error_type"),
        "metadata": {
            "event_id": envelope.get("event_id"), "film_id": payload.get("film_id"),
            "created_at": payload.get("created_at"), "parent_message_id": payload.get("parent_message_id"),
            "generation_mode": gen_mode,
            "trace_steps": [
                f"Đầu vào WS/Kafka: \"{raw_content[:80]}\" (phim={payload.get('film_id') or 'Chung'})",
                f"Ngữ cảnh M3: {ctx_res}",
                f"Truy xuất RAG: {len(sources)} nguồn trích dẫn",
                f"Guardrails & Sinh câu trả lời ({gen_mode or 'RAG'}): {act.upper()} ({conf_pct}%)",
            ],
        },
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


async def archive_logs(source: Path, limit: int, offset: int = 0, bounded: bool = False):
    """Read collector events.

    ``bounded=True`` returns one page (``LIMIT/OFFSET`` on the primary key) and does not
    walk the rest of ``track_events``. Status totals still use the unbounded scan.
    """
    empty_stats = dict(
        total_raw_events=0,
        analyzed_only_count=0,
        duplicate_ignored=0,
        unique_processed=0,
        latest_sequence_number=0,
        last_event_time=None,
    )
    empty_logs = {
        "raw_events": [],
        "processed_events": [],
        "duplicates_blocked": [],
        "limit": limit,
        "offset": offset if bounded else 0,
        "has_more": False,
    }
    if not source.is_file():
        return empty_stats, empty_logs
    async with get_db() as db:
        await db.execute("ATTACH DATABASE ? AS collector", (str(source),))
        sql = """
            SELECT t.id AS archive_row_id, t.envelope, t.received_at, a.result_json, a.processed_at
            FROM collector.track_events t LEFT JOIN collector.ai_results a ON a.event_row_id = t.id
            ORDER BY t.id DESC
        """
        params: tuple = ()
        if bounded:
            sql += " LIMIT ? OFFSET ?"
            params = (limit + 1, max(offset, 0))
        cursor = await db.execute(sql, params)
        fetched = await cursor.fetchall()
        has_more = bool(bounded and len(fetched) > limit)
        if has_more:
            fetched = fetched[:limit]
        raw, processed, duplicates = [], [], []
        unique = set()
        stats = dict(empty_stats)
        for row in fetched:
            envelope = json.loads(row["envelope"])
            payload = envelope.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            result = json.loads(row["result_json"]) if row["result_json"] else {}
            business_id = envelope.get("business_event_id") or payload.get("message_id") or envelope.get("event_id")
            stage = payload.get("pipeline_stage") or envelope.get("pipeline_stage")
            sequence = envelope.get("sequence_number")
            stats["total_raw_events"] += 1
            stats["analyzed_only_count"] += stage == "ANALYZED_ONLY"
            if isinstance(sequence, int):
                stats["latest_sequence_number"] = max(stats["latest_sequence_number"], sequence)
            if stats["last_event_time"] is None:
                stats["last_event_time"] = row["received_at"]
            status = "RECEIVED"
            if result.get("idempotent_hit"):
                status = "DUPLICATE_IGNORED"
                stats["duplicate_ignored"] += 1
            elif result.get("status") == "ignored_stage":
                status = "SKIPPED_STAGE"
            elif result.get("status") == "processed":
                status = "PROCESSED"
                key = (envelope.get("run_id"), business_id)
                if key not in unique:
                    unique.add(key)
                    if len(processed) < limit:
                        processed.append({"business_event_id": business_id, "first_event_id": envelope.get("event_id"),
                                          "processed_at": row["processed_at"]})
            elif result.get("status") == "failed":
                status = "FAILED"
            entry = {
                "archive_row_id": row["archive_row_id"], "event_id": envelope.get("event_id"),
                "business_event_id": business_id, "run_id": envelope.get("run_id"),
                "sequence_number": sequence, "event_time": envelope.get("event_time"),
                "pipeline_stage": stage, "created_at": row["received_at"], "status": status,
            }
            if len(raw) < limit:
                raw.append(entry)
            if status == "DUPLICATE_IGNORED" and len(duplicates) < limit:
                duplicates.append(entry)
        if bounded:
            processed = []
            duplicates = []
            proc_rows = await (
                await db.execute(
                    """
                    SELECT t.envelope, a.processed_at
                    FROM collector.track_events t
                    JOIN collector.ai_results a ON a.event_row_id = t.id
                    WHERE json_extract(a.result_json, '$.status') = 'processed'
                    ORDER BY t.id DESC
                    LIMIT ? OFFSET ?
                    """,
                    (limit, max(offset, 0)),
                )
            ).fetchall()
            seen_business = set()
            for row in proc_rows:
                envelope = json.loads(row["envelope"])
                payload = envelope.get("payload")
                payload = payload if isinstance(payload, dict) else {}
                business_id = envelope.get("business_event_id") or payload.get("message_id") or envelope.get("event_id")
                key = (envelope.get("run_id"), business_id)
                if key in seen_business:
                    continue
                seen_business.add(key)
                processed.append({
                    "business_event_id": business_id,
                    "first_event_id": envelope.get("event_id"),
                    "processed_at": row["processed_at"],
                })
            dup_rows = await (
                await db.execute(
                    """
                    SELECT t.id AS archive_row_id, t.envelope, t.received_at
                    FROM collector.track_events t
                    JOIN collector.ai_results a ON a.event_row_id = t.id
                    WHERE json_extract(a.result_json, '$.idempotent_hit') = 1
                    ORDER BY t.id DESC
                    LIMIT ? OFFSET ?
                    """,
                    (limit, max(offset, 0)),
                )
            ).fetchall()
            for row in dup_rows:
                envelope = json.loads(row["envelope"])
                payload = envelope.get("payload")
                payload = payload if isinstance(payload, dict) else {}
                duplicates.append({
                    "archive_row_id": row["archive_row_id"],
                    "event_id": envelope.get("event_id"),
                    "business_event_id": envelope.get("business_event_id") or payload.get("message_id") or envelope.get("event_id"),
                    "run_id": envelope.get("run_id"),
                    "sequence_number": envelope.get("sequence_number"),
                    "event_time": envelope.get("event_time"),
                    "pipeline_stage": payload.get("pipeline_stage") or envelope.get("pipeline_stage"),
                    "created_at": row["received_at"],
                    "status": "DUPLICATE_IGNORED",
                })
        stats["unique_processed"] = len(unique)
    return stats, {
        "raw_events": raw,
        "processed_events": processed,
        "duplicates_blocked": duplicates,
        "limit": limit,
        "offset": offset if bounded else 0,
        "has_more": has_more,
    }
