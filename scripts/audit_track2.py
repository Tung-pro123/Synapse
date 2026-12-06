"""Replay locally captured BTC events and flag results for review."""

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.ai_engine import LumaResponseEngine
from services.ai_engine.llm_client import RotatingLLMClient
from services.ai_engine.retriever import check_temporal_validity
from services.ai_engine.text_utils import mask_pii, parse_iso_datetime, strip_accents


def event_key(envelope):
    payload = envelope["payload"]
    return (envelope.get("run_id"), envelope.get("business_event_id")
            or payload.get("message_id") or envelope.get("event_id"))


def read_archives(paths):
    captured = 0
    events, stored = {}, {}
    for path in paths:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            has_results = db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_results'").fetchone()
            query = ("SELECT t.envelope, a.result_json, a.processed_at FROM track_events t "
                     "LEFT JOIN ai_results a ON a.event_row_id=t.id") if has_results else (
                         "SELECT envelope, NULL, NULL FROM track_events"
                     )
            for raw, raw_result, processed_at in db.execute(query):
                envelope = json.loads(raw)
                payload = envelope.get("payload")
                if not isinstance(payload, dict) or payload.get("pipeline_stage") != "ANALYZED_ONLY":
                    continue
                captured += 1
                key = event_key(envelope)
                existing = events.get(key)
                if existing is None or (envelope.get("sequence_number") or 0) < (existing.get("sequence_number") or 0):
                    events[key] = envelope
                if raw_result and (key not in stored or (processed_at or "") > stored[key][0]):
                    stored[key] = (processed_at or "", json.loads(raw_result))
    return captured, events, stored


def review(envelope, result, kb):
    payload = envelope["payload"]
    text = strip_accents(payload.get("content") or "")
    answer = strip_accents(result.get("reply_text") or "")
    action = result.get("recommended_action")
    context = result.get("trace", {}).get("resolved_context", {})
    as_of = parse_iso_datetime(context.get("as_of_time") or payload.get("created_at"))
    query_at = parse_iso_datetime(context.get("effective_query_time")) or as_of
    sources = result.get("rag_sources") or []
    flags = []
    if result.get("status") != "processed":
        flags.append("processing_error")
    if action == "auto_reply":
        if not sources or not answer:
            flags.append("reply_without_evidence")
        if not result.get("guardrail_passed"):
            flags.append("reply_failed_verifier")
        for source in sources:
            record = kb.get_record(source)
            if record is None or (as_of and not check_temporal_validity(record, query_at, as_of)[0]):
                flags.append("invalid_citation")
                break
    topic = payload.get("topic")
    if topic == "spoiler" and action == "auto_reply" and (
        "POL005" not in sources or not any(word in answer for word in ("tiet lo", "doan ket"))
    ):
        flags.append("spoiler_policy_tone")
    if any(phrase in text for phrase in ("phim dai bao lau", "phim dai bao nhieu", "phim bao nhieu phut")) and action == "auto_reply" and "phut" not in answer:
        flags.append("runtime_not_answered")
    if topic == "feedback" and payload.get("sentiment") == "positive" and "?" not in text and action == "auto_reply" and not any(
        word in answer for word in ("cam on", "rat vui", "that vui", "vui vi")
    ):
        flags.append("positive_feedback_tone")
    if topic in {"complaint", "content_request"} and action == "auto_reply":
        flags.append("delicate_request_auto_replied")
    if text.strip(" .?!") in {"vay con cai kia thi the nao a", "cai do thi sao nhi"} and action != "clarify" and not (
        payload.get("parent_message_id") or payload.get("conversation_history")
    ):
        flags.append("vague_without_referent")
    if "de dung qua" in text and "?" not in text and action == "auto_reply" and "cam on" not in answer:
        flags.append("praise_returned_instructions")
    return flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    captured, events, stored = read_archives(args.archives)
    if not events:
        parser.error("No ANALYZED_ONLY events found")
    engine = LumaResponseEngine(llm_client=RotatingLLMClient(provider="none", api_keys=[]))
    actions = Counter()
    flags, old_flags = Counter(), Counter()
    topics = defaultdict(Counter)
    changed = compared = 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(events.items(), key=lambda item: (
        item[1]["payload"].get("created_at") or item[1].get("event_time") or "",
        item[1].get("sequence_number") or 0,
    ))
    with args.output.open("w", encoding="utf-8") as target:
        for key, envelope in ordered:
            payload = envelope["payload"]
            try:
                result = engine.process_envelope(envelope)
            except Exception as error:
                result = {"status": "failed", "error_type": type(error).__name__}
            previous = stored.get(key, ("", {}))[1]
            current_flags = review(envelope, result, engine.kb)
            prior_flags = review(envelope, previous, engine.kb) if previous else []
            flags.update(current_flags)
            old_flags.update(prior_flags)
            action = result.get("recommended_action", "error")
            actions[action] += 1
            topics[payload.get("topic") or "unknown"][action] += 1
            if previous:
                compared += 1
                fields = ("recommended_action", "reply_text", "rag_sources")
                changed += any(previous.get(field) != result.get(field) for field in fields)
            target.write(json.dumps({
                "message_id": payload.get("message_id"), "event_id": envelope.get("event_id"),
                "topic": payload.get("topic"), "conversation_id": payload.get("conversation_id"),
                "question": mask_pii(payload.get("content") or ""),
                "old_answer": mask_pii(previous.get("reply_text") or ""),
                "old_action": previous.get("recommended_action"),
                "old_sources": previous.get("rag_sources") or [],
                "old_flags": prior_flags,
                "answer": mask_pii(result.get("reply_text") or ""), "action": action,
                "sources": result.get("rag_sources") or [], "flags": current_flags,
                "error_type": result.get("error_type"),
            }, ensure_ascii=False) + "\n")
    report = {
        "captured_rows": captured, "unique_business_events": len(events), "compared_to_stored": compared,
        "outputs_changed": changed, "actions": dict(actions), "flags": dict(flags), "stored_flags": dict(old_flags),
        "by_topic": {topic: dict(counts) for topic, counts in sorted(topics.items())},
    }
    args.output.with_suffix(".summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
