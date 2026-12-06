"""Unified LumaPlay AI Response Engine pipeline (Ingestion filter + Idempotency + M1..M4)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

from .context import ConversationMemory, ConversationTurn, resolve_context
from .embeddings import OllamaEmbeddingClient
from .generator import generate_draft
from .kb import KnowledgeBase
from .llm_client import RotatingLLMClient
from .retriever import retrieve
from .verifier import verify_response

ACTION_MAP = {
    "auto_reply": "reply",
    "clarify": "reply",
    "handoff": "escalate",
    "ignore": "ignore",
}
ENGINE_REVISION = "track2-film-feedback-v3"

CONTRACT_INTENT_MAP = {
    "schedule": "schedule_lookup",
    "pricing": "pricing_inquiry",
    "promo": "promo_inquiry",
    "technical_support": "technical_support",
    "film_info": "film_information",
    "film_runtime": "film_runtime",
    "spoiler": "spoiler",
    "qa": "qa_inquiry",
    "legal": "legal_escalation",
    "security": "security_escalation",
    "refund_complaint": "refund_review",
    "complaint": "complaint_review",
    "content_request": "content_request",
    "feedback_positive": "feedback_positive",
    "feedback_review": "feedback_review",
    "spoiler": "qa_inquiry",
    "off_topic": "off_topic",
    "spam": "spam",
    "film_trends": "film_trends",
    "film_feedback_stats": "film_feedback_stats",
    "ranking_views": "out_of_scope_inquiry",
    "ranking_ratings": "out_of_scope_inquiry",
    "general": "general_inquiry",
}


class LumaResponseEngine:
    """Orchestrates live WS KB ingestion, idempotency, M3, M1, M2, and M4 verification."""

    def __init__(
        self,
        kb: KnowledgeBase | None = None,
        llm_client: RotatingLLMClient | None = None,
        db_path: Path | str | None = None,
        embed_client: OllamaEmbeddingClient | None = None,
        trend_archive: Path | str | None = None,
        engagement_db: Path | str | None = None,
    ) -> None:
        self.kb = kb or KnowledgeBase.load_default()
        self.llm_client = llm_client or RotatingLLMClient()
        if embed_client is not None:
            self.embed_client = embed_client
        elif self.llm_client.provider == "none":
            self.embed_client = OllamaEmbeddingClient(enabled=False)
        else:
            self.embed_client = OllamaEmbeddingClient(enabled=True)
        self.db_path = Path(db_path) if db_path else None
        self.trend_archive = Path(trend_archive) if trend_archive else self.db_path
        self.engagement_db = Path(engagement_db) if engagement_db else None
        self.memory = ConversationMemory(db_path=self.db_path)
        self._lock = threading.RLock()
        self._idempotency_cache: dict[str, dict[str, Any]] = {}

        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
                db.execute("PRAGMA journal_mode = WAL")
                db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ai_idempotency (
                        business_key TEXT PRIMARY KEY,
                        result_json TEXT NOT NULL
                    )
                    """
                )

    def _get_cached(self, business_key: str | None) -> dict[str, Any] | None:
        if not business_key:
            return None
        with self._lock:
            if business_key in self._idempotency_cache:
                return dict(self._idempotency_cache[business_key])
            if self.db_path is not None:
                with closing(sqlite3.connect(self.db_path, timeout=5)) as db:
                    row = db.execute(
                        "SELECT result_json FROM ai_idempotency WHERE business_key = ?",
                        (business_key,),
                    ).fetchone()
                if row:
                    parsed = json.loads(row[0])
                    self._idempotency_cache[business_key] = parsed
                    return dict(parsed)
        return None

    def _save_cached(self, business_key: str | None, result: dict[str, Any]) -> None:
        if not business_key:
            return
        with self._lock:
            self._idempotency_cache[business_key] = dict(result)
            if self.db_path is not None:
                with closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
                    db.execute(
                        "INSERT OR IGNORE INTO ai_idempotency (business_key, result_json) VALUES (?, ?)",
                        (business_key, json.dumps(result, ensure_ascii=False)),
                    )

    def reset_session(self, reload_kb: bool = False) -> None:
        """Clear conversation memory and idempotency cache (optionally reload KB)."""
        with self._lock:
            self.memory.clear()
            self._idempotency_cache.clear()
            if self.db_path is not None:
                with closing(sqlite3.connect(self.db_path, timeout=5)) as db, db:
                    db.execute("DELETE FROM ai_idempotency")
            if reload_kb:
                self.kb = KnowledgeBase.load_default()

    def process_envelope(self, envelope_or_msg: dict[str, Any]) -> dict[str, Any]:
        """Process a raw WebSocket envelope or flat message dict through M1–M4."""
        started = time.perf_counter()

        # 1. Check if this WebSocket message delivers Knowledge Base data
        kb_ingested = self.kb.ingest_ws_envelope(envelope_or_msg)
        if kb_ingested is not None:
            return {
                **kb_ingested,
                "action": "ignore",
                "recommended_action": "ignore",
                "intent": "kb_ingestion",
                "sentiment": "unknown",
                "escalation_reason": None,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            }

        is_envelope = isinstance(envelope_or_msg.get("payload"), dict)
        payload = envelope_or_msg["payload"] if is_envelope else envelope_or_msg
        metadata = envelope_or_msg.get("metadata") if isinstance(envelope_or_msg.get("metadata"), dict) else {}
        if not metadata and isinstance(payload.get("metadata"), dict):
            metadata = payload["metadata"]

        # 2. Enforce Social_Events pipeline_stage == ANALYZED_ONLY when field is present
        stage = payload.get("pipeline_stage") or envelope_or_msg.get("pipeline_stage")
        if stage is not None and str(stage).strip().upper() != "ANALYZED_ONLY":
            return {
                "status": "ignored_stage",
                "pipeline_stage": stage,
                "action": "ignore",
                "recommended_action": "ignore",
                "intent": "ignored_stage",
                "sentiment": "unknown",
                "reply_text": "",
                "answer": "",
                "citations": [],
                "source_ids": [],
                "rag_sources": [],
                "confidence": 1.0,
                "guardrail_passed": True,
                "escalation_reason": None,
                "idempotent_hit": False,
                "latency_ms": round((time.perf_counter() - started) * 1000),
            }

        # 3. Idempotency key per docs/api-contract-track-2.md: (run_id, business_event_id or message_id)
        run_id = envelope_or_msg.get("run_id") or metadata.get("run_id")
        raw_business_key = (
            envelope_or_msg.get("business_event_id")
            or metadata.get("business_event_id")
            or payload.get("business_event_id")
            or payload.get("message_id")
            or envelope_or_msg.get("event_id")
            or metadata.get("event_id")
        )
        biz_part = str(raw_business_key).strip() if raw_business_key else None
        idempotency_key = json.dumps([ENGINE_REVISION, run_id, biz_part]) if biz_part else None
        cached = self._get_cached(idempotency_key)
        if cached is not None:
            cached["idempotent_hit"] = True
            return cached

        normalized_input = dict(envelope_or_msg)
        if not biz_part:
            generated_id = f"api_{uuid.uuid4().hex[:8]}"
            if is_envelope:
                normalized_input = {
                    **envelope_or_msg,
                    "payload": {**payload, "message_id": generated_id},
                }
            else:
                normalized_input = {**payload, "message_id": generated_id}

        # 4. Run M3 -> M1 -> M2 -> M4
        ctx = resolve_context(normalized_input, self.kb, self.memory, llm_client=self.llm_client)
        retrieval = retrieve(
            ctx, self.kb, embed_client=self.embed_client, trend_archive=self.trend_archive,
            engagement_db=self.engagement_db,
        )
        draft = generate_draft(
            ctx, retrieval, self.kb, llm_client=None if ctx.context_resolution == "llm" else self.llm_client,
        )
        verified = verify_response(draft, ctx, retrieval, self.kb)
        if verified.recommended_action == "clarify" and not verified.citations:
            if self.kb.get_record("POL010") is not None:
                verified = replace(verified, citations=["POL010"])

        # 5. Record turn for multi-turn follow-ups ("tập đó") unless ignored
        if verified.recommended_action != "ignore":
            self.memory.add_turn(
                ctx.conversation_id,
                ConversationTurn(
                    message_id=ctx.message_id,
                    content=ctx.raw_content,
                    event_time=ctx.as_of_time.isoformat(),
                    film_id=ctx.film_id,
                    film_title=ctx.film_title,
                    episode_number=ctx.episode_number,
                    intent=ctx.intent,
                    answer=verified.answer,
                    user_id=ctx.user_id,
                ),
            )

        latency_ms = round((time.perf_counter() - started) * 1000)
        synapse_action = ACTION_MAP.get(verified.recommended_action, "escalate")
        contract_intent = (
            "clarification"
            if verified.recommended_action == "clarify"
            else CONTRACT_INTENT_MAP.get(ctx.intent, "general_inquiry")
        )
        escalation_reason = (
            verified.escalation_reason or "escalated_by_policy"
            if synapse_action == "escalate"
            else None
        )

        result: dict[str, Any] = {
            "status": "processed",
            "engine_revision": ENGINE_REVISION,
            "run_id": run_id,
            "event_id": envelope_or_msg.get("event_id") or metadata.get("event_id"),
            "business_event_id": envelope_or_msg.get("business_event_id") or metadata.get("business_event_id"),
            "message_id": ctx.message_id,
            "conversation_id": ctx.conversation_id,
            "answer": verified.answer,
            "citations": verified.citations,
            "source_ids": verified.citations,
            "confidence": verified.confidence,
            "recommended_action": verified.recommended_action,
            "verification": verified.verification.to_dict(),
            # Synapse Track 2 API Contract fields (docs/api-contract-track-2.md Section 3)
            "action": synapse_action,
            "intent": contract_intent,
            "sentiment": ctx.sentiment,
            "reply_text": verified.answer,
            "rag_sources": verified.citations,
            "guardrail_passed": verified.verification.passed,
            "escalation_reason": escalation_reason,
            "idempotent_hit": False,
            "latency_ms": latency_ms,
            # X-Ray diagnostic trace for live judge demo
            "trace": {
                "generation_mode": draft.generation_mode,
                "resolved_context": ctx.to_dict(),
                "retrieval": retrieval.to_dict(),
            },
        }
        self._save_cached(idempotency_key, result)
        return result
