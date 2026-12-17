"""FastAPI backend for the Synapse Command Center Dashboard."""

import asyncio
from contextlib import asynccontextmanager, suppress
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time
import unicodedata
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
import httpx
import openpyxl
from openpyxl.styles import Font
from pydantic import BaseModel, Field

from services.ai_engine import LumaResponseEngine
from services.ai_engine.llm_client import RotatingLLMClient, load_local_env
from services.ai_engine.text_utils import VN_TZ, mask_pii, parse_iso_datetime, strip_accents
from services.ai_engine.feedback import film_feedback_question, film_review_sentiment
from services.ai_engine.community_policy import community_response_route
from services.ai_engine.trends import (
    DASHBOARD_COMMENT_SQL, PUBLIC_ABSA_FROM, PUBLIC_ABSA_SELECT, PUBLIC_ABSA_WHERE,
    dashboard_comment_sentiment, ranking_intent, read_track_comments, resolve_trend_source,
)
from services.streaming.real_comments import export_active_learning_from_db
from services.streaming.irony_policy import sampled as sample_absa_audit
from services.streaming.sentiment_pilot import canonical as canonical_absa
from services.streaming.sentiment_runtime import (
    aggregate_absa_rows,
    analyze_comment_absa,
    activate_prepared_candidate,
    reload_runtime_bundle,
    summarize_absa_metrics,
)
from services.sync_and_eval.db import DB_PATH, get_db, init_db
from services.sync_and_eval.playback_alerts import playback_alert_settings, refresh_playback_alert
from services.sync_and_eval.evaluation import (
    list_testsets as eval_list_testsets,
    load_testset as eval_load_testset,
    run_evaluation as eval_run_suite,
)
from services.sync_and_eval.live_track import archive_logs, pending_results, to_dashboard_result
from services.sync_and_eval.load_official_data import OFFICIAL_DIR, load_all as load_official_kb, sync_if_excel_changed
from services.sync_and_eval.wss_ingestor import WssStreamManager

LOG = logging.getLogger(__name__)
_fallback_engine: LumaResponseEngine | None = None
_ABSA_WAKE_EVENTS: dict[int, asyncio.Event] = {}


def _get_absa_wake_event() -> asyncio.Event:
    loop = asyncio.get_running_loop()
    key = id(loop)
    ev = _ABSA_WAKE_EVENTS.get(key)
    if ev is None:
        ev = asyncio.Event()
        _ABSA_WAKE_EVENTS[key] = ev
    return ev


def _wake_absa_worker() -> None:
    try:
        _get_absa_wake_event().set()
    except RuntimeError:
        pass


def _absa_shadow_allows(film_id: str | None) -> bool:
    """Restrict live ABSA background analysis to configured shadow films when env var is set."""
    raw = os.getenv("SYNAPSE_ABSA_SHADOW_FILMS", "").strip()
    if not raw:
        return True
    allowed = {tok.strip().upper() for tok in raw.split(",") if tok.strip()}
    return bool(film_id and film_id.strip().upper() in allowed)


def _community_worker_replies(film_id: str) -> bool:
    return os.getenv("SYNAPSE_COMMUNITY_ABSA_REPLY", "1") == "1" and _absa_shadow_allows(film_id)


async def upsert_comment_sentiment_analysis(
    db,
    *,
    message_id: str,
    source: str,
    film_id: str | None,
    content_version: int,
    analysis_version: str,
    parent_id: str | None,
    parent_text: str,
    status: str,
    routing: str,
    intents: list[str],
    opinions: list[dict[str, Any]],
    has_film_praise: bool,
    has_overall_praise: bool,
    has_playback_issue: bool,
    confidence: float,
    latency_ms: int,
    created_at: str,
    updated_at: str,
    human_verified: bool = False,
    reviewed_by: str | None = None,
    reviewed_at: str | None = None,
    initial_routing: str | None = None,
    router_score: float | None = None,
    local_pred: dict[str, Any] | None = None,
    teacher_pred: dict[str, Any] | None = None,
    disagreement: bool = False,
) -> bool:
    """Monotonically upsert ABSA row; preserves immutable local/teacher snapshots across human edits."""
    if source in {"film_support", "human_support_reply"}:
        return False
    eff_initial_routing = (
        initial_routing
        if initial_routing is not None
        else ("" if routing in {"queued", "pending", "human_corrected"} else routing)
    )
    local_json = json.dumps(local_pred, ensure_ascii=False) if local_pred is not None else None
    teacher_json = json.dumps(teacher_pred, ensure_ascii=False) if teacher_pred is not None else None
    cur = await db.execute(
        """
        INSERT INTO comment_sentiment_analyses (
            message_id, source, film_id, content_version, analysis_version,
            parent_id, parent_text, status, routing, intents_json, opinions_json,
            has_film_praise, has_overall_praise, has_playback_issue,
            confidence, latency_ms, human_verified, reviewed_by, reviewed_at,
            initial_routing, router_score, local_pred_json, teacher_pred_json,
            disagreement, consumed_by_run_id, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
        ON CONFLICT(message_id) DO UPDATE SET
            source = excluded.source,
            film_id = excluded.film_id,
            content_version = excluded.content_version,
            analysis_version = excluded.analysis_version,
            parent_id = excluded.parent_id,
            parent_text = excluded.parent_text,
            status = excluded.status,
            routing = excluded.routing,
            intents_json = excluded.intents_json,
            opinions_json = excluded.opinions_json,
            has_film_praise = excluded.has_film_praise,
            has_overall_praise = excluded.has_overall_praise,
            has_playback_issue = excluded.has_playback_issue,
            confidence = excluded.confidence,
            latency_ms = excluded.latency_ms,
            human_verified = CASE
                WHEN excluded.human_verified = 1 THEN 1
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN 0
                ELSE comment_sentiment_analyses.human_verified
            END,
            reviewed_by = CASE
                WHEN excluded.human_verified = 1 THEN excluded.reviewed_by
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN NULL
                ELSE comment_sentiment_analyses.reviewed_by
            END,
            reviewed_at = CASE
                WHEN excluded.human_verified = 1 THEN excluded.reviewed_at
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN NULL
                ELSE comment_sentiment_analyses.reviewed_at
            END,
            initial_routing = CASE
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN excluded.initial_routing
                WHEN comment_sentiment_analyses.initial_routing IN ('', 'queued', 'pending')
                     AND excluded.initial_routing NOT IN ('', 'queued', 'pending', 'human_corrected')
                THEN excluded.initial_routing
                ELSE comment_sentiment_analyses.initial_routing
            END,
            router_score = CASE
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN excluded.router_score
                WHEN excluded.human_verified = 1 THEN COALESCE(comment_sentiment_analyses.router_score, excluded.router_score)
                ELSE COALESCE(excluded.router_score, comment_sentiment_analyses.router_score)
            END,
            local_pred_json = CASE
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN excluded.local_pred_json
                WHEN excluded.human_verified = 1 THEN COALESCE(comment_sentiment_analyses.local_pred_json, excluded.local_pred_json)
                ELSE COALESCE(excluded.local_pred_json, comment_sentiment_analyses.local_pred_json)
            END,
            teacher_pred_json = CASE
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN excluded.teacher_pred_json
                WHEN excluded.human_verified = 1 THEN COALESCE(comment_sentiment_analyses.teacher_pred_json, excluded.teacher_pred_json)
                ELSE COALESCE(excluded.teacher_pred_json, comment_sentiment_analyses.teacher_pred_json)
            END,
            disagreement = CASE
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN excluded.disagreement
                WHEN excluded.human_verified = 1 THEN comment_sentiment_analyses.disagreement
                ELSE excluded.disagreement
            END,
            consumed_by_run_id = CASE
                WHEN excluded.content_version > comment_sentiment_analyses.content_version THEN NULL
                WHEN excluded.human_verified = 1 AND (
                    comment_sentiment_analyses.human_verified = 0
                    OR excluded.status != comment_sentiment_analyses.status
                    OR excluded.intents_json != comment_sentiment_analyses.intents_json
                    OR excluded.opinions_json != comment_sentiment_analyses.opinions_json
                ) THEN NULL
                ELSE comment_sentiment_analyses.consumed_by_run_id
            END,
            updated_at = excluded.updated_at
        WHERE (excluded.human_verified = 1 AND excluded.content_version >= comment_sentiment_analyses.content_version)
           OR (excluded.human_verified = 0 AND excluded.content_version > comment_sentiment_analyses.content_version)
           OR (
               excluded.human_verified = 0
               AND excluded.content_version = comment_sentiment_analyses.content_version
               AND comment_sentiment_analyses.human_verified = 0
               AND (
                   comment_sentiment_analyses.status = 'pending'
                   OR julianday(excluded.updated_at) >= julianday(comment_sentiment_analyses.updated_at)
               )
           )
        """,
        (
            message_id,
            source,
            film_id,
            int(content_version),
            analysis_version,
            parent_id,
            parent_text,
            status,
            routing,
            json.dumps(intents, ensure_ascii=False),
            json.dumps(opinions, ensure_ascii=False),
            int(bool(has_film_praise)),
            int(bool(has_overall_praise)),
            int(bool(has_playback_issue)),
            float(confidence),
            int(latency_ms),
            int(bool(human_verified)),
            reviewed_by,
            reviewed_at,
            eff_initial_routing,
            router_score,
            local_json,
            teacher_json,
            int(bool(disagreement)),
            created_at,
            updated_at,
        ),
    )
    if cur.rowcount > 0 and film_id and source == "film_community":
        await update_playback_alert(db, film_id, updated_at)
    return cur.rowcount > 0


async def update_playback_alert(db, film_id: str, now: str) -> None:
    settings = playback_alert_settings()
    if settings is not None:
        await refresh_playback_alert(db, film_id, now, *settings)


async def enqueue_absa_job(
    db,
    *,
    message_id: str,
    source: str,
    film_id: str | None,
    text: str,
    parent_id: str | None,
    parent_text: str,
    content_version: int,
    created_at: str,
    allow_llm: bool | None = None,
) -> None:
    """Persist an ABSA job in SQLite absa_jobs atomically with the caller transaction."""
    if source in {"film_support", "human_support_reply"}:
        return
    now_iso = utc_now_iso()
    allow_flag = None if allow_llm is None else int(bool(allow_llm))
    await db.execute(
        """
        INSERT INTO absa_jobs (
            message_id, source, film_id, text, parent_id, parent_text,
            content_version, created_at, allow_llm, status, attempts,
            max_attempts, available_at, last_error, created_job_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, 3, ?, NULL, ?, ?)
        ON CONFLICT(message_id, content_version) DO UPDATE SET
            source = excluded.source,
            film_id = excluded.film_id,
            text = excluded.text,
            parent_id = excluded.parent_id,
            parent_text = excluded.parent_text,
            allow_llm = excluded.allow_llm,
            status = 'queued',
            attempts = 0,
            available_at = excluded.available_at,
            last_error = NULL,
            updated_at = excluded.updated_at
        """,
        (
            message_id,
            source,
            film_id,
            text,
            parent_id,
            parent_text,
            int(content_version),
            created_at,
            allow_flag,
            now_iso,
            now_iso,
            now_iso,
        ),
    )


async def recover_absa_jobs(db_path: Path | None = None) -> int:
    """Reset interrupted 'processing' jobs and re-queue orphaned pending comments after restart."""
    target = db_path or DB_PATH
    now_iso = utc_now_iso()
    async with get_db(target) as db:
        cur = await db.execute(
            "UPDATE absa_jobs SET status = 'queued', available_at = ?, updated_at = ? WHERE status = 'processing'",
            (now_iso, now_iso),
        )
        recovered = cur.rowcount or 0
        orphans = await (
            await db.execute(
                """
                SELECT s.message_id, s.source, s.film_id, m.raw_text, s.parent_id, s.parent_text,
                       m.content_version, m.created_at
                FROM comment_sentiment_analyses s
                JOIN messages m ON m.message_id = s.message_id
                WHERE s.status = 'pending'
                  AND m.raw_text != ''
                  AND NOT EXISTS (
                      SELECT 1 FROM absa_jobs j
                      WHERE j.message_id = s.message_id
                        AND j.content_version = m.content_version
                        AND j.status IN ('queued', 'processing')
                  )
                """
            )
        ).fetchall()
        for row in orphans:
            await enqueue_absa_job(
                db,
                message_id=str(row["message_id"]),
                source=str(row["source"]),
                film_id=row["film_id"],
                text=str(row["raw_text"]),
                parent_id=row["parent_id"],
                parent_text=str(row["parent_text"] or ""),
                content_version=int(row["content_version"] or 1),
                created_at=str(row["created_at"] or now_iso),
            )
            recovered += 1
        await db.commit()
    if recovered:
        _wake_absa_worker()
    return recovered


async def process_next_absa_job(db_path: Path | None = None, *, ignore_available_at: bool = False) -> bool:
    """Atomically claim and execute one queued ABSA job from SQLite absa_jobs."""
    target = db_path or DB_PATH
    now_iso = utc_now_iso()
    job_row = None
    async with get_db(target) as db:
        cand = await (
            await db.execute(
                """
                SELECT * FROM absa_jobs
                WHERE status = 'queued'
                  AND (? = 1 OR julianday(available_at) <= julianday(?))
                ORDER BY job_id ASC
                LIMIT 1
                """,
                (int(ignore_available_at), now_iso),
            )
        ).fetchone()
        if cand is None:
            return False
        cur = await db.execute(
            """
            UPDATE absa_jobs
            SET status = 'processing', attempts = attempts + 1, updated_at = ?
            WHERE job_id = ? AND status = 'queued'
            """,
            (now_iso, cand["job_id"]),
        )
        await db.commit()
        if (cur.rowcount or 0) == 0:
            return False
        job_row = dict(cand)
        job_row["attempts"] = int(job_row.get("attempts") or 0) + 1

    try:
        allow_llm_arg = None if job_row["allow_llm"] is None else bool(job_row["allow_llm"])
        res = await asyncio.to_thread(
            analyze_comment_absa,
            str(job_row["text"]),
            parent_text=str(job_row.get("parent_text") or ""),
            comment_id=str(job_row["message_id"]),
            source=str(job_row["source"]),
            allow_llm=allow_llm_arg,
        )
        public_result = await analyze_queued_public_reply(target, job_row, res)
        done_iso = utc_now_iso()
        local_snapshot = res.get("local_prediction")
        try:
            audit_rate = float(os.getenv("SYNAPSE_ABSA_AUDIT_RATE", "0"))
            audit_selected = sample_absa_audit(job_row["source"], job_row["message_id"],
                                               int(job_row["content_version"]), rate=audit_rate)
        except ValueError:
            audit_selected = False
        if audit_selected:
            local_snapshot = dict(local_snapshot or {}, random_audit=True, audit_probability=audit_rate,
                                  audit_revision=int(job_row["content_version"]))
        async with get_db(target) as db:
            await upsert_comment_sentiment_analysis(
                db,
                message_id=str(job_row["message_id"]),
                source=str(job_row["source"]),
                film_id=job_row.get("film_id"),
                content_version=int(job_row["content_version"]),
                analysis_version=str(res["model_version"]),
                parent_id=job_row.get("parent_id"),
                parent_text=str(job_row.get("parent_text") or ""),
                status=str(res["status"]),
                routing=str(res["routing"]),
                intents=list(res["intents"]),
                opinions=list(res["opinions"]),
                has_film_praise=bool(res["has_film_praise"]),
                has_overall_praise=bool(res["has_overall_praise"]),
                has_playback_issue=bool(res["has_playback_issue"]),
                confidence=float(res["confidence"]),
                latency_ms=int(round(float(res["latency_ms"]))),
                created_at=str(job_row["created_at"]),
                updated_at=done_iso,
                initial_routing=str(res["routing"]),
                router_score=res.get("router_score"),
                local_pred=local_snapshot,
                teacher_pred=res.get("teacher_prediction"),
                disagreement=bool(res.get("disagreement")),
            )
            if public_result is not None:
                await save_queued_public_reply(db, job_row, res, public_result, done_iso)
            await db.execute(
                "UPDATE absa_jobs SET status = 'done', last_error = NULL, updated_at = ? WHERE job_id = ?",
                (done_iso, job_row["job_id"]),
            )
            await db.commit()
    except asyncio.CancelledError:
        # Cleanly release claimed job so startup recovery or shutdown flush never stalls
        cancel_iso = utc_now_iso()
        async with get_db(target) as db:
            await db.execute(
                "UPDATE absa_jobs SET status = 'queued', attempts = MAX(0, attempts - 1), available_at = ?, updated_at = ? "
                "WHERE job_id = ? AND status = 'processing'",
                (cancel_iso, cancel_iso, job_row["job_id"]),
            )
            await db.commit()
        raise
    except Exception as exc:
        LOG.exception("Durable ABSA job failed for %s (v%s)", job_row["message_id"], job_row["content_version"])
        err_iso = utc_now_iso()
        attempts = int(job_row["attempts"])
        max_attempts = int(job_row.get("max_attempts") or 3)
        next_status = "queued" if attempts < max_attempts else "failed"
        next_avail = (datetime.now(timezone.utc) + timedelta(seconds=2**attempts)).isoformat()
        async with get_db(target) as db:
            await db.execute(
                "UPDATE absa_jobs SET status = ?, available_at = ?, last_error = ?, updated_at = ? WHERE job_id = ?",
                (next_status, next_avail, f"{type(exc).__name__}: {exc}"[:240], err_iso, job_row["job_id"]),
            )
            if next_status == "failed":
                await db.execute(
                    "UPDATE comment_public_replies SET status='skipped', updated_at=? "
                    "WHERE message_id=? AND content_version=? AND status='pending'",
                    (err_iso, job_row["message_id"], job_row["content_version"]),
                )
            await db.commit()
    return True


async def _absa_worker_loop() -> None:
    """Durable background worker loop processing queued SQLite ABSA jobs."""
    wake_event = _get_absa_wake_event()
    while True:
        try:
            while await process_next_absa_job(DB_PATH):
                pass
            wake_event.clear()
            # Re-check once after clearing event so concurrent enqueue signals are never missed
            if await process_next_absa_job(DB_PATH):
                continue
            await asyncio.wait_for(wake_event.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("Unexpected error in ABSA durable worker loop")
            await asyncio.sleep(1.0)


async def flush_sentiment_jobs(timeout: float = 30.0) -> int:
    """Drain all queued and active SQLite ABSA jobs until none remain pending."""
    flushed = 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await process_next_absa_job(DB_PATH, ignore_available_at=True):
            flushed += 1
            continue
        async with get_db() as db:
            row = await (
                await db.execute("SELECT COUNT(*) AS cnt FROM absa_jobs WHERE status IN ('queued', 'processing')")
            ).fetchone()
            remaining = int(row["cnt"] or 0) if row else 0
        if remaining == 0:
            break
        await asyncio.sleep(0.02)
    return flushed


def _get_fallback_engine() -> LumaResponseEngine:
    global _fallback_engine
    if _fallback_engine is None or _fallback_engine.engagement_db != DB_PATH:
        use_env = (
            "unittest" not in sys.modules
            and "pytest" not in sys.modules
            and os.getenv("SYNAPSE_USE_ENV_FALLBACK_LLM", "1").strip() != "0"
            and bool(os.getenv("LLM_PROVIDER") or os.getenv("GEMINI_API_KEYS"))
        )
        llm = RotatingLLMClient() if use_env else RotatingLLMClient(provider="none", api_keys=[])
        _fallback_engine = LumaResponseEngine(
            llm_client=llm,
            trend_archive=_track_archive_path(),
            engagement_db=DB_PATH,
        )
    return _fallback_engine


async def _sync_excel_and_reload_engines(force: bool = False) -> dict[str, int] | None:
    """Sync modified Excel workbooks into SQLite/JSON and notify live AI engines to reload."""
    global _fallback_engine
    if os.getenv("SYNAPSE_ISOLATED_DEMO") == "1":
        return None
    counts = await sync_if_excel_changed(force=force, db_path=DB_PATH)
    if counts is not None:
        _fallback_engine = None
        if _track_archive_path() is not None or os.getenv("SYNAPSE_TRACK_URL"):
            with suppress(HTTPException):
                await request_collector("POST", "demo/reset", {"reload_kb": True})
    return counts


async def _ensure_official_kb_loaded() -> None:
    """Ensure SQLite kb_* tables and social_profiles.json are populated when official workbooks exist."""
    async with get_db() as db:
        row = await (await db.execute("SELECT COUNT(*) AS cnt FROM kb_films")).fetchone()
        if row and row["cnt"] > 0:
            return
    users_xlsm = OFFICIAL_DIR / "Social_Responder_01_Users.xlsm"
    films_xlsm = OFFICIAL_DIR / "Social_Responder_02_Films.xlsm"
    if users_xlsm.is_file() and films_xlsm.is_file():
        await load_official_kb(db_path=DB_PATH, export_json=True)


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class MockEventPayload(BaseModel):
    """Unified event payload matching SynapseMessageContract for mock/Kafka ingestion."""

    message_id: str = Field(default_factory=lambda: f"msg_{uuid4().hex[:8]}")
    conversation_id: str = Field(default_factory=lambda: f"conv_{uuid4().hex[:6]}")
    user_id: str | None = "unknown"
    channel: str = "facebook_comment"
    text: str
    timestamp: str = Field(default_factory=utc_now_iso)

    action: Literal["reply", "ignore", "escalate"] = "reply"
    intent: str = "general_inquiry"
    sentiment: str = "neutral"
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    reply_text: str = ""
    rag_sources: list[str] = Field(default_factory=list)
    guardrail_passed: bool = True
    retry_count: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=150, ge=0)

    escalation_reason: str | None = None
    delivery_status: Literal["sent", "retrying", "dlq"] | None = None
    last_error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResolveEscalationRequest(BaseModel):
    """Payload for human-in-the-loop escalation resolution."""

    status: Literal["approved", "edited_sent", "dismissed"] = "approved"
    human_reply: str | None = None
    reviewed_by: str = "CSKH_Agent"


class RegisterRequest(BaseModel):
    """User registration payload supporting First/Last name + Email or Username."""

    first_name: str = Field(default="", max_length=60)
    last_name: str = Field(default="", max_length=60)
    username: str | None = Field(default=None, min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_.-]+$")
    email: str = Field(min_length=5, max_length=120)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    """User login payload (supports email or username)."""

    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    """OWASP-compliant password change payload."""

    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class ProfileUpdateRequest(BaseModel):
    """Operator profile update payload."""

    email: str = Field(min_length=5, max_length=120)
    bio: str = Field(default="", max_length=160)
    links: list[str] = Field(default_factory=list, max_length=5)


class AIConfigUpdateRequest(BaseModel):
    """Profile AI provider, key pool, and local endpoint configuration."""

    provider: Literal["gemini", "openai", "deepseek", "openrouter", "ollama_local"] = "gemini"
    model_name: str = "gemini-3.5-flash-lite"
    api_keys: list[str] | None = None
    local_endpoint: str = "http://localhost:11434"


class ChatSendRequest(BaseModel):
    """Send a message from the Conversations UI as either a simulated viewer or a human Admin."""

    conversation_id: str
    text: str = Field(min_length=1, max_length=1000)
    mode: Literal["viewer", "admin"] = "viewer"
    film_id: str = ""
    question_time: str = "2026-09-28 16:15:32"
    platform: str = "youtube"
    reviewed_by: str = "Admin_CSKH"
    request_id: UUID | None = None


class KbUpdateRequest(BaseModel):
    """Admin CSKH Knowledge Base update payload (Module 02)."""

    source_id: str | None = None
    topic: str = "knowledge_inquiry"
    title: str = Field(min_length=2, max_length=200)
    content: str = Field(min_length=3, max_length=2000)
    film_id: str = ""
    valid_from: str = ""
    valid_to: str = ""


class EvalCaseInput(BaseModel):
    """Single test case for Automated Testing & Evaluation (Module 03)."""

    test_id: str
    category: str = ""
    question: str = Field(min_length=1, max_length=500)
    film_id: str = ""
    question_time: str = "2026-09-28 16:15:32"
    expected_action: Literal["reply", "escalate", "ignore"] = "reply"
    expected_source_prefix: str = "kb://lumaplay/"
    expected_source_ids: list[str] = Field(default_factory=list)
    expected_keywords: list[str] = Field(default_factory=list)
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)


class EvalRunRequest(BaseModel):
    """Automated test suite execution payload."""

    cases: list[EvalCaseInput] = Field(default_factory=list)
    testset: str | None = None
    engine_config: Literal["deterministic", "ollama", "gemini"] = "deterministic"


class DemoQueryRequest(BaseModel):
    """Time-travel LumaPlay RAG query against official SQLite tables."""

    question: str = Field(min_length=1, max_length=500)
    film_id: str = ""
    question_time: str = "2026-09-28 16:15:32"
    conversation_id: str | None = None
    platform: str = "youtube"


class WssConnectRequest(BaseModel):
    """Request payload to connect or switch the production WebSocket stream URL."""

    wss_url: str = Field(min_length=6, max_length=500)


MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5
SESSION_TTL_HOURS = 24
COMMON_PASSWORDS = {"password", "12345678", "qwerty123", "admin123", "letmein1"}
DUMMY_HASH = "0" * 32 + "$" + "0" * 64


def validate_password_strength(password: str) -> None:
    """Enforce OWASP ASVS password complexity rules."""
    if password.lower() in COMMON_PASSWORDS:
        raise HTTPException(status_code=400, detail="Mật khẩu nằm trong danh sách mật khẩu yếu phổ biến")
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Mật khẩu phải có ít nhất 8 ký tự")
    if not (re.search(r"[A-Z]", password) and re.search(r"[a-z]", password) and re.search(r"\d", password)):
        raise HTTPException(
            status_code=400,
            detail="Mật khẩu phải chứa ít nhất 1 chữ hoa, 1 chữ thường và 1 chữ số",
        )


def hash_token(raw_token: str) -> str:
    """Hash a session token with SHA-256 before storing or querying in DB."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash password with PBKDF2-HMAC-SHA256 (310,000 iterations per OWASP) and a random salt."""
    used_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), used_salt.encode("utf-8"), 310_000)
    return f"{used_salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify password against stored PBKDF2 hash in constant time."""
    if "$" not in stored_hash:
        return False
    salt, _ = stored_hash.split("$", 1)
    return hmac.compare_digest(hash_password(password, salt), stored_hash)


def mask_api_key(key: str) -> str:
    """Mask an API key for safe UI display."""
    cleaned = key.strip()
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:5]}...{cleaned[-4:]}"


async def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Resolve authenticated user from Bearer token using hashed token lookup and TTL check."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Bearer token")
    raw_token = authorization.removeprefix("Bearer ").strip()
    token_digest = hash_token(raw_token)
    now_iso = utc_now_iso()

    async with get_db() as db:
        cursor = await db.execute(
            """
            SELECT u.id, u.username, u.email, u.role, u.bio, u.links_json, u.created_at, s.expires_at
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.token_hash = ?
            """,
            (token_digest,),
        )
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=401, detail="Session expired or invalid")
        if row["expires_at"] <= now_iso:
            await db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest,))
            await db.commit()
            raise HTTPException(status_code=401, detail="Session expired")

    result = dict(row)
    result["links"] = json.loads(result.pop("links_json", "[]") or "[]")
    result.pop("expires_at", None)
    return result


class ConnectionManager:
    """Manages active WebSocket connections for real-time dashboard updates."""

    def __init__(self) -> None:
        self.active_connections: list[WebSocket] = []

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove a disconnected WebSocket client."""
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        """Send a JSON message to all connected clients, pruning dead sockets."""
        stale: list[WebSocket] = []
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception:
                stale.append(connection)

        for connection in stale:
            self.disconnect(connection)


manager = ConnectionManager()


class RoomManager:
    """Manages active viewer/moderator WebSocket subscribers per screening room."""

    def __init__(self) -> None:
        self.rooms: dict[str, list[tuple[WebSocket, int]]] = {}

    def connect(self, room_id: str, websocket: WebSocket, user_id: int) -> None:
        self.rooms.setdefault(room_id, []).append((websocket, user_id))

    def disconnect(self, room_id: str, websocket: WebSocket) -> None:
        conns = self.rooms.get(room_id)
        if not conns:
            return
        self.rooms[room_id] = [(ws, uid) for ws, uid in conns if ws is not websocket]
        if not self.rooms[room_id]:
            self.rooms.pop(room_id, None)

    def viewer_count(self, room_id: str) -> int:
        return len({uid for _, uid in self.rooms.get(room_id, [])})

    async def broadcast(self, room_id: str, message: dict[str, Any]) -> None:
        conns = list(self.rooms.get(room_id, []))
        stale: list[WebSocket] = []
        for ws, _uid in conns:
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(room_id, ws)


room_manager = RoomManager()


async def _handle_live_wss_event(mapped: dict[str, Any], _fields: dict[str, Any]) -> None:
    """Ingest a mapped standalone WSS event, enrich via live Excel KB if needed, and broadcast."""
    await _sync_excel_and_reload_engines()
    if mapped.get("action") != "ignore" and not mapped.get("reply_text"):
        meta = mapped.get("metadata") or {}
        q_time = str(meta.get("created_at") or mapped.get("timestamp") or utc_now_iso())
        film_id = str(meta.get("film_id") or "").strip().upper()
        async with get_db() as db:
            evidence = await _lookup_lumaplay_evidence(
                db,
                str(mapped.get("text") or ""),
                film_id,
                q_time,
                str(mapped.get("conversation_id") or ""),
            )
        if evidence["source_codes"]:
            mapped["reply_text"] = evidence["answer"]
            mapped["rag_sources"] = evidence["source_codes"]
            mapped["confidence"] = evidence["confidence"]
            mapped["action"] = "reply"
            mapped["guardrail_passed"] = True
        elif mapped.get("action") == "reply":
            mapped["action"] = "escalate"
            mapped["confidence"] = 0.45
            mapped["guardrail_passed"] = False
            mapped["escalation_reason"] = evidence["reason"]
    await ingest_event(MockEventPayload(**mapped), infer_delivery=False)
    status_payload = await build_wss_status_payload()
    await manager.broadcast({"type": "wss_status", "data": status_payload})


async def _handle_wss_state_change(_state: dict[str, Any]) -> None:
    """Broadcast updated standalone WSS connection state to all connected dashboard clients."""
    status_payload = await build_wss_status_payload()
    await manager.broadcast({"type": "wss_status", "data": status_payload})


wss_manager = WssStreamManager(
    on_event=_handle_live_wss_event,
    on_state_change=_handle_wss_state_change,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize SQLite schema, official KB tables, durable ABSA worker, and Track 2 importer."""
    if os.getenv("SYNAPSE_ISOLATED_DEMO") != "1" and "unittest" not in sys.modules and "pytest" not in sys.modules:
        load_local_env()
    await init_db()
    try:
        await _ensure_official_kb_loaded()
        await _sync_excel_and_reload_engines()
        await repair_demo_film_responses()
    except Exception:
        LOG.exception("Failed to preload official KB tables into dashboard DB")
    await recover_absa_jobs(DB_PATH)
    absa_worker = asyncio.create_task(_absa_worker_loop())
    archive = os.getenv("SYNAPSE_TRACK_DB")
    task = asyncio.create_task(import_track_results(Path(archive).resolve())) if archive else None
    try:
        yield
    finally:
        absa_worker.cancel()
        with suppress(asyncio.CancelledError):
            await absa_worker
        await recover_absa_jobs(DB_PATH)
        await flush_sentiment_jobs()
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await wss_manager.stop()


app = FastAPI(title="Synapse Dashboard API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_owasp_security_headers(request: Request, call_next):
    """Attach OWASP-recommended security headers and disable caching on auth/profile routes."""
    path = request.url.path
    viewer_path = (
        path in {"/api/films", "/api/profile", "/api/rooms"}
        or path.startswith("/api/films/")
        or path.startswith("/api/rooms/")
    )
    protected = path.startswith("/api/") and not path.startswith("/api/auth/")
    ingestion = path in {"/api/events", "/mock/event"}
    if request.method != "OPTIONS" and (protected or ingestion):
        ingest_token = os.getenv("SYNAPSE_INGEST_TOKEN")
        authorization = request.headers.get("authorization", "")
        trusted_ingestor = ingestion and ingest_token and hmac.compare_digest(
            authorization.encode(), f"Bearer {ingest_token}".encode()
        )
        reload_secret = os.getenv("SYNAPSE_RELOAD_TOKEN", "").strip()
        supplied_reload = (request.headers.get("x-synapse-reload-token") or "").strip()
        client_host = request.client.host if request.client else ""
        trusted_reloader = bool(
            path == "/api/analytics/absa/reload-model"
            and reload_secret
            and supplied_reload
            and hmac.compare_digest(reload_secret, supplied_reload)
            and client_host in {"127.0.0.1", "::1", "localhost", "testclient"}
        )
        if not trusted_ingestor and not trusted_reloader:
            try:
                user = await get_current_user(authorization)
                if not viewer_path and user["role"] not in {"operator", "admin"}:
                    raise HTTPException(403, detail="Operator access required")
                request.state.user = user
            except HTTPException as error:
                return JSONResponse({"detail": error.detail}, status_code=error.status_code)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if protected or path.startswith("/api/auth/"):
        response.headers["Cache-Control"] = "no-store"
    return response


async def ingest_event(
    event: MockEventPayload,
    live_ref=None,
    infer_delivery: bool = True,
) -> dict[str, Any] | None:
    """Persist an incoming event to SQLite and broadcast it over WebSocket."""
    now = live_ref[2]["processed_at"] if live_ref else utc_now_iso()
    safe_user_id = event.user_id or "unknown"
    delivery_status = event.delivery_status
    if live_ref is None and infer_delivery and delivery_status is None and event.action == "reply":
        delivery_status = "dlq" if event.retry_count >= 3 else ("retrying" if event.retry_count > 0 else "sent")

    async with get_db() as db:
        if live_ref:
            source, row_id, reference = live_ref
            marker = await db.execute(
                "INSERT OR IGNORE INTO track_imports VALUES (?, ?, ?, ?)",
                (source, row_id, event.message_id, json.dumps(reference, ensure_ascii=False)),
            )
            if marker.rowcount == 0:
                return None

        conflict_action = (
            "DO NOTHING" if event.channel == "film_community" and event.metadata.get("community_request_hash")
            else "DO UPDATE SET raw_text=excluded.raw_text, channel=excluded.channel, metadata_json=excluded.metadata_json"
        )
        inserted = await db.execute(
            f"""
            INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, metadata_json, created_at, is_spoiler)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) {conflict_action}
            """,
            (
                event.message_id,
                event.conversation_id,
                safe_user_id,
                event.channel,
                event.text,
                json.dumps(event.metadata, ensure_ascii=False),
                event.timestamp,
                int(conflict_action == "DO NOTHING" and bool(event.metadata.get("community_spoiler"))),
            ),
        )
        if conflict_action == "DO NOTHING" and inserted.rowcount == 0:
            raise HTTPException(409, "Community request already recorded")

        await db.execute(
            """
            INSERT INTO ai_results (
                message_id, action, intent, sentiment, confidence,
                reply_text, rag_sources, guardrail_passed, latency_ms, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                action = excluded.action,
                intent = excluded.intent,
                sentiment = excluded.sentiment,
                confidence = excluded.confidence,
                reply_text = excluded.reply_text,
                rag_sources = excluded.rag_sources,
                guardrail_passed = excluded.guardrail_passed,
                latency_ms = excluded.latency_ms,
                created_at = excluded.created_at
            """,
            (
                event.message_id,
                event.action,
                event.intent,
                event.sentiment,
                event.confidence,
                event.reply_text,
                json.dumps(event.rag_sources, ensure_ascii=False),
                int(event.guardrail_passed),
                event.latency_ms,
                now,
            ),
        )

        if event.action == "escalate":
            reason = event.escalation_reason or (
                "Guardrail blocked" if not event.guardrail_passed else f"Sentiment={event.sentiment}, Confidence={event.confidence:.2f}"
            )
            await db.execute(
                """
                INSERT INTO escalations (message_id, reason, status, created_at)
                VALUES (?, ?, 'pending', ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    reason = excluded.reason
                """,
                (event.message_id, reason, now),
            )

        if delivery_status is not None:
            await db.execute(
                """
                INSERT INTO delivery_logs (message_id, status, retry_count, last_error, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    status = excluded.status,
                    retry_count = excluded.retry_count,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    event.message_id,
                    delivery_status,
                    event.retry_count,
                    event.last_error,
                    now,
                ),
            )

        await db.commit()

    record = event.model_dump()
    record["user_id"] = safe_user_id
    record["delivery_status"] = delivery_status
    record["received_at"] = now
    if live_ref:
        record["track"] = live_ref[2]
    await manager.broadcast({"type": "new_event", "data": record})
    return record


async def repair_demo_film_responses() -> int:
    """Reprocess pending simulated reviews and engagement questions from older engines."""
    async with get_db() as db:
        rows = await (await db.execute("""
            SELECT m.*, f.title AS film_title
            FROM messages m JOIN ai_results a USING (message_id)
            JOIN escalations e USING (message_id)
            LEFT JOIN kb_films f ON f.film_id = upper(json_extract(m.metadata_json, '$.film_id'))
            WHERE substr(m.message_id, 1, 5) = 'DEMO_' AND m.user_id = 'SOC_DEMO_ANON'
              AND a.intent IN ('general_inquiry', 'out_of_scope_inquiry')
              AND a.action = 'escalate' AND e.status = 'pending'
        """)).fetchall()

    repaired = 0
    for row in rows:
        text = row["raw_text"]
        is_trend = ranking_intent(text) == "film_trends"
        is_engagement = film_feedback_question(text)
        is_review = film_review_sentiment(
            text, has_film=bool(row["film_title"]), film_title=row["film_title"] or "",
        ) is not None
        if not (is_trend or is_engagement or is_review):
            continue
        metadata = json.loads(row["metadata_json"])
        engine = _get_fallback_engine()
        result = await asyncio.to_thread(engine.process_envelope, {
            "message_id": row["message_id"],
            "conversation_id": row["conversation_id"],
            "content": text,
            "film_id": metadata.get("film_id"),
            "created_at": row["created_at"],
        })
        if result["action"] != "reply" or not result["guardrail_passed"] or result["intent"] not in {
            "feedback_positive", "feedback_review", "film_trends", "film_feedback_stats",
        }:
            continue
        resolved = result["trace"]["resolved_context"]
        metadata["film_id"] = resolved["film_id"]
        metadata["context_applied"] = resolved["used_history"]
        metadata["context_resolution"] = resolved["context_resolution"]
        metadata["generation_mode"] = result["trace"]["generation_mode"]
        metadata["trace_steps"] = [
            f"Đã xử lý lại tại thời điểm hỏi {row['created_at']}.",
            f"Nguồn trích dẫn: {', '.join(result['rag_sources'])}.",
        ]
        async with get_db() as db:
            updated = await db.execute("""
                UPDATE ai_results SET action = 'reply', intent = ?, sentiment = ?, confidence = ?,
                       reply_text = ?, rag_sources = ?, guardrail_passed = ?, latency_ms = ?
                WHERE message_id = ? AND action = 'escalate'
                  AND intent IN ('general_inquiry', 'out_of_scope_inquiry')
                  AND EXISTS (SELECT 1 FROM escalations WHERE message_id = ? AND status = 'pending')
            """, (
                result["intent"], result["sentiment"], result["confidence"], result["reply_text"],
                json.dumps(result["rag_sources"]), result["guardrail_passed"], result["latency_ms"],
                row["message_id"], row["message_id"],
            ))
            if updated.rowcount:
                await db.execute(
                    "UPDATE messages SET metadata_json = ? WHERE message_id = ?",
                    (json.dumps(metadata, ensure_ascii=False), row["message_id"]),
                )
                await db.execute("""
                    UPDATE escalations SET status = 'dismissed', reviewed_by = 'system',
                           reviewed_at = ? WHERE message_id = ? AND status = 'pending'
                """, (utc_now_iso(), row["message_id"]))
                repaired += 1
            await db.commit()
    return repaired


async def import_track_results(source: Path) -> None:
    """Continuously import newly processed Track 2 Kafka/AI results from collector SQLite."""
    while True:
        try:
            rows = await pending_results(source)
            for row in rows:
                converted = to_dashboard_result(row)
                if converted:
                    event, reference = converted
                    await ingest_event(
                        MockEventPayload(**event),
                        live_ref=(str(source), row["event_row_id"], reference),
                        infer_delivery=False,
                    )
                else:
                    async with get_db() as db:
                        await db.execute(
                            "INSERT OR IGNORE INTO track_imports VALUES (?, ?, NULL, NULL)",
                            (str(source), row["event_row_id"]),
                        )
                        await db.commit()
            await asyncio.sleep(0.1 if len(rows) == 100 else 1)
        except (sqlite3.Error, ValueError):
            LOG.exception("Track 2 import will retry")
            await asyncio.sleep(2)


async def request_collector(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Proxy control or inference requests to the Track 2 collector or dedicated LLM engine."""
    if os.getenv("SYNAPSE_ISOLATED_DEMO") == "1":
        raise HTTPException(503, "Collector disabled in isolated demo")
    base = (base_url or os.getenv("SYNAPSE_TRACK_URL", "http://127.0.0.1:8768")).rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=75 if path == "respond" else 4) as client:
            response = await client.request(method, f"{base}/api/{path}", json=payload)
    except httpx.RequestError as error:
        raise HTTPException(503, "Bộ nhận Track 2 đang không phản hồi.") from error
    try:
        data = response.json()
    except ValueError as error:
        raise HTTPException(502, "Bộ nhận trả về dữ liệu không hợp lệ.") from error
    if response.is_error:
        raise HTTPException(response.status_code, data.get("error", "Bộ nhận từ chối yêu cầu."))
    return data


@app.get("/api/track/status")
async def track_status(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return await request_collector("GET", "status")


@app.get("/api/track/events/{row_id}")
async def track_raw_event(row_id: int, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return await request_collector("GET", f"events/{row_id}")


@app.post("/api/track/{command}")
async def track_command(
    command: Literal["connect", "disconnect", "respond"],
    payload: dict[str, Any],
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return await request_collector("POST", command, payload)


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}


def _track_archive_path() -> Path | None:
    """Return the resolved collector SQLite path when SYNAPSE_TRACK_DB is configured and present."""
    archive = os.getenv("SYNAPSE_TRACK_DB")
    if not archive:
        return None
    path = Path(archive).resolve()
    return path if path.is_file() else None


async def build_wss_status_payload() -> dict[str, Any]:
    """Return ingestion stats plus live collector/WSS state and Kafka transport info."""
    source = _track_archive_path()
    if source is not None:
        stats, _ = await archive_logs(source, 1)
    else:
        async with get_db() as db:
            raw_row = await (
                await db.execute(
                    """
                    SELECT
                        COUNT(*) AS total_raw_events,
                        SUM(CASE WHEN pipeline_stage = 'ANALYZED_ONLY' THEN 1 ELSE 0 END) AS analyzed_only_count,
                        SUM(CASE WHEN status = 'DUPLICATE_IGNORED' THEN 1 ELSE 0 END) AS duplicate_ignored,
                        MAX(sequence_number) AS latest_sequence_number,
                        MAX(created_at) AS last_event_time
                    FROM raw_wss_events
                    """
                )
            ).fetchone()
            proc_row = await (
                await db.execute("SELECT COUNT(*) AS unique_processed FROM processed_business_events")
            ).fetchone()
        stats = {
            "total_raw_events": raw_row["total_raw_events"] or 0,
            "analyzed_only_count": raw_row["analyzed_only_count"] or 0,
            "duplicate_ignored": raw_row["duplicate_ignored"] or 0,
            "unique_processed": proc_row["unique_processed"] or 0,
            "latest_sequence_number": raw_row["latest_sequence_number"] or 0,
            "last_event_time": raw_row["last_event_time"],
        }

    track_state: dict[str, Any] | None = None
    if os.getenv("SYNAPSE_TRACK_URL"):
        try:
            track_state = await request_collector("GET", "status")
        except HTTPException:
            track_state = None

    if track_state is not None:
        st = track_state.get("status", "idle")
        stats.update(
            {
                "running": st in {"connecting", "open", "waiting", "receiving", "retrying"},
                "connected": st in {"waiting", "receiving"},
                "wss_url": track_state.get("url"),
                "last_error": track_state.get("detail") if st in {"error", "retrying"} else None,
                "events_received_session": track_state.get("count", 0),
                "track_status": track_state,
            }
        )
    else:
        stats.update(wss_manager.get_state())
        stats["track_status"] = None
    return stats


@app.get("/api/wss/status")
async def get_wss_status() -> dict[str, Any]:
    """Return ingestion statistics and live connection state from the production WSS stream."""
    return await build_wss_status_payload()


@app.post("/api/wss/connect")
async def connect_wss_stream(body: WssConnectRequest) -> dict[str, Any]:
    """Connect or switch the live Track 2 collector (or fallback WSS ingestor) to a new URL."""
    target_url = body.wss_url.strip()
    if not target_url.startswith(("ws://", "wss://")):
        raise HTTPException(
            status_code=400,
            detail="Địa chỉ WebSocket phải bắt đầu bằng ws:// hoặc wss://",
        )
    if os.getenv("SYNAPSE_TRACK_URL"):
        try:
            await request_collector("POST", "connect", {"url": target_url})
            payload = await build_wss_status_payload()
            await manager.broadcast({"type": "wss_status", "data": payload})
            return payload
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
    await wss_manager.start(target_url)
    await asyncio.sleep(0.25)
    payload = await build_wss_status_payload()
    await manager.broadcast({"type": "wss_status", "data": payload})
    return payload


@app.post("/api/wss/disconnect")
async def disconnect_wss_stream() -> dict[str, Any]:
    """Stop the live Track 2 collector connection (or fallback WSS ingestor)."""
    if os.getenv("SYNAPSE_TRACK_URL"):
        try:
            await request_collector("POST", "disconnect", {})
            payload = await build_wss_status_payload()
            await manager.broadcast({"type": "wss_status", "data": payload})
            return payload
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
    await wss_manager.stop()
    payload = await build_wss_status_payload()
    await manager.broadcast({"type": "wss_status", "data": payload})
    return payload


@app.get("/api/wss/logs")
async def get_wss_logs(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Return one page of raw WSS events. The first paint never reads the whole table."""
    source = _track_archive_path()
    if source is not None:
        _, logs = await archive_logs(source, limit, offset=offset, bounded=True)
        return logs

    async with get_db() as db:
        raw_rows = await (
            await db.execute(
                """
                SELECT event_id, run_id, sequence_number, business_event_id,
                       event_time, pipeline_stage, status, created_at
                FROM raw_wss_events
                ORDER BY rowid DESC
                LIMIT ? OFFSET ?
                """,
                (limit + 1, offset),
            )
        ).fetchall()

        proc_rows = await (
            await db.execute(
                """
                SELECT business_event_id, first_event_id, processed_at
                FROM processed_business_events
                ORDER BY rowid DESC
                LIMIT ? OFFSET ?
                """,
                (limit + 1, offset),
            )
        ).fetchall()

        dup_rows = await (
            await db.execute(
                """
                SELECT event_id, sequence_number, business_event_id, pipeline_stage, created_at
                FROM raw_wss_events
                WHERE status = 'DUPLICATE_IGNORED'
                ORDER BY rowid DESC
                LIMIT ? OFFSET ?
                """,
                (limit + 1, offset),
            )
        ).fetchall()

    has_more = len(raw_rows) > limit or len(proc_rows) > limit or len(dup_rows) > limit
    return {
        "raw_events": [dict(r) for r in raw_rows[:limit]],
        "processed_events": [dict(r) for r in proc_rows[:limit]],
        "duplicates_blocked": [dict(r) for r in dup_rows[:limit]],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
    }


@app.get("/api/dataset/stats")
async def get_dataset_stats() -> dict[str, Any]:
    """Return row counts of loaded official BTC LumaPlay tables (auto-syncing Excel edits)."""
    await _sync_excel_and_reload_engines()
    tables = {
        "Knowledge": "kb_knowledge",
        "Schedule_History": "kb_schedule_history",
        "Episodes": "kb_episodes",
        "Films": "kb_films",
        "QA": "kb_qa",
        "Brand_Policy": "kb_brand_policy",
        "Automation_Policy": "kb_automation_policy",
        "Social_Profiles": "kb_social_profiles",
    }
    counts: dict[str, int] = {}
    async with get_db() as db:
        for label, tbl in tables.items():
            row = await (await db.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}")).fetchone()
            counts[label] = row["cnt"] if row else 0
    return {"tables": counts, "privacy_isolated": True}


@app.post("/api/dataset/reload")
async def reload_dataset_from_excel() -> dict[str, Any]:
    """Force reload of official Excel workbooks into SQLite and live AI engines."""
    reloaded = await _sync_excel_and_reload_engines(force=True)
    stats = await get_dataset_stats()
    return {"reloaded": reloaded is not None, **stats}


@app.get("/api/kb/source/{source_id:path}")
async def get_kb_source_detail(source_id: str) -> dict[str, Any]:
    """Return full text and validity window for a cited kb://lumaplay/... source (Module 02)."""
    clean_id = source_id.replace("kb://lumaplay/", "").strip()
    if clean_id.startswith("TREND_"):
        source = await asyncio.to_thread(
            lambda: resolve_trend_source(clean_id, _track_archive_path(), _get_fallback_engine().kb, DB_PATH)
        )
        if source is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy số liệu xu hướng.")
        return {
            "source_id": clean_id,
            "source_uri": f"kb://lumaplay/{clean_id}",
            "table": source["source_table"],
            "title": source["title"],
            "content": source["content"],
            "valid_from": "",
            "valid_to": source["valid_to"],
        }
    async with get_db() as db:
        kb = await (
            await db.execute(
                """
                SELECT source_id, topic, title, content, text, film_id, valid_from, valid_to
                FROM kb_knowledge
                WHERE source_id = ?
                LIMIT 1
                """,
                (clean_id,),
            )
        ).fetchone()
        if kb:
            return {
                "source_id": kb["source_id"],
                "source_uri": f"kb://lumaplay/{kb['source_id']}",
                "table": "Knowledge",
                "title": kb["title"] or kb["topic"] or "Kho tri thức",
                "content": (kb["content"] or kb["text"] or "").strip(),
                "film_id": kb["film_id"] or "",
                "valid_from": kb["valid_from"] or "",
                "valid_to": kb["valid_to"] or "",
            }

        sched = await (
            await db.execute(
                """
                SELECT s.schedule_id, s.film_id, s.episode_id, s.scheduled_release_at,
                       s.valid_from, s.valid_to, s.channel, s.note,
                       e.episode_number
                FROM kb_schedule_history s
                LEFT JOIN kb_episodes e ON s.episode_id = e.episode_id
                WHERE s.schedule_id = ?
                LIMIT 1
                """,
                (clean_id,),
            )
        ).fetchone()
        if sched:
            ep_txt = f"Tập {sched['episode_number']}" if sched["episode_number"] else sched["episode_id"]
            return {
                "source_id": sched["schedule_id"],
                "source_uri": f"kb://lumaplay/{sched['schedule_id']}",
                "table": "Schedule_History",
                "title": f"Lịch phát sóng {sched['film_id']} • {ep_txt}",
                "content": f"Phát lúc {sched['scheduled_release_at']} trên {sched['channel'] or 'LumaPlay'}. {sched['note'] or ''}".strip(),
                "film_id": sched["film_id"] or "",
                "valid_from": sched["valid_from"] or "",
                "valid_to": sched["valid_to"] or "",
            }

        pol = await (
            await db.execute(
                "SELECT policy_id, policy_group, rule, effective_from FROM kb_brand_policy WHERE policy_id = ? LIMIT 1",
                (clean_id,),
            )
        ).fetchone()
        if pol:
            return {
                "source_id": pol["policy_id"],
                "source_uri": f"kb://lumaplay/{pol['policy_id']}",
                "table": "Brand_Policy",
                "title": pol["policy_group"] or "Chính sách thương hiệu",
                "content": pol["rule"] or "",
                "film_id": "",
                "valid_from": pol["effective_from"] or "",
                "valid_to": "",
            }

        if clean_id.startswith("QA_"):
            stt = clean_id.replace("QA_", "", 1)
            qa = await (
                await db.execute("SELECT stt, question, answer FROM kb_qa WHERE stt = ? LIMIT 1", (stt,))
            ).fetchone()
            if qa:
                return {
                    "source_id": clean_id,
                    "source_uri": f"kb://lumaplay/{clean_id}",
                    "table": "QA",
                    "title": qa["question"] or "Hỏi đáp thường gặp",
                    "content": qa["answer"] or "",
                    "film_id": "",
                    "valid_from": "",
                    "valid_to": "",
                }

    raise HTTPException(status_code=404, detail=f"Không tìm thấy nguồn {clean_id}")


_PUBLIC_MEDIA_DIR = Path(__file__).resolve().parents[2] / "apps" / "dashboard" / "public" / "media"
_INTERNAL_CITATION_TAG_RE = re.compile(r"\s*\[(?:KB|SCH|EP|POL|AUTO|QA|FILM)[A-Za-z0-9_-]*\]", re.IGNORECASE)
_INTERNAL_SOURCE_PAREN_RE = re.compile(r"\s*\((?:Nguồn|Source|Tài liệu)[^)]*\)", re.IGNORECASE)
_QUESTION_WORD_RE = re.compile(
    r"\b(?:khi nào|mấy giờ|bao nhiêu|giá gói|gói nào|mã lỗi|lỗi\s+[ev]\d+|"
    r"làm sao|hướng dẫn|hoàn tiền|trừ tiền|hủy gia hạn|chính sách|khuyến mãi|"
    r"phụ đề|thuyết minh|bao lâu|thời lượng|tập mấy|tập tiếp theo|tập sau|"
    r"phim gì|chiếu ở đâu|kênh nào|mấy tập)\b"
)
_VIEWER_REPLY_INTENTS = {
    "schedule_lookup",
    "schedule_question",
    "film_information",
    "film_runtime",
    "film_info",
    "film_facts",
    "pricing",
    "pricing_inquiry",
    "promo_inquiry",
    "qa_inquiry",
    "technical_support",
    "playback_issue",
    "promotion",
    "policy_inquiry",
    "clarification",
    "film_feedback_stats",
    "film_trends",
    "content_request",
    "general_inquiry",
}


def _resolve_film_video_url(film_id: str, configured: dict[str, Any] | None = None) -> str | None:
    videos = configured if configured is not None else json.loads(os.getenv("SYNAPSE_FILM_VIDEOS") or "{}")
    if film_id in videos and videos[film_id]:
        return str(videos[film_id])
    fid_lower = film_id.strip().lower()
    if fid_lower and (_PUBLIC_MEDIA_DIR / f"{fid_lower}.mp4").is_file():
        return f"/media/{fid_lower}.mp4"
    return None


def _sanitize_viewer_reply(raw: str) -> str:
    cleaned = _INTERNAL_CITATION_TAG_RE.sub("", raw or "")
    cleaned = _INTERNAL_SOURCE_PAREN_RE.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _decide_public_film_reply(
    *,
    text: str,
    result: dict[str, Any],
    is_spoiler: bool,
) -> dict[str, Any]:
    """Selectively publish a clean Synapse AI reply below public film comments per rules."""
    if is_spoiler:
        return {"status": "skipped", "reply_text": "", "rag_sources": [], "needs_private_support": False}

    action = str(result.get("action") or "")
    intent = str(result.get("intent") or "")
    confidence = float(result.get("confidence") or 0.0)
    guardrail_passed = bool(result.get("guardrail_passed", False))
    escalation_reason = str(result.get("escalation_reason") or "")
    raw_reply = str(result.get("reply_text") or result.get("answer") or "")
    rag_sources = list(result.get("rag_sources") or result.get("citations") or [])
    lower_q = text.lower().strip()
    has_question_signal = ("?" in text) or bool(_QUESTION_WORD_RE.search(lower_q))

    if intent in {
        "feedback_positive",
        "feedback_negative",
        "feedback_neutral",
        "feedback_review",
        "film_review",
        "praise",
        "spam",
        "off_topic",
        "irrelevant",
        "other",
    }:
        return {"status": "skipped", "reply_text": "", "rag_sources": rag_sources, "needs_private_support": False}

    if intent == "general_inquiry" and not has_question_signal:
        return {"status": "skipped", "reply_text": "", "rag_sources": rag_sources, "needs_private_support": False}

    if action == "ignore":
        return {"status": "skipped", "reply_text": "", "rag_sources": rag_sources, "needs_private_support": False}

    if action == "escalate":
        if (
            intent
            in {
                "payment_complaint",
                "refund_request",
                "refund_review",
                "complaint_review",
                "billing",
                "security",
                "security_escalation",
                "privacy",
                "account_issue",
            }
            or any(tok in escalation_reason.lower() for tok in ("refund", "payment", "security", "privacy", "policy"))
        ):
            return {
                "status": "handoff",
                "reply_text": "Trường hợp liên quan tài khoản hoặc giao dịch cần kiểm tra riêng — bạn vui lòng nhắn qua mục Chat riêng với hỗ trợ nhé.",
                "rag_sources": rag_sources,
                "needs_private_support": True,
            }
        if escalation_reason in {"no_valid_source", "abstain_no_valid_source"} and (
            "schedule" in intent or any(w in lower_q for w in ("lịch", "tập", "khi nào", "mấy giờ", "phần 2"))
        ):
            return {
                "status": "published",
                "reply_text": "Hiện hệ thống chưa có lịch phát sóng chính thức được xác nhận cho nội dung này.",
                "rag_sources": rag_sources,
                "needs_private_support": False,
            }
        if has_question_signal and intent in {"legal", "legal_escalation", "out_of_scope_ranking", "out_of_scope_inquiry"}:
            return {
                "status": "handoff",
                "reply_text": "Câu hỏi này cần nhân viên kiểm tra trực tiếp — bạn hãy mở mục Chat riêng với hỗ trợ để được phản hồi chi tiết.",
                "rag_sources": rag_sources,
                "needs_private_support": True,
            }
        return {"status": "skipped", "reply_text": "", "rag_sources": rag_sources, "needs_private_support": False}

    if (
        action == "reply"
        and guardrail_passed
        and (confidence >= 0.85 or intent == "clarification")
        and (intent in _VIEWER_REPLY_INTENTS or has_question_signal)
    ):
        clean_text = _sanitize_viewer_reply(raw_reply)
        if clean_text and not clean_text.lower().startswith("rất vui bạn thích"):
            return {
                "status": "published",
                "reply_text": clean_text,
                "rag_sources": rag_sources,
                "needs_private_support": False,
            }

    return {"status": "skipped", "reply_text": "", "rag_sources": rag_sources, "needs_private_support": False}


@app.get("/api/films")
async def public_films(request: Request) -> list[dict[str, Any]]:
    videos = json.loads(os.getenv("SYNAPSE_FILM_VIDEOS") or "{}")
    user = getattr(request.state, "user", None)
    async with get_db() as db:
        rows = await (await db.execute("""
            SELECT film_id, title, genre, synopsis, runtime_minutes
            FROM kb_films WHERE title != '' ORDER BY title, film_id
        """)).fetchall()
        watch_map: dict[str, dict[str, Any]] = {}
        if user:
            wrows = await (
                await db.execute(
                    "SELECT film_id, saved, position_seconds, duration_seconds FROM viewer_watch_state WHERE user_id = ?",
                    (user["id"],),
                )
            ).fetchall()
            watch_map = {str(r["film_id"]): dict(r) for r in wrows}
    out = []
    for row in rows:
        item = dict(row)
        fid = str(item["film_id"])
        item["video_url"] = _resolve_film_video_url(fid, videos)
        ws = watch_map.get(fid)
        item["saved"] = bool(ws["saved"]) if ws else False
        item["position_seconds"] = float(ws["position_seconds"]) if ws else 0.0
        out.append(item)
    return out


@app.get("/api/films/{film_id}")
async def public_film_detail(film_id: str, request: Request) -> dict[str, Any]:
    fid = film_id.strip().upper()
    videos = json.loads(os.getenv("SYNAPSE_FILM_VIDEOS") or "{}")
    user = getattr(request.state, "user", None)
    async with get_db() as db:
        film_row = await (
            await db.execute(
                """
                SELECT film_id, title, content_type, genre, subgenre, language,
                       origin_country, age_rating, release_at, runtime_minutes,
                       synopsis, access_tier, status
                FROM kb_films WHERE upper(film_id) = ?
                """,
                (fid,),
            )
        ).fetchone()
        if film_row is None:
            raise HTTPException(404, detail="Film not found")
        ep_rows = await (
            await db.execute(
                """
                SELECT episode_id, season, episode_number, episode_title,
                       runtime_minutes, available_from, is_finale
                FROM kb_episodes
                WHERE upper(film_id) = ?
                ORDER BY CAST(COALESCE(NULLIF(trim(season), ''), '1') AS INTEGER),
                         CAST(COALESCE(NULLIF(trim(episode_number), ''), '0') AS INTEGER),
                         episode_id
                """,
                (fid,),
            )
        ).fetchall()
        sch_rows = await (
            await db.execute(
                """
                SELECT s.schedule_id, s.episode_id, e.episode_number, s.scheduled_release_at,
                       s.channel, s.announced_at, s.valid_from, s.valid_to, s.note
                FROM kb_schedule_history s
                LEFT JOIN kb_episodes e ON s.episode_id = e.episode_id
                WHERE upper(s.film_id) = ?
                ORDER BY s.scheduled_release_at ASC, s.valid_from DESC
                LIMIT 25
                """,
                (fid,),
            )
        ).fetchall()
        watch_row = None
        if user:
            watch_row = await (
                await db.execute(
                    "SELECT saved, position_seconds, duration_seconds, updated_at FROM viewer_watch_state WHERE user_id = ? AND film_id = ?",
                    (user["id"], fid),
                )
            ).fetchone()
    payload = dict(film_row)
    payload["video_url"] = _resolve_film_video_url(fid, videos)
    payload["episodes"] = [dict(r) for r in ep_rows]
    payload["schedules"] = [dict(r) for r in sch_rows]
    payload["watch_state"] = (
        {
            "saved": bool(watch_row["saved"]),
            "position_seconds": float(watch_row["position_seconds"] or 0.0),
            "duration_seconds": float(watch_row["duration_seconds"] or 0.0),
            "updated_at": watch_row["updated_at"],
        }
        if watch_row
        else {"saved": False, "position_seconds": 0.0, "duration_seconds": 0.0, "updated_at": None}
    )
    return payload


class WatchStateUpdate(BaseModel):
    saved: bool | None = None
    position_seconds: float | None = Field(default=None, ge=0.0)
    duration_seconds: float | None = Field(default=None, ge=0.0)


@app.put("/api/films/{film_id}/watch-state")
async def update_film_watch_state(film_id: str, body: WatchStateUpdate, request: Request) -> dict[str, Any]:
    fid = film_id.strip().upper()
    user = request.state.user
    now_iso = utc_now_iso()
    async with get_db() as db:
        film = await (await db.execute("SELECT 1 FROM kb_films WHERE upper(film_id) = ?", (fid,))).fetchone()
        if film is None:
            raise HTTPException(404, detail="Film not found")
        cur = await (
            await db.execute(
                "SELECT saved, position_seconds, duration_seconds FROM viewer_watch_state WHERE user_id = ? AND film_id = ?",
                (user["id"], fid),
            )
        ).fetchone()
        new_saved = int(body.saved) if body.saved is not None else (int(cur["saved"]) if cur else 0)
        new_pos = float(body.position_seconds) if body.position_seconds is not None else (float(cur["position_seconds"]) if cur else 0.0)
        new_dur = float(body.duration_seconds) if body.duration_seconds is not None else (float(cur["duration_seconds"]) if cur else 0.0)
        await db.execute(
            """
            INSERT INTO viewer_watch_state (user_id, film_id, saved, position_seconds, duration_seconds, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, film_id) DO UPDATE SET
                saved = excluded.saved,
                position_seconds = excluded.position_seconds,
                duration_seconds = excluded.duration_seconds,
                updated_at = excluded.updated_at
            """,
            (user["id"], fid, new_saved, new_pos, new_dur, now_iso),
        )
        await db.commit()
    return {
        "film_id": fid,
        "saved": bool(new_saved),
        "position_seconds": new_pos,
        "duration_seconds": new_dur,
        "updated_at": now_iso,
    }


class FilmComment(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    request_id: UUID
    parent_id: str | None = None
    is_spoiler: bool = False


class FilmCommentEdit(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    is_spoiler: bool | None = None


class AbsaReprocessRequest(BaseModel):
    film_id: str | None = None
    only_pending: bool = False
    allow_llm: bool | None = None


class AbsaOpinionInput(BaseModel):
    aspect: str
    sentiment: str
    evidence: str
    start: int | None = None
    end: int | None = None


class AbsaCorrectionRequest(BaseModel):
    content_version: int = Field(ge=1)
    label_updated_at: str = Field(min_length=1)
    status: Literal["labeled", "uncertain"] = "labeled"
    intents: list[str] = Field(default_factory=list)
    opinions: list[AbsaOpinionInput] = Field(default_factory=list)


class ResolveReportRequest(BaseModel):
    action: Literal["mark_spoiler", "remove", "dismiss"]
    reason: str = Field(default="", max_length=240)


async def require_public_comment(db, film_id: str, comment_id: str):
    row = await (await db.execute("""
        SELECT m.message_id FROM messages m JOIN users u ON m.user_id = 'WEB_' || u.id
        WHERE m.message_id = ? AND m.channel = 'film_community'
          AND m.conversation_id = 'community:' || ? || ':' || u.id
          AND COALESCE(m.moderation_status, 'visible') != 'removed'
    """, (comment_id, film_id))).fetchone()
    if row is None:
        raise HTTPException(404, detail="Comment not found")


class FilmReport(BaseModel):
    reason: Literal["spoiler", "spam", "abuse", "other"]


@app.post("/api/films/{film_id}/comments/{comment_id}/report")
async def report_film_comment(film_id: str, comment_id: str, body: FilmReport, request: Request):
    async with get_db() as db:
        await require_public_comment(db, film_id, comment_id)
        await db.execute("""
            INSERT INTO film_comment_reports (message_id, reporter_id, reason, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(message_id, reporter_id) DO NOTHING
        """, (comment_id, request.state.user["id"], body.reason, utc_now_iso()))
        await db.commit()
    return {"status": "received"}


@app.get("/api/moderation/reports")
async def list_moderation_reports(
    request: Request,
    status: Literal["pending", "resolved", "dismissed", "all"] = Query(default="pending"),
) -> dict[str, Any]:
    user = request.state.user
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator access required")
    where_clause = "" if status == "all" else "WHERE r.status = ?"
    params: tuple[Any, ...] = () if status == "all" else (status,)
    async with get_db() as db:
        rows = await (
            await db.execute(
                f"""
                SELECT
                    m.message_id,
                    m.raw_text,
                    m.created_at AS comment_created_at,
                    COALESCE(m.is_spoiler, 0) AS is_spoiler,
                    COALESCE(m.moderation_status, 'visible') AS moderation_status,
                    m.moderation_reason,
                    m.moderated_by,
                    m.moderated_at,
                    COALESCE(json_extract(m.metadata_json, '$.film_id'), '') AS film_id,
                    COALESCE(f.title, '') AS film_title,
                    u.username AS author,
                    COUNT(*) AS report_count,
                    GROUP_CONCAT(r.reason, ',') AS reasons_csv,
                    MAX(r.created_at) AS latest_reported_at,
                    MAX(r.status) AS report_status,
                    MAX(r.resolution) AS resolution,
                    MAX(r.reviewed_by) AS reviewed_by,
                    MAX(r.reviewed_at) AS reviewed_at
                FROM film_comment_reports r
                JOIN messages m ON m.message_id = r.message_id
                LEFT JOIN users u ON m.user_id = 'WEB_' || u.id
                LEFT JOIN kb_films f ON upper(f.film_id) = upper(COALESCE(json_extract(m.metadata_json, '$.film_id'), ''))
                {where_clause}
                GROUP BY m.message_id
                ORDER BY latest_reported_at DESC
                LIMIT 100
                """,
                params,
            )
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        reasons_raw = str(item.pop("reasons_csv", "") or "")
        item["reasons"] = sorted({tok.strip() for tok in reasons_raw.split(",") if tok.strip()})
        item["is_spoiler"] = bool(item.get("is_spoiler"))
        items.append(item)
    return {"items": items, "total": len(items)}


@app.post("/api/moderation/reports/{comment_id}/resolve")
async def resolve_moderation_report(comment_id: str, body: ResolveReportRequest, request: Request) -> dict[str, Any]:
    user = request.state.user
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator access required")
    now_iso = utc_now_iso()
    actor = str(user.get("username") or "operator")
    async with get_db() as db:
        msg = await (
            await db.execute(
                "SELECT message_id, content_version, json_extract(metadata_json, '$.film_id') AS film_id "
                "FROM messages WHERE message_id = ?",
                (comment_id,),
            )
        ).fetchone()
        if msg is None:
            raise HTTPException(404, detail="Comment not found")
        if body.action == "mark_spoiler":
            await db.execute(
                """
                UPDATE messages
                SET is_spoiler = 1, moderation_status = 'hidden_spoiler',
                    moderation_reason = ?, moderated_by = ?, moderated_at = ?, updated_at = ?
                WHERE message_id = ?
                """,
                (body.reason or "spoiler_marked", actor, now_iso, now_iso, comment_id),
            )
            await db.execute(
                "UPDATE comment_public_replies SET status = 'hidden', updated_at = ? WHERE message_id = ?",
                (now_iso, comment_id),
            )
            report_status = "resolved"
        elif body.action == "remove":
            new_ver = int(msg["content_version"] or 1) + 1
            await db.execute(
                """
                UPDATE messages
                SET moderation_status = 'removed', moderation_reason = ?,
                    moderated_by = ?, moderated_at = ?, content_version = ?, updated_at = ?
                WHERE message_id = ?
                """,
                (body.reason or "policy_violation", actor, now_iso, new_ver, now_iso, comment_id),
            )
            await db.execute(
                "UPDATE comment_public_replies SET status = 'hidden', updated_at = ? WHERE message_id = ?",
                (now_iso, comment_id),
            )
            await db.execute(
                """
                UPDATE comment_sentiment_analyses
                SET status = 'skipped', routing = 'moderated_removed', content_version = ?, updated_at = ?
                WHERE message_id = ?
                """,
                (new_ver, now_iso, comment_id),
            )
            report_status = "resolved"
        else:
            report_status = "dismissed"

        await db.execute(
            """
            UPDATE film_comment_reports
            SET status = ?, resolution = ?, reviewed_by = ?, reviewed_at = ?
            WHERE message_id = ?
            """,
            (report_status, body.action, actor, now_iso, comment_id),
        )
        if msg["film_id"] and body.action != "dismiss":
            await update_playback_alert(db, str(msg["film_id"]), now_iso)
        await db.commit()

    payload = {
        "message_id": comment_id,
        "action": body.action,
        "status": report_status,
        "reviewed_by": actor,
        "reviewed_at": now_iso,
    }
    await manager.broadcast({"type": "moderation_updated", "data": payload})
    return payload


@app.get("/api/films/{film_id}/comments")
async def film_comments(
    film_id: str,
    response: Response,
    before_rowid: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict[str, Any]]:
    params: list[Any] = [film_id]
    before_sql = ""
    if before_rowid is not None:
        before_sql = "AND m.rowid < ?"
        params.append(before_rowid)
    params.append(limit + 1)
    async with get_db() as db:
        rows = await (await db.execute(f"""
            SELECT m.rowid AS row_seq,
                   m.message_id AS id,
                   m.raw_text AS text,
                   u.username AS author,
                   u.id AS author_id,
                   json_extract(m.metadata_json, '$.community_parent_id') AS parent_id,
                   m.content_version AS content_version,
                   m.created_at AS created_at,
                   COALESCE(m.is_spoiler, 0) AS is_spoiler,
                   COALESCE(m.moderation_status, 'visible') AS moderation_status,
                   CASE
                       WHEN COALESCE(m.moderation_status, 'visible') = 'visible'
                            AND COALESCE(m.is_spoiler, 0) = 0
                            AND r.status IN ('published', 'handoff')
                       THEN r.reply_text
                       ELSE NULL
                   END AS reply,
                   COALESCE(r.status, 'skipped') AS public_ai_status,
                   COALESCE(r.needs_private_support, 0) AS needs_private_support
            FROM messages m
            JOIN users u ON m.user_id = 'WEB_' || u.id
            LEFT JOIN comment_public_replies r ON r.message_id = m.message_id AND r.content_version = m.content_version
            WHERE m.channel = 'film_community'
              AND m.conversation_id = 'community:' || ? || ':' || u.id
              AND COALESCE(m.moderation_status, 'visible') != 'removed'
              {before_sql}
            ORDER BY m.rowid DESC LIMIT ?
        """, tuple(params))).fetchall()
    has_more = len(rows) > limit
    trimmed = list(reversed(rows[:limit]))
    if trimmed:
        response.headers["X-Oldest-Rowid"] = str(trimmed[0]["row_seq"])
    response.headers["X-Has-More"] = "true" if has_more else "false"
    out = []
    for r in trimmed:
        item = dict(r)
        item["is_spoiler"] = bool(item.get("is_spoiler"))
        item["needs_private_support"] = bool(item.get("needs_private_support"))
        out.append(item)
    return out


async def _evaluate_and_save_public_reply(
    *,
    message_id: str,
    film_id: str,
    content_version: int,
    text: str,
    is_spoiler: bool,
    result: dict[str, Any],
) -> dict[str, Any]:
    decision = _decide_public_film_reply(text=text, result=result, is_spoiler=is_spoiler)
    now_iso = utc_now_iso()
    async with get_db() as db:
        row = await (
            await db.execute(
                "SELECT content_version, COALESCE(moderation_status, 'visible') AS moderation_status FROM messages WHERE message_id = ?",
                (message_id,),
            )
        ).fetchone()
        if row is not None and row["moderation_status"] == "visible" and int(row["content_version"] or 1) == int(content_version):
            await db.execute(
                """
                INSERT INTO comment_public_replies (
                    message_id, film_id, content_version, status, reply_text,
                    rag_sources_json, needs_private_support, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    film_id = excluded.film_id,
                    content_version = excluded.content_version,
                    status = excluded.status,
                    reply_text = excluded.reply_text,
                    rag_sources_json = excluded.rag_sources_json,
                    needs_private_support = excluded.needs_private_support,
                    updated_at = excluded.updated_at
                WHERE excluded.content_version >= comment_public_replies.content_version
                """,
                (
                    message_id,
                    film_id,
                    int(content_version),
                    decision["status"],
                    decision["reply_text"],
                    json.dumps(decision["rag_sources"], ensure_ascii=False),
                    int(bool(decision["needs_private_support"])),
                    now_iso,
                ),
            )
            await db.commit()
    return decision


async def queue_community_reply(
    db, *, message_id: str, film_id: str, version: int, text: str,
    parent_id: str | None, parent_text: str, created_at: str,
) -> None:
    now = utc_now_iso()
    await db.execute(
        """
        INSERT INTO comment_public_replies(message_id, film_id, content_version, status, updated_at)
        VALUES (?, ?, ?, 'pending', ?)
        ON CONFLICT(message_id) DO UPDATE SET content_version=excluded.content_version, status='pending',
            reply_text='', rag_sources_json='[]', needs_private_support=0, updated_at=excluded.updated_at
        WHERE excluded.content_version > comment_public_replies.content_version
        """, (message_id, film_id, version, now),
    )
    await upsert_comment_sentiment_analysis(
        db, message_id=message_id, source="film_community", film_id=film_id, content_version=version,
        analysis_version="pending", parent_id=parent_id, parent_text=parent_text, status="pending",
        routing="queued", intents=[], opinions=[], has_film_praise=False, has_overall_praise=False,
        has_playback_issue=False, confidence=0, latency_ms=0, created_at=created_at, updated_at=now,
    )
    await enqueue_absa_job(
        db, message_id=message_id, source="film_community", film_id=film_id, text=text,
        parent_id=parent_id, parent_text=parent_text, content_version=version, created_at=created_at,
    )


async def analyze_queued_public_reply(
    db_path: Path, job: dict[str, Any], analysis: dict[str, Any],
) -> dict[str, Any] | None:
    if job["source"] != "film_community":
        return None
    async with get_db(db_path) as db:
        row = await (await db.execute(
            """
            SELECT m.conversation_id, m.user_id, m.is_spoiler, m.moderation_status,
                   COALESCE(m.updated_at, m.created_at) AS question_time,
                   p.raw_text AS parent_text, p.created_at AS parent_time
            FROM messages m JOIN comment_public_replies r
              ON r.message_id=m.message_id AND r.content_version=m.content_version AND r.status='pending'
            LEFT JOIN messages p ON p.message_id=? AND p.moderation_status='visible' AND p.is_spoiler=0
            WHERE m.message_id=? AND m.content_version=? AND m.moderation_status='visible'
            """, (job["parent_id"], job["message_id"], job["content_version"]),
        )).fetchone()
    if row is None:
        return None
    route = community_response_route(job["text"], analysis, is_spoiler=bool(row["is_spoiler"]))
    decision = {"status": "skipped", "reply_text": "", "rag_sources": [], "needs_private_support": False}
    if route == "handoff":
        decision.update(status="handoff", reply_text="Bạn vui lòng mở Hỗ trợ riêng để nhân viên kiểm tra nhé.",
                        needs_private_support=True)
    if route != "lookup":
        return {**decision, "reason": route}

    film = job["film_id"]
    text = str(job["text"])
    plain = strip_accents(text)
    parent = row["parent_text"]
    if (re.search(r"\btap (do|nay|sau|tiep theo)\b", plain)
            and not re.search(r"\btap\s+\d+", plain)
            and not re.search(r"\btap\s+\d+", strip_accents(parent or ""))):
        return {**decision, "status": "published", "reply_text": "Bạn đang hỏi về tập mấy vậy?",
                "reason": "clarify_episode"}
    history = [{
        "message_id": job["parent_id"], "created_at": row["parent_time"], "film_id": film, "content": parent,
    }] if parent else None
    now = row["question_time"]
    revision_id = f"{job['message_id']}:{job['content_version']}"
    envelope = {
        "type": "event", "event_id": revision_id, "run_id": "community",
        "business_event_id": revision_id, "event_time": now,
        "payload": {
            "message_id": revision_id, "conversation_id": revision_id, "social_user_id": row["user_id"],
            "platform": "film_community", "film_id": film,
            "parent_message_id": job["parent_id"] if parent else None, "conversation_history": history,
            "content": text, "created_at": now, "pipeline_stage": "ANALYZED_ONLY",
        },
    }
    def lookup_response():
        return _get_fallback_engine().process_envelope(envelope)

    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(lookup_response), timeout=20,
        )
    except Exception:
        LOG.exception("Community lookup failed for comment %s", job["message_id"])
        return {**decision, "reason": "lookup_failed"}
    decision = _decide_public_film_reply(text=text, result=result, is_spoiler=False)
    if decision["status"] == "published" and result["action"] == "reply" and not decision["rag_sources"]:
        if result.get("intent") != "clarification":
            return {"status": "skipped", "reply_text": "", "rag_sources": [],
                    "needs_private_support": False, "reason": "no_verified_source"}
    return {**decision, "reason": result.get("escalation_reason") or route}


async def save_queued_public_reply(db, job, analysis, decision, updated_at: str) -> None:
    message_id, version = job["message_id"], job["content_version"]
    cursor = await db.execute(
        """
        UPDATE comment_public_replies SET status=?, reply_text=?, rag_sources_json=?,
            needs_private_support=?, updated_at=?
        WHERE message_id=? AND content_version=? AND status='pending'
          AND EXISTS (SELECT 1 FROM messages m WHERE m.message_id=?
                      AND m.content_version=? AND m.moderation_status='visible')
        """, (decision["status"], decision["reply_text"], json.dumps(decision["rag_sources"]),
              int(decision["needs_private_support"]), updated_at, message_id, version, message_id, version),
    )
    if cursor.rowcount != 1:
        return
    trace = {"reason": decision["reason"], "model": analysis["model_version"],
             "routing": analysis["routing"], "intents": analysis["intents"],
             "sources": decision["rag_sources"], "content_version": version, "updated_at": updated_at}
    await db.execute(
        "UPDATE messages SET metadata_json=json_set(metadata_json,'$.public_reply_trace',json(?)) WHERE message_id=?",
        (json.dumps(trace, ensure_ascii=False), message_id),
    )
    await db.execute(
        """
        INSERT INTO ai_results(message_id,action,intent,sentiment,confidence,reply_text,rag_sources,
                               guardrail_passed,latency_ms,created_at)
        VALUES (?,?,?,'neutral',0,?,?,?, ?,?)
        ON CONFLICT(message_id) DO UPDATE SET action=excluded.action,intent=excluded.intent,
            reply_text=excluded.reply_text,rag_sources=excluded.rag_sources,
            guardrail_passed=excluded.guardrail_passed,latency_ms=excluded.latency_ms,created_at=excluded.created_at
        """, (message_id, {"published": "reply", "handoff": "escalate"}.get(decision["status"], "ignore"),
              next(iter(analysis["intents"]), "other"), decision["reply_text"], json.dumps(decision["rag_sources"]),
              int(decision["status"] == "published"), int(analysis["latency_ms"]), updated_at),
    )


@app.patch("/api/films/{film_id}/comments/{comment_id}")
async def edit_film_comment(film_id: str, comment_id: str, body: FilmCommentEdit, request: Request) -> dict[str, Any]:
    cleaned = body.text.strip()
    if not cleaned:
        raise HTTPException(422, detail="Comment must contain text")
    user = request.state.user
    now_iso = utc_now_iso()
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        row = await (await db.execute("""
            SELECT m.message_id, m.user_id, m.content_version, m.created_at, m.conversation_id,
                   COALESCE(m.is_spoiler, 0) AS is_spoiler,
                   COALESCE(m.moderation_status, 'visible') AS moderation_status,
                   json_extract(m.metadata_json, '$.community_parent_id') AS parent_id
            FROM messages m
            WHERE m.message_id = ? AND m.channel = 'film_community'
              AND m.conversation_id = 'community:' || ? || ':' || ?
              AND COALESCE(m.moderation_status, 'visible') != 'removed'
        """, (comment_id, film_id, user["id"]))).fetchone()
        if row is None:
            raise HTTPException(404, detail="Comment not found or not owned by user")
        new_version = int(row["content_version"] or 1) + 1
        new_spoiler = bool(body.is_spoiler) if body.is_spoiler is not None else bool(row["is_spoiler"])
        parent_id = row["parent_id"]
        parent_text = ""
        if parent_id:
            p_row = await (await db.execute("SELECT raw_text FROM messages WHERE message_id = ?", (parent_id,))).fetchone()
            if p_row:
                parent_text = str(p_row["raw_text"] or "")
        await db.execute(
            "UPDATE messages SET raw_text = ?, is_spoiler = ?, content_version = ?, updated_at = ? WHERE message_id = ?",
            (cleaned, int(new_spoiler), new_version, now_iso, comment_id),
        )
        if _community_worker_replies(film_id):
            await queue_community_reply(
                db, message_id=comment_id, film_id=film_id, version=new_version, text=cleaned,
                parent_id=parent_id, parent_text=parent_text, created_at=row["created_at"] or now_iso,
            )
            await db.commit()
            _wake_absa_worker()
            return {"id": comment_id, "text": cleaned, "is_spoiler": new_spoiler,
                    "content_version": new_version, "reply_text": None,
                    "public_ai_status": "pending", "needs_private_support": False}
        if _absa_shadow_allows(film_id):
            await upsert_comment_sentiment_analysis(
                db,
                message_id=comment_id,
                source="film_community",
                film_id=film_id,
                content_version=new_version,
                analysis_version="pending",
                parent_id=parent_id,
                parent_text=parent_text,
                status="pending",
                routing="queued",
                intents=[],
                opinions=[],
                has_film_praise=False,
                has_overall_praise=False,
                has_playback_issue=False,
                confidence=0.0,
                latency_ms=0,
                created_at=str(row["created_at"] or now_iso),
                updated_at=now_iso,
            )
            await enqueue_absa_job(
                db,
                message_id=comment_id,
                source="film_community",
                film_id=film_id,
                text=cleaned,
                parent_id=parent_id,
                parent_text=parent_text,
                content_version=new_version,
                created_at=str(row["created_at"] or now_iso),
            )
        await db.commit()

    # Re-evaluate public AI reply for edited text cleanly without failing the edit on AI outage
    reply_decision = {"status": "skipped", "reply_text": "", "needs_private_support": False}
    try:
        envelope = {
            "type": "event",
            "run_id": f"edit_{comment_id}_{new_version}",
            "event_id": f"EVT_{comment_id}_{new_version}",
            "business_event_id": comment_id,
            "event_time": now_iso,
            "payload": {
                "message_id": comment_id,
                "conversation_id": str(row["conversation_id"]),
                "social_user_id": str(row["user_id"]),
                "platform": "film_community",
                "film_id": film_id.upper(),
                "parent_message_id": parent_id,
                "pipeline_stage": "ANALYZED_ONLY",
                "content": cleaned,
                "created_at": now_iso,
            },
        }
        ai_res = await asyncio.to_thread(_get_fallback_engine().process_envelope, envelope)
        reply_decision = await _evaluate_and_save_public_reply(
            message_id=comment_id,
            film_id=film_id,
            content_version=new_version,
            text=cleaned,
            is_spoiler=new_spoiler,
            result=ai_res,
        )
    except Exception:
        LOG.warning("Public reply re-evaluation failed on edit for %s", comment_id, exc_info=True)

    if _absa_shadow_allows(film_id):
        _wake_absa_worker()
    return {
        "id": comment_id,
        "text": cleaned,
        "is_spoiler": new_spoiler,
        "content_version": new_version,
        "reply_text": reply_decision["reply_text"] if reply_decision["status"] in {"published", "handoff"} else None,
        "public_ai_status": reply_decision["status"],
        "needs_private_support": reply_decision["needs_private_support"],
    }


@app.delete("/api/films/{film_id}/comments/{comment_id}")
async def delete_film_comment(film_id: str, comment_id: str, request: Request) -> dict[str, Any]:
    user = request.state.user
    is_op = user.get("role") in {"operator", "admin"}
    now_iso = utc_now_iso()
    async with get_db() as db:
        row = await (
            await db.execute(
                """
                SELECT m.message_id, m.user_id, m.content_version
                FROM messages m
                JOIN users u ON m.user_id = 'WEB_' || u.id
                WHERE m.message_id = ? AND m.channel = 'film_community'
                  AND m.conversation_id = 'community:' || ? || ':' || u.id
                  AND COALESCE(m.moderation_status, 'visible') != 'removed'
                """,
                (comment_id, film_id),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(404, detail="Comment not found")
        if str(row["user_id"]) != f"WEB_{user['id']}" and not is_op:
            raise HTTPException(403, detail="Not permitted to delete this comment")
        new_ver = int(row["content_version"] or 1) + 1
        reason = "operator_removed" if is_op and str(row["user_id"]) != f"WEB_{user['id']}" else "author_deleted"
        await db.execute(
            """
            UPDATE messages
            SET moderation_status = 'removed', moderation_reason = ?,
                moderated_by = ?, moderated_at = ?, content_version = ?, updated_at = ?
            WHERE message_id = ?
            """,
            (reason, str(user.get("username") or ""), now_iso, new_ver, now_iso, comment_id),
        )
        await db.execute(
            "UPDATE comment_public_replies SET status = 'hidden', updated_at = ? WHERE message_id = ?",
            (now_iso, comment_id),
        )
        await db.execute(
            """
            UPDATE comment_sentiment_analyses
            SET status = 'skipped', routing = 'deleted', content_version = ?, updated_at = ?
            WHERE message_id = ?
            """,
            (new_ver, now_iso, comment_id),
        )
        await db.execute(
            """
            UPDATE film_comment_reports
            SET status = 'resolved', resolution = 'removed', reviewed_by = ?, reviewed_at = ?
            WHERE message_id = ? AND status = 'pending'
            """,
            (str(user.get("username") or ""), now_iso, comment_id),
        )
        await update_playback_alert(db, film_id, now_iso)
        await db.commit()
    return {"id": comment_id, "status": "removed"}


@app.get("/api/films/{film_id}/support")
async def film_support(film_id: str, request: Request) -> list[dict[str, Any]]:
    conversation = f"web:{request.state.user['id']}:{film_id}"
    async with get_db() as db:
        rows = await (await db.execute("""
            SELECT m.message_id AS id,
                   m.raw_text AS text,
                   a.reply_text AS reply,
                   e.status AS escalation_status,
                   e.human_reply,
                   e.reviewed_by,
                   e.reviewed_at
            FROM messages m
            JOIN ai_results a ON a.message_id = m.message_id
            LEFT JOIN escalations e ON e.message_id = m.message_id
            WHERE m.conversation_id = ? AND m.raw_text != ''
            ORDER BY a.id DESC LIMIT 100
        """, (conversation,))).fetchall()
    out = []
    for row in reversed(rows):
        d = dict(row)
        esc_status = d.get("escalation_status")
        has_human = esc_status in {"approved", "edited_sent"} and bool((d.get("human_reply") or "").strip())
        out.append({
            "id": d["id"],
            "text": d["text"],
            "reply": _sanitize_viewer_reply(d.get("reply") or "") or "Đã ghi nhận bình luận.",
            "escalation_status": esc_status,
            "human_reply": _sanitize_viewer_reply(d["human_reply"]) if has_human else None,
            "reviewed_by": d.get("reviewed_by") if has_human else None,
            "reviewed_at": d.get("reviewed_at") if has_human else None,
        })
    return out


@app.post("/api/films/{film_id}/comments")
async def send_film_comment(film_id: str, body: FilmComment, request: Request) -> dict[str, Any]:
    user = request.state.user
    key = f"community:{film_id}:{user['id']}:{body.request_id}"
    message_id = "WEB_" + hashlib.sha256(key.encode()).hexdigest()[:32]
    fingerprint = hashlib.sha256(json.dumps(
        [body.text.strip(), body.parent_id, body.is_spoiler], ensure_ascii=False,
    ).encode()).hexdigest()
    locks = getattr(request.app.state, "community_request_locks", None)
    if locks is None:
        from weakref import WeakValueDictionary
        locks = request.app.state.community_request_locks = WeakValueDictionary()
    lock = locks.get(message_id)
    if lock is None:
        lock = locks[message_id] = asyncio.Lock()
    async with lock:
        previous = await existing_community_request(message_id, fingerprint, body, user["username"])
        if previous is not None:
            return previous
        try:
            return await save_film_turn(film_id, body, request, public=True, request_hash=fingerprint)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            previous = await existing_community_request(message_id, fingerprint, body, user["username"])
            if previous is None:
                raise
            return previous


async def existing_community_request(
    message_id: str, fingerprint: str, body: FilmComment, author: str,
) -> dict[str, Any] | None:
    async with get_db() as db:
        row = await (await db.execute(
            """
            SELECT m.raw_text, m.content_version, m.is_spoiler, m.moderation_status, m.metadata_json,
                   r.status, r.reply_text, r.needs_private_support
            FROM messages m
            LEFT JOIN comment_public_replies r ON r.message_id=m.message_id AND r.content_version=m.content_version
            WHERE m.message_id=? AND m.channel='film_community'
            """, (message_id,),
        )).fetchone()
    if row is None:
        return None
    if row["moderation_status"] == "removed":
        raise HTTPException(410, "Comment removed")
    metadata = json.loads(row["metadata_json"] or "{}")
    original = metadata.get("community_request_hash")
    if original and not hmac.compare_digest(original, fingerprint):
        raise HTTPException(409, "Request ID already used for a different comment")
    if not original and row["content_version"] == 1 and (
        row["raw_text"] != body.text.strip() or metadata.get("community_parent_id") != body.parent_id
        or bool(row["is_spoiler"]) != body.is_spoiler
    ):
        raise HTTPException(409, "Request ID already used for a different comment")
    can_show = row["moderation_status"] == "visible" and not row["is_spoiler"]
    return {
        "id": message_id, "author": author, "text": row["raw_text"],
        "content_version": row["content_version"], "is_spoiler": bool(row["is_spoiler"]),
        "reply_text": row["reply_text"] if can_show and row["status"] in {"published", "handoff"} else None,
        "public_ai_status": (row["status"] or "skipped") if can_show else "skipped",
        "needs_private_support": can_show and bool(row["needs_private_support"]),
    }


@app.post("/api/films/{film_id}/support")
async def send_film_support(film_id: str, body: FilmComment, request: Request) -> dict[str, Any]:
    return await save_film_turn(film_id, body, request, public=False)


async def save_film_turn(
    film_id: str, body: FilmComment, request: Request, *, public: bool, request_hash: str | None = None,
) -> dict[str, Any]:
    async with get_db() as db:
        film = await (await db.execute("SELECT 1 FROM kb_films WHERE film_id = ?", (film_id,))).fetchone()
        if body.parent_id is not None:
            if not public:
                raise HTTPException(422, detail="Replies belong to public discussions")
            await require_public_comment(db, film_id, body.parent_id)
    if film is None:
        raise HTTPException(404, detail="Film not found")
    if not body.text.strip():
        raise HTTPException(422, detail="Comment must contain text")
    user = request.state.user
    conversation = f"community:{film_id}:{user['id']}" if public else f"web:{user['id']}:{film_id}"
    if public and _community_worker_replies(film_id):
        return await create_queued_community_comment(film_id, body, user, conversation, request_hash)
    try:
        result = await run_demo_query(DemoQueryRequest(
            question=body.text, film_id=film_id, question_time=utc_now_iso(),
            conversation_id=conversation, platform="film_community" if public else "film_support",
        ), request_id=body.request_id, viewer_id=f"WEB_{request.state.user['id']}", community_parent_id=body.parent_id,
            community_request_hash=request_hash, community_spoiler=body.is_spoiler)
    except HTTPException:
        raise
    except Exception:
        LOG.warning("Engine failure during save_film_turn, falling back to direct comment persistence", exc_info=True)
        conv_key = f"{conversation}:{body.request_id}"
        msg_id = f"WEB_{hashlib.sha256(conv_key.encode()).hexdigest()[:32]}"
        now_iso = utc_now_iso()
        saved = await ingest_event(
            MockEventPayload(
                message_id=msg_id,
                conversation_id=conversation,
                user_id=f"WEB_{user['id']}",
                channel="film_community" if public else "film_support",
                text=body.text.strip(),
                timestamp=now_iso,
                action="ignore" if public else "escalate",
                intent="general_inquiry",
                sentiment="neutral",
                confidence=0.0,
                reply_text="",
                rag_sources=[],
                guardrail_passed=True,
                latency_ms=0,
                escalation_reason=None if public else "engine_unavailable",
                metadata={"film_id": film_id.upper(), "community_parent_id": body.parent_id, "created_at": now_iso,
                          "community_request_hash": request_hash, "community_spoiler": body.is_spoiler},
            ),
            infer_delivery=False,
        )
        assert saved is not None
        result = saved

    if public:
        msg_id = result["message_id"]
        if body.is_spoiler and not request_hash:
            async with get_db() as db:
                await db.execute("UPDATE messages SET is_spoiler = 1 WHERE message_id = ? AND content_version = 1", (msg_id,))
                await db.commit()

        async with get_db() as db:
            msg_row = await (
                await db.execute("SELECT content_version, created_at FROM messages WHERE message_id = ?", (msg_id,))
            ).fetchone()
            c_ver = int(msg_row["content_version"] or 1) if msg_row else 1
            m_created = str(msg_row["created_at"] or utc_now_iso()) if msg_row else utc_now_iso()

        if c_ver != 1 and request_hash:
            return await existing_community_request(msg_id, request_hash, body, user["username"])
        reply_decision = await _evaluate_and_save_public_reply(
            message_id=msg_id,
            film_id=film_id,
            content_version=c_ver,
            text=body.text.strip(),
            is_spoiler=body.is_spoiler,
            result=result,
        )

        if _absa_shadow_allows(film_id):
            async with get_db() as db:
                existing = await (
                    await db.execute(
                        "SELECT content_version, status FROM comment_sentiment_analyses WHERE message_id = ?",
                        (msg_id,),
                    )
                ).fetchone()
                parent_text = ""
                if body.parent_id:
                    p_row = await (
                        await db.execute("SELECT raw_text FROM messages WHERE message_id = ?", (body.parent_id,))
                    ).fetchone()
                    if p_row:
                        parent_text = str(p_row["raw_text"] or "")
                should_schedule = existing is None or int(existing["content_version"] or 0) < c_ver or existing["status"] == "pending"
                if existing is None:
                    await upsert_comment_sentiment_analysis(
                        db,
                        message_id=msg_id,
                        source="film_community",
                        film_id=film_id,
                        content_version=c_ver,
                        analysis_version="pending",
                        parent_id=body.parent_id,
                        parent_text=parent_text,
                        status="pending",
                        routing="queued",
                        intents=[],
                        opinions=[],
                        has_film_praise=False,
                        has_overall_praise=False,
                        has_playback_issue=False,
                        confidence=0.0,
                        latency_ms=0,
                        created_at=m_created,
                        updated_at=m_created,
                    )
                if should_schedule:
                    await enqueue_absa_job(
                        db,
                        message_id=msg_id,
                        source="film_community",
                        film_id=film_id,
                        text=body.text.strip(),
                        parent_id=body.parent_id,
                        parent_text=parent_text,
                        content_version=c_ver,
                        created_at=m_created,
                    )
                if existing is None or should_schedule:
                    await db.commit()
            if should_schedule:
                _wake_absa_worker()
        if request_hash:
            return await existing_community_request(msg_id, request_hash, body, user["username"])
        return {
            "id": msg_id,
            "author": user["username"],
            "text": body.text.strip(),
            "content_version": c_ver,
            "is_spoiler": bool(body.is_spoiler),
            "reply_text": reply_decision["reply_text"] if reply_decision["status"] in {"published", "handoff"} else None,
            "public_ai_status": reply_decision["status"],
            "needs_private_support": reply_decision["needs_private_support"],
        }
    return {"id": result["message_id"], "reply_text": _sanitize_viewer_reply(result["reply_text"] or "") or "Đã ghi nhận bình luận."}


async def create_queued_community_comment(film_id, body, user, conversation, request_hash):
    key = f"{conversation}:{body.request_id}"
    message_id = "WEB_" + hashlib.sha256(key.encode()).hexdigest()[:32]
    now = utc_now_iso()
    metadata = {"film_id": film_id, "community_request_hash": request_hash,
                "community_parent_id": body.parent_id, "created_at": now}
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        parent_text = ""
        if body.parent_id:
            await require_public_comment(db, film_id, body.parent_id)
            row = await (await db.execute("SELECT raw_text FROM messages WHERE message_id=? AND is_spoiler=0 "
                                          "AND moderation_status='visible'", (body.parent_id,))).fetchone()
            parent_text = str(row["raw_text"] or "") if row else ""
        cursor = await db.execute(
            """
            INSERT INTO messages(message_id,conversation_id,user_id,channel,raw_text,metadata_json,created_at,is_spoiler)
            VALUES (?,?,?,'film_community',?,?,?,?) ON CONFLICT(message_id) DO NOTHING
            """, (message_id, conversation, f"WEB_{user['id']}", body.text.strip(),
                  json.dumps(metadata), now, int(body.is_spoiler)),
        )
        if cursor.rowcount != 1:
            raise HTTPException(409, "Community request already recorded")
        await queue_community_reply(
            db, message_id=message_id, film_id=film_id, version=1, text=body.text.strip(),
            parent_id=body.parent_id, parent_text=parent_text, created_at=now,
        )
        await db.commit()
    _wake_absa_worker()
    return await existing_community_request(message_id, request_hash, body, user["username"])


@app.get("/api/films/{film_id}/absa")
async def get_film_absa_summary(film_id: str) -> dict[str, Any]:
    """Return aggregated public ABSA sentiment breakdown for a single film."""
    fid = film_id.strip().upper()
    async with get_db() as db:
        rows = await (
            await db.execute(
                f"""{PUBLIC_ABSA_SELECT} {PUBLIC_ABSA_FROM}
                WHERE {PUBLIC_ABSA_WHERE} AND upper(s.film_id) = ?
                ORDER BY s.created_at DESC, s.message_id
                """,
                (fid,),
            )
        ).fetchall()
    summary = aggregate_absa_rows([dict(r) for r in rows])
    return {"film_id": fid, **summary}


@app.post("/api/analytics/absa/flush")
async def flush_absa_background_jobs(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, int]:
    """Wait for queued public-comment ABSA jobs to persist before reading updated metrics."""
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator permission required")
    flushed = await flush_sentiment_jobs()
    return {"flushed": flushed}


@app.post("/api/analytics/absa/reprocess")
async def reprocess_absa_comments(
    body: AbsaReprocessRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Re-run public film comments through ABSA v2 (operator/admin backfill or shadow rollout)."""
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator permission required")
    target_film = body.film_id.strip().upper() if body.film_id else None
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT m.message_id, m.raw_text, m.content_version, m.created_at,
                       upper(json_extract(m.metadata_json, '$.film_id')) AS film_id,
                       json_extract(m.metadata_json, '$.community_parent_id') AS parent_id,
                       s.status AS existing_status
                FROM messages m
                LEFT JOIN comment_sentiment_analyses s ON s.message_id = m.message_id
                WHERE m.channel = 'film_community' AND m.raw_text != ''
                  AND (? IS NULL OR upper(json_extract(m.metadata_json, '$.film_id')) = ?)
                  AND (? = 0 OR s.status IS NULL OR s.status IN ('pending', 'uncertain'))
                ORDER BY m.rowid ASC
                """,
                (target_film, target_film, int(body.only_pending)),
            )
        ).fetchall()
        parent_ids = {str(r["parent_id"]) for r in rows if r["parent_id"]}
        parent_map: dict[str, str] = {}
        if parent_ids:
            placeholders = ",".join("?" for _ in parent_ids)
            p_rows = await (
                await db.execute(
                    f"SELECT message_id, raw_text FROM messages WHERE message_id IN ({placeholders})",
                    tuple(parent_ids),
                )
            ).fetchall()
            parent_map = {str(pr["message_id"]): str(pr["raw_text"] or "") for pr in p_rows}

        for r in rows:
            await enqueue_absa_job(
                db,
                message_id=str(r["message_id"]),
                source="film_community",
                film_id=str(r["film_id"] or "") or None,
                text=str(r["raw_text"]),
                parent_id=r["parent_id"],
                parent_text=parent_map.get(str(r["parent_id"]), "") if r["parent_id"] else "",
                content_version=int(r["content_version"] or 1),
                created_at=str(r["created_at"]),
                allow_llm=body.allow_llm,
            )
        await db.commit()

    processed = len(rows)
    if processed:
        await flush_sentiment_jobs()
    return {"processed": processed, "film_id": target_film}


@app.get("/api/analytics/absa/review-queue")
async def get_absa_review_queue(
    include_reviewed: bool = False,
    film_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    start_date: str | None = None,
    end_date: str | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """List escalated, uncertain, or low-confidence ABSA items for human review & active learning."""
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator permission required")
    target_film = film_id.strip().upper() if film_id else None
    matching = """
        FROM comment_sentiment_analyses s
        JOIN messages m ON m.message_id = s.message_id
        WHERE s.source NOT IN ('film_support', 'human_support_reply')
          AND s.status IN ('labeled', 'uncertain')
          AND m.moderation_status != 'removed'
          AND s.content_version = m.content_version
          AND (? IS NULL OR upper(coalesce(s.film_id, '')) = ?)
          AND (? = 1 OR s.human_verified = 0)
          AND (
              s.human_verified = 1 OR s.status = 'uncertain'
              OR s.routing IN ('escalated_selective', 'escalated_routellm', 'local_after_llm_fallback')
              OR s.confidence < 0.72
              OR json_extract(s.local_pred_json, '$.random_audit') = 1
          )
          AND (? IS NULL OR julianday(s.created_at) >= julianday(?))
          AND (? IS NULL OR julianday(s.created_at) <= julianday(?))
    """
    params = (target_film, target_film, int(include_reviewed), start_date, start_date, end_date, end_date)
    async with get_db() as db:
        await db.execute("BEGIN")
        count = await (await db.execute(f"SELECT COUNT(*) {matching}", params)).fetchone()
        rows = await (
            await db.execute(
                f"""
                SELECT s.message_id, s.source, s.film_id, s.content_version, s.analysis_version,
                       s.status, s.routing, s.intents_json, s.opinions_json, s.confidence,
                       s.human_verified, s.reviewed_by, s.reviewed_at, s.parent_text,
                       s.created_at, s.updated_at, m.raw_text AS text,
                       json_extract(s.local_pred_json, '$.random_audit') AS random_audit,
                       json_extract(m.metadata_json, '$.public_reply_trace') AS public_reply_trace
                {matching}
                ORDER BY s.human_verified ASC, (s.status != 'uncertain') ASC,
                         s.confidence ASC, s.updated_at DESC, s.message_id ASC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            )
        ).fetchall()
        job_counts_rows = await (
            await db.execute("SELECT status, COUNT(*) AS cnt FROM absa_jobs GROUP BY status")
        ).fetchall()
    queue_stats = {str(r["status"]): int(r["cnt"]) for r in job_counts_rows}
    items = [
        {
            "message_id": r["message_id"],
            "source": r["source"],
            "film_id": r["film_id"],
            "text": r["text"],
            "public_reply_trace": json.loads(r["public_reply_trace"] or "null"),
            "parent_text": r["parent_text"] or "",
            "content_version": int(r["content_version"] or 1),
            "analysis_version": r["analysis_version"],
            "status": r["status"],
            "routing": r["routing"],
            "intents": json.loads(r["intents_json"] or "[]"),
            "opinions": json.loads(r["opinions_json"] or "[]"),
            "confidence": float(r["confidence"] or 0.0),
            "human_verified": bool(r["human_verified"]),
            "random_audit": bool(r["random_audit"]),
            "reviewed_by": r["reviewed_by"],
            "reviewed_at": r["reviewed_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
    return {"items": items, "count": int(count[0]), "offset": offset, "limit": limit, "queue_stats": queue_stats}


@app.get("/api/analytics/absa/comments")
async def get_absa_labeled_comments(
    film_id: str | None = None,
    q: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    status: Literal["pending", "labeled", "uncertain", "failed"] | None = None,
    newest_first: bool = False,
    limit: int = Query(default=40, ge=1, le=200),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """List all recent public comments with their assigned ABSA labels, triplets, intents, and routing."""
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator permission required")
    target_film = film_id.strip().upper() if film_id else None
    needle = f"%{q.strip()}%" if (q and q.strip()) else None
    sort_order = "created_at DESC, message_id DESC" if newest_first else "updated_at DESC, created_at DESC, message_id DESC"
    async with get_db() as db:
        rows = await (
            await db.execute(
                f"""
                WITH eligible AS (
                SELECT s.message_id, s.source, s.film_id, COALESCE(f.title, '') AS film_title,
                       s.content_version, s.analysis_version,
                       CASE WHEN s.status='pending' AND j.status='failed' THEN 'failed' ELSE s.status END AS status,
                       s.routing,
                       s.intents_json, s.opinions_json, s.has_film_praise, s.has_overall_praise,
                       s.has_playback_issue, s.confidence, s.latency_ms,
                       s.human_verified, s.reviewed_by, s.reviewed_at, s.parent_text,
                       s.created_at, s.updated_at, m.raw_text AS text,
                       json_extract(m.metadata_json, '$.public_reply_trace') AS public_reply_trace
                FROM comment_sentiment_analyses s
                JOIN messages m ON m.message_id = s.message_id
                LEFT JOIN absa_jobs j ON j.message_id=s.message_id AND j.content_version=s.content_version
                LEFT JOIN kb_films f ON upper(f.film_id) = upper(coalesce(s.film_id, ''))
                WHERE s.source NOT IN ('film_support', 'human_support_reply')
                  AND s.status != 'skipped'
                  AND s.content_version = m.content_version
                  AND COALESCE(m.moderation_status, 'visible') != 'removed'
                  AND (? IS NULL OR upper(coalesce(s.film_id, '')) = ?)
                  AND m.channel != 'film_support'
                  AND (? IS NULL OR julianday(s.created_at) >= julianday(?))
                  AND (? IS NULL OR julianday(s.created_at) <= julianday(?))
                  AND (? IS NULL OR m.raw_text LIKE ? OR coalesce(f.title, '') LIKE ?
                       OR s.film_id LIKE ? OR s.message_id LIKE ?)
                )
                SELECT * FROM eligible WHERE (? IS NULL OR status = ?)
                ORDER BY {sort_order}
                LIMIT ?
                """,
                (target_film, target_film, start_date, start_date, end_date, end_date,
                 needle, needle, needle, needle, needle, status, status, limit),
            )
        ).fetchall()
    items = [
        {
            "message_id": r["message_id"],
            "source": r["source"],
            "film_id": r["film_id"],
            "film_title": r["film_title"] or r["film_id"] or "",
            "text": r["text"],
            "parent_text": r["parent_text"] or "",
            "public_reply_trace": json.loads(r["public_reply_trace"] or "null"),
            "content_version": int(r["content_version"] or 1),
            "analysis_version": r["analysis_version"],
            "status": r["status"],
            "routing": r["routing"],
            "intents": json.loads(r["intents_json"] or "[]"),
            "opinions": json.loads(r["opinions_json"] or "[]"),
            "has_film_praise": bool(r["has_film_praise"]),
            "has_overall_praise": bool(r["has_overall_praise"]),
            "has_playback_issue": bool(r["has_playback_issue"]),
            "confidence": float(r["confidence"] or 0.0),
            "latency_ms": int(r["latency_ms"] or 0),
            "human_verified": bool(r["human_verified"]),
            "reviewed_by": r["reviewed_by"],
            "reviewed_at": r["reviewed_at"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
    return {"items": items, "count": len(items)}


@app.put("/api/analytics/absa/{message_id}")
async def correct_absa_prediction(
    message_id: str,
    body: AbsaCorrectionRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Save an operator-verified ABSA label for dashboard consistency & active learning."""
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator permission required")
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        now_iso = datetime.now(timezone.utc).isoformat()
        row = await (
            await db.execute(
                """
                SELECT m.message_id, m.raw_text, m.content_version, m.created_at, m.moderation_status,
                       s.status AS label_status, s.content_version AS label_content_version,
                       s.updated_at AS label_updated_at,
                       COALESCE(s.source, m.channel) AS source,
                       COALESCE(s.film_id, upper(json_extract(m.metadata_json, '$.film_id'))) AS film_id,
                       COALESCE(s.parent_id, json_extract(m.metadata_json, '$.community_parent_id')) AS parent_id,
                       COALESCE(s.parent_text, '') AS parent_text
                FROM messages m
                LEFT JOIN comment_sentiment_analyses s ON s.message_id = m.message_id
                WHERE m.message_id = ?
                LIMIT 1
                """,
                (message_id,),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(404, detail="Comment not found")

        if row["source"] in {"film_support", "human_support_reply"} or row["moderation_status"] == "removed":
            raise HTTPException(409, detail="Comment is no longer available for review")
        if (
            row["label_status"] not in {"labeled", "uncertain"}
            or row["label_content_version"] != row["content_version"]
            or body.content_version != row["content_version"]
            or body.label_updated_at != row["label_updated_at"]
        ):
            raise HTTPException(409, detail="Comment or analysis changed. Reload before reviewing.")

        raw_text = str(row["raw_text"] or "")
        spans_in: list[dict[str, Any]] = []
        for op in body.opinions:
            ev = op.evidence
            start = op.start
            end = op.end
            if start is None or end is None:
                pos = raw_text.find(ev)
                if pos < 0:
                    raise HTTPException(422, detail=f"Evidence '{ev}' not found in comment text")
                start = pos
                end = pos + len(ev)
                ev = raw_text[start:end]
            spans_in.append({
                "aspect": op.aspect,
                "sentiment": op.sentiment,
                "start": start,
                "end": end,
                "evidence": ev,
            })

        try:
            canon = canonical_absa(
                {"status": body.status, "intents": list(body.intents), "opinions": spans_in},
                raw_text,
            )
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc

        enriched_opinions = [{**op, "confidence": 1.0} for op in canon["opinions"]]
        summary = summarize_absa_metrics(canon["status"], canon["intents"], enriched_opinions)
        await upsert_comment_sentiment_analysis(
            db,
            message_id=message_id,
            source=str(row["source"] or "film_community"),
            film_id=row["film_id"],
            content_version=int(row["content_version"] or 1),
            analysis_version="human_verified_v1",
            parent_id=row["parent_id"],
            parent_text=str(row["parent_text"] or ""),
            status=canon["status"],
            routing="human_corrected",
            intents=canon["intents"],
            opinions=enriched_opinions,
            has_film_praise=summary["has_film_praise"],
            has_overall_praise=summary["has_overall_praise"],
            has_playback_issue=summary["has_playback_issue"],
            confidence=1.0,
            latency_ms=0,
            created_at=str(row["created_at"] or now_iso),
            updated_at=now_iso,
            human_verified=True,
            reviewed_by=str(user.get("username") or user.get("id")),
            reviewed_at=now_iso,
        )
        await db.commit()

    return {
        "message_id": message_id,
        "film_id": row["film_id"],
        "status": canon["status"],
        "routing": "human_corrected",
        "human_verified": True,
        "updated_at": now_iso,
        "content_version": body.content_version,
        "intents": canon["intents"],
        "opinions": enriched_opinions,
        **summary,
    }


@app.get("/api/analytics/absa/active-learning")
async def export_absa_active_learning(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Export human-verified & Gemini-escalated DB comments in corpus-ready format for ViSoBERT v3."""
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator permission required")
    records = await asyncio.to_thread(export_active_learning_from_db, DB_PATH)
    return {"count": len(records), "records": records}


class AbsaReloadRequest(BaseModel):
    run_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


@app.post("/api/analytics/absa/reload-model")
async def reload_absa_runtime_model(
    request: Request,
    body: AbsaReloadRequest | None = None,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Warm-preload promoted ViSoBERT/RouteLLM manifest and atomically swap pointer (0ms reader stall)."""
    loopback_secret = os.getenv("SYNAPSE_RELOAD_TOKEN", "").strip()
    supplied_secret = (request.headers.get("X-Synapse-Reload-Token") or "").strip()
    client_host = request.client.host if request.client else ""
    is_loopback_authorized = bool(
        loopback_secret
        and supplied_secret
        and hmac.compare_digest(loopback_secret, supplied_secret)
        and client_host in {"127.0.0.1", "::1", "localhost", "testclient"}
    )
    if not is_loopback_authorized:
        user = await get_current_user(authorization=authorization)
        if user.get("role") not in {"operator", "admin"}:
            raise HTTPException(403, detail="Operator permission required")
    try:
        if body is not None:
            return await asyncio.to_thread(activate_prepared_candidate, body.run_id)
        info = await asyncio.to_thread(reload_runtime_bundle, warmup=True)
    except Exception as exc:
        raise HTTPException(422, detail=f"Failed to warm-reload ABSA model (kept active model): {exc}") from exc
    return info


@app.get("/api/kb/catalog")
async def get_kb_title_catalog() -> dict[str, dict[str, str]]:
    """Return film_id -> title and source_id -> title lookup maps for human-readable UI rendering."""
    films: dict[str, str] = {}
    sources: dict[str, str] = {}
    async with get_db() as db:
        for r in await (await db.execute("SELECT film_id, title FROM kb_films")).fetchall():
            fid = str(r["film_id"] or "").strip().upper()
            title = str(r["title"] or "").strip()
            if fid and title:
                films[fid] = title

        for r in await (await db.execute("SELECT source_id, title, sub_title FROM kb_knowledge")).fetchall():
            sid = str(r["source_id"] or "").strip().upper()
            title = str(r["title"] or r["sub_title"] or "").strip()
            if sid and title:
                sources[sid] = title

        for r in await (await db.execute("SELECT policy_id, policy_group FROM kb_brand_policy")).fetchall():
            pid = str(r["policy_id"] or "").strip().upper()
            title = str(r["policy_group"] or "").strip()
            if pid and title:
                sources[pid] = title

        for r in await (await db.execute("SELECT stt, question FROM kb_qa")).fetchall():
            stt = str(r["stt"] or "").strip()
            q = str(r["question"] or "").strip()
            if stt and q:
                sources[f"QA_{stt}".upper()] = q

    return {"films": films, "sources": sources}


@app.post("/api/kb/update")
async def update_knowledge_base(body: KbUpdateRequest) -> dict[str, Any]:
    """Allow Admin CSKH to add or update knowledge in SQLite kb_knowledge (Module 02)."""
    source_id = (body.source_id or f"KB_ADMIN_{uuid4().hex[:6].upper()}").strip()
    now = utc_now_iso()
    async with get_db() as db:
        await db.execute("DELETE FROM kb_knowledge WHERE source_id = ?", (source_id,))
        await db.execute(
            """
            INSERT INTO kb_knowledge (
                source_id, category, topic, title, sub_title, content, text, urls, film_id, valid_from, valid_to, updated_at
            )
            VALUES (?, 'admin_update', ?, ?, '', ?, ?, '', ?, ?, ?, ?)
            """,
            (
                source_id,
                body.topic.strip(),
                body.title.strip(),
                body.content.strip(),
                body.content.strip(),
                body.film_id.strip().upper(),
                body.valid_from.strip(),
                body.valid_to.strip(),
                now,
            ),
        )
        await db.commit()
    # Keep in-memory LumaResponseEngine instances synchronized with Admin KB updates
    kb_row = {
        "source_id": source_id,
        "knowledge_id": source_id,
        "category": "admin_update",
        "topic": body.topic.strip(),
        "title": body.title.strip(),
        "content": body.content.strip(),
        "film_id": body.film_id.strip().upper() or None,
        "valid_from": body.valid_from.strip() or None,
        "valid_to": body.valid_to.strip() or None,
        "status": "active",
    }
    _get_fallback_engine().kb.upsert_rows("knowledge", [kb_row])
    for target_base in {os.getenv("SYNAPSE_LLM_URL"), os.getenv("SYNAPSE_TRACK_URL")}:
        if target_base:
            with suppress(HTTPException):
                await request_collector("POST", "respond", {"table": "knowledge", "payload": kb_row}, base_url=target_base)
    return {"status": "saved", "source_id": source_id, "source_uri": f"kb://lumaplay/{source_id}"}


@app.get("/api/dataset/validate")
async def validate_dataset_integrity() -> dict[str, Any]:
    """Run comprehensive integrity, format, duplicate, and time-window checks on LumaPlay tables (Module 03)."""
    await _sync_excel_and_reload_engines()

    async def _col_set(db: Any, table: str) -> set[str]:
        rows = await (await db.execute(f"PRAGMA table_info({table})")).fetchall()
        return {str(r["name"]) for r in rows}

    async with get_db() as db:
        film_cols = await _col_set(db, "kb_films")
        ep_cols = await _col_set(db, "kb_episodes")
        sched_cols = await _col_set(db, "kb_schedule_history")
        kb_cols = await _col_set(db, "kb_knowledge")

        # 1. Missing required fields (Films / Episodes / Schedule_History / Knowledge)
        missing_samples: list[str] = []
        missing_films = (
            await (await db.execute("SELECT film_id FROM kb_films WHERE COALESCE(trim(title), '') = ''")).fetchall()
            if {"film_id", "title"}.issubset(film_cols) else []
        )
        missing_kb = (
            await (
                await db.execute(
                    "SELECT source_id FROM kb_knowledge WHERE COALESCE(trim(content), trim(text), '') = ''"
                )
            ).fetchall()
            if {"source_id", "content", "text"}.issubset(kb_cols) else []
        )
        missing_ep = (
            await (
                await db.execute(
                    "SELECT episode_id FROM kb_episodes WHERE COALESCE(trim(film_id), '') = '' OR COALESCE(trim(episode_number), '') = ''"
                )
            ).fetchall()
            if {"episode_id", "film_id", "episode_number"}.issubset(ep_cols) else []
        )
        missing_sched = (
            await (
                await db.execute(
                    "SELECT schedule_id FROM kb_schedule_history WHERE COALESCE(trim(film_id), '') = '' OR COALESCE(trim(scheduled_release_at), '') = ''"
                )
            ).fetchall()
            if {"schedule_id", "film_id", "scheduled_release_at"}.issubset(sched_cols) else []
        )
        missing_samples = (
            [str(r["film_id"]) for r in missing_films[:2]]
            + [str(r["source_id"]) for r in missing_kb[:2]]
            + [str(r["episode_id"]) for r in missing_ep[:2]]
            + [str(r["schedule_id"]) for r in missing_sched[:2]]
        )[:5]
        missing_total = len(missing_films) + len(missing_kb) + len(missing_ep) + len(missing_sched)

        # 2. Duplicate Knowledge entries (same title + film_id + valid_from)
        dup_kb_rows = (
            await (
                await db.execute(
                    "SELECT title, MIN(source_id) AS sid FROM kb_knowledge WHERE trim(title) != '' GROUP BY title, film_id, valid_from HAVING COUNT(*) > 1"
                )
            ).fetchall()
            if {"title", "film_id", "valid_from", "source_id"}.issubset(kb_cols) else []
        )
        dup_kb_titles = len(dup_kb_rows)
        dup_kb_samples = [str(r["sid"]) for r in dup_kb_rows[:5]]

        # 3. Knowledge time windows (valid_from <= valid_to)
        kb_time_rows = (
            await (
                await db.execute("SELECT source_id, valid_from, valid_to FROM kb_knowledge")
            ).fetchall()
            if {"source_id", "valid_from", "valid_to"}.issubset(kb_cols) else []
        )
        invalid_kb_windows: list[str] = []
        for r in kb_time_rows:
            vf = parse_iso_datetime(r["valid_from"])
            vt = parse_iso_datetime(r["valid_to"])
            if vf and vt and vf > vt:
                invalid_kb_windows.append(str(r["source_id"]))

        # 4. Referential integrity (Films - Episodes - Schedule_History)
        orphan_ep_rows = (
            await (
                await db.execute(
                    "SELECT e.episode_id FROM kb_episodes e LEFT JOIN kb_films f ON upper(e.film_id) = upper(f.film_id) WHERE f.film_id IS NULL"
                )
            ).fetchall()
            if {"episode_id", "film_id"}.issubset(ep_cols) and "film_id" in film_cols else []
        )
        orphan_sched_rows = (
            await (
                await db.execute(
                    "SELECT s.schedule_id FROM kb_schedule_history s LEFT JOIN kb_films f ON upper(s.film_id) = upper(f.film_id) WHERE f.film_id IS NULL"
                )
            ).fetchall()
            if {"schedule_id", "film_id"}.issubset(sched_cols) and "film_id" in film_cols else []
        )
        orphan_sched_ep_rows = (
            await (
                await db.execute(
                    "SELECT s.schedule_id FROM kb_schedule_history s LEFT JOIN kb_episodes e ON upper(s.episode_id) = upper(e.episode_id) WHERE COALESCE(trim(s.episode_id), '') != '' AND e.episode_id IS NULL"
                )
            ).fetchall()
            if {"schedule_id", "episode_id"}.issubset(sched_cols) and "episode_id" in ep_cols else []
        )
        ref_samples = (
            [str(r["episode_id"]) for r in orphan_ep_rows[:2]]
            + [str(r["schedule_id"]) for r in orphan_sched_rows[:2]]
            + [str(r["schedule_id"]) for r in orphan_sched_ep_rows[:2]]
        )[:5]
        ref_issues = len(orphan_ep_rows) + len(orphan_sched_rows) + len(orphan_sched_ep_rows)

        # 5. Duplicate primary IDs across KB tables
        dup_id_samples: list[str] = []
        dup_id_count = 0
        for tbl, col in (
            ("kb_films", "film_id"),
            ("kb_episodes", "episode_id"),
            ("kb_schedule_history", "schedule_id"),
            ("kb_knowledge", "source_id"),
        ):
            cols = await _col_set(db, tbl)
            if col not in cols:
                continue
            rows = await (
                await db.execute(
                    f"SELECT {col} AS rid FROM {tbl} WHERE COALESCE(trim({col}), '') != '' GROUP BY upper(trim({col})) HAVING COUNT(*) > 1"
                )
            ).fetchall()
            dup_id_count += len(rows)
            for r in rows:
                if len(dup_id_samples) < 5:
                    dup_id_samples.append(f"{tbl}:{r['rid']}")

        # 6. ID & Episode number format checks
        film_rows = await (await db.execute("SELECT film_id FROM kb_films")).fetchall() if "film_id" in film_cols else []
        ep_fmt_rows = await (await db.execute("SELECT episode_id, episode_number FROM kb_episodes")).fetchall() if {"episode_id", "episode_number"}.issubset(ep_cols) else []
        bad_id_samples: list[str] = []
        bad_film_fmt = 0
        for r in film_rows:
            fid = str(r["film_id"] or "").strip()
            if not re.fullmatch(r"FILM\d{3}", fid, re.IGNORECASE):
                bad_film_fmt += 1
                if len(bad_id_samples) < 5:
                    bad_id_samples.append(fid or "(trống)")
        bad_ep_fmt = 0
        for r in ep_fmt_rows:
            raw_ep = str(r["episode_number"] or "").strip()
            try:
                ep_num = float(raw_ep)
                valid_ep = ep_num > 0
            except ValueError:
                valid_ep = False
            if not valid_ep:
                bad_ep_fmt += 1
                if len(bad_id_samples) < 5:
                    bad_id_samples.append(f"{r['episode_id']} (ep={raw_ep})")
        id_format_issues = bad_film_fmt + bad_ep_fmt

        # 7 & 8. Datetime format + Schedule_History time windows
        sched_rows = (
            await (
                await db.execute(
                    "SELECT schedule_id, valid_from, valid_to, scheduled_release_at FROM kb_schedule_history"
                )
            ).fetchall()
            if {"schedule_id", "valid_from", "valid_to", "scheduled_release_at"}.issubset(sched_cols) else []
        )
        ep_date_rows = (
            await (await db.execute("SELECT episode_id, available_from FROM kb_episodes")).fetchall()
            if {"episode_id", "available_from"}.issubset(ep_cols) else []
        )

        bad_dt_samples: list[str] = []
        bad_dt_count = 0
        for tbl_label, rows, id_key, fields in (
            ("KB", kb_time_rows, "source_id", ("valid_from", "valid_to")),
            ("SCH", sched_rows, "schedule_id", ("valid_from", "valid_to", "scheduled_release_at")),
            ("EP", ep_date_rows, "episode_id", ("available_from",)),
        ):
            for r in rows:
                for f in fields:
                    raw_val = r[f]
                    if raw_val is not None and str(raw_val).strip() and parse_iso_datetime(raw_val) is None:
                        bad_dt_count += 1
                        if len(bad_dt_samples) < 5:
                            bad_dt_samples.append(f"{tbl_label}:{r[id_key]}.{f}")

        invalid_sched_windows: list[str] = []
        for r in sched_rows:
            vf = parse_iso_datetime(r["valid_from"])
            vt = parse_iso_datetime(r["valid_to"])
            if vf and vt and vf > vt:
                invalid_sched_windows.append(str(r["schedule_id"]))

        # 9. Stream duplicate events blocked by idempotency guard
        dup_stream_samples: list[str] = []
        dup_stream_count = 0
        raw_wss_rows = await (
            await db.execute(
                "SELECT business_event_id FROM raw_wss_events WHERE status = 'DUPLICATE_IGNORED' ORDER BY rowid DESC LIMIT 5"
            )
        ).fetchall()
        raw_wss_cnt = (
            await (await db.execute("SELECT COUNT(*) AS cnt FROM raw_wss_events WHERE status = 'DUPLICATE_IGNORED'")).fetchone()
        )["cnt"]
        dup_stream_count = int(raw_wss_cnt or 0)
        dup_stream_samples = [str(r["business_event_id"]) for r in raw_wss_rows if r["business_event_id"]]

    archive_src = _track_archive_path()
    if archive_src is not None:
        stats, logs = await archive_logs(archive_src, 5)
        dup_stream_count = int(stats.get("duplicate_ignored") or 0)
        dup_stream_samples = [
            str(item.get("business_event_id") or "")
            for item in logs.get("duplicates_blocked", [])[:5]
            if item.get("business_event_id")
        ]

    checks = [
        {
            "id": "missing_fields",
            "label": "Thiếu nội dung bắt buộc (Films / Episodes / Schedule / Knowledge)",
            "issues": int(missing_total),
            "status": "PASS" if missing_total == 0 else "WARN",
            "detail": f"{len(missing_films)} phim, {len(missing_ep)} tập, {len(missing_sched)} lịch, {len(missing_kb)} tri thức thiếu trường",
            "samples": missing_samples,
        },
        {
            "id": "duplicate_entries",
            "label": "Trùng lặp bản ghi Knowledge (cùng tiêu đề/phim/ngày)",
            "issues": int(dup_kb_titles),
            "status": "PASS" if dup_kb_titles == 0 else "WARN",
            "detail": f"{dup_kb_titles} nhóm tri thức trùng lặp",
            "samples": dup_kb_samples,
        },
        {
            "id": "duplicate_ids",
            "label": "Trùng lặp mã định danh chính (film_id / episode_id / schedule_id / source_id)",
            "issues": int(dup_id_count),
            "status": "PASS" if dup_id_count == 0 else "FAIL",
            "detail": f"{dup_id_count} mã định danh bị trùng",
            "samples": dup_id_samples,
        },
        {
            "id": "id_format",
            "label": "Định dạng mã phim (^FILM\\d{3}$) & số tập hợp lệ",
            "issues": int(id_format_issues),
            "status": "PASS" if id_format_issues == 0 else "WARN",
            "detail": f"{bad_film_fmt} film_id sai chuẩn, {bad_ep_fmt} tập sai số tập",
            "samples": bad_id_samples,
        },
        {
            "id": "datetime_format",
            "label": "Định dạng ngày giờ hiệu lực & phát sóng (ISO/VN datetime)",
            "issues": int(bad_dt_count),
            "status": "PASS" if bad_dt_count == 0 else "FAIL",
            "detail": f"{bad_dt_count} giá trị thời gian sai định dạng",
            "samples": bad_dt_samples,
        },
        {
            "id": "time_windows",
            "label": "Khoảng thời gian hiệu lực Knowledge (valid_from <= valid_to)",
            "issues": len(invalid_kb_windows),
            "status": "PASS" if not invalid_kb_windows else "FAIL",
            "detail": f"{len(invalid_kb_windows)} bản ghi Knowledge sai khoảng hiệu lực",
            "samples": invalid_kb_windows[:5],
        },
        {
            "id": "schedule_time_windows",
            "label": "Khoảng thời gian hiệu lực Schedule_History (valid_from <= valid_to)",
            "issues": len(invalid_sched_windows),
            "status": "PASS" if not invalid_sched_windows else "FAIL",
            "detail": f"{len(invalid_sched_windows)} lịch phát sóng sai khoảng hiệu lực",
            "samples": invalid_sched_windows[:5],
        },
        {
            "id": "referential_integrity",
            "label": "Liên kết Phim - Tập - Lịch phát sóng",
            "issues": int(ref_issues),
            "status": "PASS" if ref_issues == 0 else "WARN",
            "detail": f"{len(orphan_ep_rows)} tập mồ côi, {len(orphan_sched_rows)} lịch thiếu phim, {len(orphan_sched_ep_rows)} lịch thiếu tập",
            "samples": ref_samples,
        },
        {
            "id": "stream_duplicates",
            "label": "Chống trùng lặp luồng sự kiện social (DUPLICATE_IGNORED)",
            "issues": 0,
            "status": "INFO",
            "detail": f"Đã phát hiện và chặn {dup_stream_count} bản tin phát lại trùng lặp",
            "samples": dup_stream_samples,
        },
    ]
    return {"checks": checks, "total_issues": sum(c["issues"] for c in checks)}


def _message_moment(metadata_json: str, created_at: str) -> tuple[datetime | None, str]:
    """Prefer the business timestamp stored on the event over the row insert time."""
    try:
        meta = json.loads(metadata_json or "{}")
    except json.JSONDecodeError:
        meta = {}
    raw = str(meta.get("created_at") or created_at or "").strip()
    return parse_iso_datetime(raw), raw


_TOPIC_LABELS: dict[str, str] = {
    "order_inquiry": "Hỏi đơn hàng",
    "order_status_inquiry": "Hỏi tình trạng đơn",
    "complaint_refund": "Khiếu nại hoàn tiền",
    "refund_complaint": "Khiếu nại hoàn trả",
    "refund_review": "Xét duyệt hoàn tiền",
    "refund": "Hoàn tiền",
    "complaint": "Khiếu nại",
    "policy_warranty": "Chính sách bảo hành",
    "spam": "Tin rác",
    "tin_rác": "Tin rác",
    "tin_rac": "Tin rác",
    "spam_or_noise": "Tin nhiễu",
    "human_support": "Cần người hỗ trợ",
    "human_support_reply": "Hỗ trợ trực tiếp",
    "schedule": "Tra cứu lịch",
    "schedule_lookup": "Hỏi lịch chiếu",
    "schedule_inquiry": "Hỏi lịch phát sóng",
    "release_schedule": "Lịch phát sóng",
    "technical_issue": "Lỗi kỹ thuật",
    "technical_support": "Hỗ trợ kỹ thuật",
    "subscription": "Gói đăng ký",
    "pricing": "Giá gói cước",
    "pricing_inquiry": "Hỏi giá gói",
    "billing": "Hóa đơn và gói cước",
    "payment": "Thanh toán",
    "promotion": "Khuyến mãi",
    "promo": "Mã ưu đãi",
    "promo_inquiry": "Hỏi khuyến mãi",
    "episode_availability": "Tình trạng tập phim",
    "episode_info": "Thông tin tập phim",
    "subtitle_issue": "Phụ đề và âm thanh",
    "account_issue": "Tài khoản và đăng nhập",
    "feedback": "Góp ý phản hồi",
    "knowledge_inquiry": "Thông tin nền tảng",
    "clarification": "Cần hỏi lại",
    "general": "Nội dung chung",
    "general_inquiry": "Câu hỏi chung",
    "general_question": "Câu hỏi tổng quát",
    "content_request": "Yêu cầu nội dung",
    "spoiler": "Tiết lộ nội dung",
    "legal": "Vấn đề pháp lý",
    "legal_escalation": "Chuyển xử lý pháp lý",
    "security": "Cảnh báo bảo mật",
    "security_escalation": "Chuyển xử lý bảo mật",
    "film_info": "Hỏi thông tin phim",
    "film_information": "Thông tin phim",
    "qa": "Hỏi đáp thường gặp",
    "qa_inquiry": "Câu hỏi nền tảng",
    "out_of_scope_ranking": "Xếp hạng ngoài phạm vi",
    "out_of_scope_inquiry": "Ngoài phạm vi hỗ trợ",
    "other": "Khác",
    "unknown": "Chưa xác định",
    "lumaplay_pending_ai": "Đang chờ xử lý",
}


def _topic_label(intent: str | None) -> str:
    """Vietnamese display label. Same rules as the dashboard formatter; does not touch stored intents."""
    raw = (intent or "").strip()
    if not raw:
        return "Câu hỏi chung"
    key = re.sub(r"[\s-]+", "_", raw.casefold())
    return _TOPIC_LABELS.get(key) or raw.replace("_", " ")


def _empty_day(bucket: str) -> dict[str, Any]:
    return {"bucket": bucket, "positive": 0, "neutral": 0, "negative": 0, "total": 0}


def _trend_split(moments: list[datetime]) -> datetime | None:
    """Pick a cut that still has comments on both sides.

    A last-7-days cut is used when the week before it also has comments. The calendar
    midpoint of a span that includes a long empty gap puts the cut in the gap and
    flattens film movement, so that case falls back to the median comment time.
    """
    if len(moments) < 2:
        return None
    latest = max(moments)
    recent_start = latest - timedelta(days=7)
    prior_start = recent_start - timedelta(days=7)
    recent_n = sum(1 for moment in moments if moment >= recent_start)
    prior_n = sum(1 for moment in moments if prior_start <= moment < recent_start)
    if recent_n > 0 and prior_n > 0:
        return recent_start
    ordered = sorted(moments)
    return ordered[len(ordered) // 2]


@app.get("/api/analytics/playback-alerts")
async def list_playback_alerts() -> dict[str, Any]:
    settings = playback_alert_settings()
    if settings is None:
        return {"enabled": False, "items": []}
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        active = await (await db.execute("SELECT film_id FROM film_playback_alerts WHERE status='active'")).fetchall()
        now = utc_now_iso()
        for film in active:
            await refresh_playback_alert(db, film["film_id"], now, *settings)
        rows = await (await db.execute(
            """
            SELECT a.*, COALESCE(f.title, a.film_id) AS title FROM film_playback_alerts a
            LEFT JOIN kb_films f ON f.film_id=a.film_id ORDER BY a.alert_id DESC LIMIT 12
            """
        )).fetchall()
        await db.commit()
    items = []
    for row in rows:
        item = dict(row)
        item["evidence"] = json.loads(item.pop("evidence_json")) if item["status"] == "active" else []
        items.append(item)
    return {"enabled": True, "items": items}


@app.post("/api/analytics/playback-alerts/{alert_id}/seen")
async def mark_playback_alert_seen(alert_id: int) -> dict[str, Any]:
    if playback_alert_settings() is None:
        raise HTTPException(404, "Playback alerts disabled")
    async with get_db() as db:
        row = await db.execute(
            "UPDATE film_playback_alerts SET seen_at=COALESCE(seen_at, ?) WHERE alert_id=?",
            (utc_now_iso(), alert_id),
        )
        if row.rowcount == 0:
            raise HTTPException(404, "Alert not found")
        await db.commit()
    return {"alert_id": alert_id, "seen": True}


@app.get("/api/analytics/trends")
async def get_film_sentiment_trends(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> dict[str, Any]:
    """Day-by-day comment movement from stored comment timestamps, not ingest time."""
    start_dt, end_dt = _window_bounds(start_date, end_date)
    track = await asyncio.to_thread(read_track_comments, _track_archive_path())
    async with get_db() as db:
        film_rows = await (await db.execute("SELECT film_id, title, genre FROM kb_films")).fetchall()
        catalog = {
            "kb_films": int((await (await db.execute("SELECT COUNT(*) AS cnt FROM kb_films")).fetchone())["cnt"]),
            "kb_episodes": int((await (await db.execute("SELECT COUNT(*) AS cnt FROM kb_episodes")).fetchone())["cnt"]),
            "kb_schedule_history": int(
                (await (await db.execute("SELECT COUNT(*) AS cnt FROM kb_schedule_history")).fetchone())["cnt"]
            ),
            "kb_knowledge": int((await (await db.execute("SELECT COUNT(*) AS cnt FROM kb_knowledge")).fetchone())["cnt"]),
        }
        msg_rows = await (await db.execute(DASHBOARD_COMMENT_SQL)).fetchall()

        tmdb_rows = await (await db.execute("""
            SELECT film_id, COUNT(*) AS total,
                   SUM(sentiment='positive') AS positive, SUM(sentiment='negative') AS negative,
                   SUM(sentiment='neutral') AS neutral, SUM(sentiment='mixed') AS mixed,
                   SUM(sentiment='unknown') AS unknown
            FROM tmdb_reviews
            WHERE (? IS NULL OR julianday(created_at) >= julianday(?))
              AND (? IS NULL OR julianday(created_at) <= julianday(?))
            GROUP BY film_id ORDER BY total DESC, film_id
        """, (start_dt and start_dt.isoformat(), start_dt and start_dt.isoformat(),
              end_dt and end_dt.isoformat(), end_dt and end_dt.isoformat()))).fetchall()

    film_lookup = {
        str(r["film_id"]).upper(): {"title": r["title"] or r["film_id"], "genre": r["genre"] or "Phim"}
        for r in film_rows
        if r["film_id"]
    }

    parsed: list[tuple[Any, datetime | None, str]] = []
    moments: list[datetime] = []
    comments = []
    track_ids = {
        key for row in track.comments for key in (row["message_id"], row["original_message_id"])
    } if track is not None else set()
    for row in msg_rows:
        sentiment = dashboard_comment_sentiment(row)
        if sentiment is None or row["message_id"] in track_ids:
            continue
        moment, raw_ts = _message_moment(row["metadata_json"], row["created_at"])
        meta = json.loads(row["metadata_json"] or "{}")
        comments.append((
            {
                **dict(row), "sentiment": sentiment,
                "film_id": str(meta.get("film_id") or "").strip().upper(),
                "demo": row["message_id"].startswith("DEMO_"),
            },
            moment,
            raw_ts,
        ))
    if track is not None:
        intent_by_id = {row["message_id"]: row["intent"] for row in msg_rows}
        comments.extend(
            ({**row, "intent": intent_by_id.get(row["original_message_id"]) or row["intent"]},
             parse_iso_datetime(row["created_at"]), row["created_at"])
            for row in track.comments
        )

    for row, moment, raw_ts in comments:
        if not _in_window(moment, start_dt, end_dt):
            continue
        parsed.append((row, moment, raw_ts))
        if moment is not None:
            moments.append(moment)

    if start_dt is not None or end_dt is not None:
        window_start = start_dt or (min(moments) if moments else None)
        window_end = end_dt or (max(moments) if moments else None)
    else:
        window_start = min(moments) if moments else None
        window_end = max(moments) if moments else None
    split_at = _trend_split(moments)

    pos_total = neu_total = neg_total = 0
    film_stats: dict[str, dict[str, Any]] = {}
    day_buckets: dict[str, dict[str, Any]] = {}
    topic_counts: dict[str, int] = {}
    highlights: list[tuple[datetime, dict[str, Any]]] = []

    for row, moment, raw_ts in parsed:
        sent = str(row["sentiment"] or "neutral").lower()
        if sent not in {"positive", "negative"}:
            sent = "neutral"
        if sent == "positive":
            pos_total += 1
        elif sent == "negative":
            neg_total += 1
        else:
            neu_total += 1

        label = _topic_label(str(row["intent"] or ""))
        topic_counts[label] = topic_counts.get(label, 0) + 1

        if moment is None:
            bucket = "Không rõ"
        else:
            bucket = moment.astimezone(VN_TZ).strftime("%Y-%m-%d")
        slot = day_buckets.get(bucket)
        if slot is None:
            slot = _empty_day(bucket)
            day_buckets[bucket] = slot
        slot["total"] += 1
        slot[sent] += 1

        fid = row["film_id"]
        if fid:
            item = film_stats.get(fid)
            if item is None:
                info = film_lookup.get(fid, {"title": fid, "genre": "Phim"})
                item = {
                    "film_id": fid,
                    "title": info["title"],
                    "genre": info["genre"],
                    "total": 0,
                    "positive": 0,
                    "neutral": 0,
                    "negative": 0,
                    "earlier": 0,
                    "recent": 0,
                    "demo": 0,
                }
                film_stats[fid] = item
            item["total"] += 1
            item[sent] += 1
            item["demo"] += int(row["demo"])
            if moment is not None and split_at is not None:
                item["recent" if moment >= split_at else "earlier"] += 1

        if sent == "positive" and (row["raw_text"] or "").strip():
            title = film_lookup.get(fid, {}).get("title") if fid else "Không gắn phim"
            highlights.append((
                moment or datetime.min.replace(tzinfo=VN_TZ),
                {
                    "message_id": row["message_id"],
                    "film_id": fid or "CHUNG",
                    "film_title": title or fid or "Không gắn phim",
                    "platform": row["channel"] or "",
                    "text": mask_pii((row["raw_text"] or "").strip()),
                    "created_at": raw_ts,
                },
            ))

    if window_start is not None and window_end is not None:
        day = window_start.astimezone(VN_TZ).date()
        last_day = window_end.astimezone(VN_TZ).date()
        while day <= last_day:
            key = day.isoformat()
            day_buckets.setdefault(key, _empty_day(key))
            day += timedelta(days=1)

    total_all = pos_total + neu_total + neg_total
    overall_positive_rate = round((pos_total / total_all) * 100, 1) if total_all else 0.0
    ranked_films = []
    moves = []
    for item in film_stats.values():
        pos_rate = round((item["positive"] / item["total"]) * 100, 1) if item["total"] else 0.0
        ranked_films.append({
            "film_id": item["film_id"],
            "title": item["title"],
            "genre": item["genre"],
            "total": item["total"],
            "positive": item["positive"],
            "neutral": item["neutral"],
            "negative": item["negative"],
            "demo": item["demo"],
            "positive_rate": pos_rate,
            "benchmark_diff": round(pos_rate - overall_positive_rate, 1),
        })
        delta = item["recent"] - item["earlier"]
        if delta != 0 and split_at is not None:
            moves.append({
                "film_id": item["film_id"],
                "title": item["title"],
                "genre": item["genre"],
                "earlier": item["earlier"],
                "recent": item["recent"],
                "delta": delta,
            })
    ranked_films.sort(key=lambda film: (film["positive"], film["total"]), reverse=True)
    top_films = ranked_films[:6]
    rising = sorted((move for move in moves if move["delta"] > 0), key=lambda move: (move["delta"], move["recent"]), reverse=True)[:6]
    falling = sorted((move for move in moves if move["delta"] < 0), key=lambda move: (move["delta"], -move["earlier"]))[:6]
    merged_topics: dict[str, int] = {}
    for label, count in topic_counts.items():
        key = unicodedata.normalize("NFC", label)
        merged_topics[key] = merged_topics.get(key, 0) + count
    topics = [
        {"topic": label, "count": count, "source": "ai_results.intent"}
        for label, count in sorted(merged_topics.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    timeline = sorted(day_buckets.values(), key=lambda point: (point["bucket"] == "Không rõ", point["bucket"]))
    highlights.sort(key=lambda pair: pair[0], reverse=True)

    def _iso(value: datetime | None) -> str:
        return value.isoformat(timespec="seconds") if value is not None else ""

    latest_event = None
    if track is not None and track.latest_event:
        event = track.latest_event
        fid = event["film_id"]
        latest_event = {
            key: event[key] for key in ("message_id", "film_id", "channel", "sentiment", "received_at", "duplicate")
        }
        latest_event["film_title"] = film_lookup.get(fid, {}).get("title") or fid
        latest_event["film_total"] = film_stats.get(fid, {}).get("total")
        latest_event["film_positive"] = film_stats.get(fid, {}).get("positive")

    async with get_db() as db:
        absa_rows = await (
            await db.execute(
                f"""{PUBLIC_ABSA_SELECT} {PUBLIC_ABSA_FROM}
                WHERE {PUBLIC_ABSA_WHERE}
                ORDER BY s.created_at DESC, s.message_id
                """
            )
        ).fetchall()

    absa_filtered = [
        dict(r)
        for r in absa_rows
        if _in_window(parse_iso_datetime(r["created_at"]), start_dt, end_dt)
    ]
    absa_global = aggregate_absa_rows(absa_filtered)
    by_film_groups: dict[str, list[dict[str, Any]]] = {}
    for item in absa_filtered:
        f_key = str(item.get("film_id") or "").strip().upper()
        if f_key:
            by_film_groups.setdefault(f_key, []).append(item)
    absa_films = [
        {
            "film_id": fid,
            "title": film_lookup.get(fid, {}).get("title") or fid,
            **aggregate_absa_rows(group_rows),
        }
        for fid, group_rows in by_film_groups.items()
    ]
    absa_films.sort(key=lambda item: (item["film_praise_comments"], item["denominator_public_comments"]), reverse=True)

    return {
        "summary": {
            "total_analyzed": total_all,
            "total_film_mentions": sum(film["total"] for film in film_stats.values()),
            "positive_count": pos_total,
            "neutral_count": neu_total,
            "negative_count": neg_total,
            "positive_rate": overall_positive_rate,
            "top_film": top_films[0] if top_films else None,
        },
        "evaluation": {
            "window_start": _iso(window_start),
            "window_end": _iso(window_end),
            "split_at": _iso(split_at),
            "sources": ["messages", "ai_results", "comment_sentiment_analyses", "kb_films", "kb_episodes", "kb_schedule_history", "kb_knowledge"],
            "counts": {
                "messages_analyzed": total_all,
                "film_mentions": sum(film["total"] for film in film_stats.values()),
                **catalog,
            },
        },
        "timeline": timeline,
        "top_films": top_films,
        "rising": rising,
        "falling": falling,
        "topics": topics,
        "positive_highlights": [item for _, item in highlights[:8]],
        "latest_track_event": latest_event,
        "tmdb_films": [dict(row) for row in tmdb_rows],
        "absa_summary": {
            **absa_global,
            "analysis_version": "absa_v2",
            "films": absa_films[:12],
        },
    }


_WORDCLOUD_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_WORDCLOUD_LIMIT = 80
_WORDCLOUD_STOPWORDS = frozenset(
    {
        "và", "của", "các", "cho", "là", "một", "những", "được", "trong", "có", "không",
        "với", "này", "đó", "để", "về", "từ", "khi", "đã", "sẽ", "cũng", "như", "thì",
        "mà", "ở", "trên", "ra", "vào", "lại", "hơn", "rất", "quá", "hoặc", "nếu",
        "vì", "nên", "đến", "tới", "theo", "sau", "trước", "giữa", "bằng", "do", "bị",
        "phải", "còn", "chỉ", "đang", "nữa", "rồi", "nhé", "nha", "ơi", "ừ", "đi",
        "em", "anh", "chị", "mình", "bạn", "tôi", "chúng", "ta", "cái", "gì", "đây",
        "kia", "nào", "sao", "mấy", "ấy", "ok", "ạ",
        "the", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are",
        "was", "were", "be", "this", "that", "it", "as", "at", "by", "from", "not",
        "but", "if", "so", "than", "too", "very", "can", "just", "you", "we", "they",
        "he", "she", "me", "my", "your", "our", "http", "https", "www", "com",
    }
)


def _wordcloud_tokens(text: str) -> list[str]:
    folded = unicodedata.normalize("NFC", text or "").casefold()
    return [
        token
        for token in _WORDCLOUD_TOKEN_RE.findall(folded)
        if len(token) >= 2 and token not in _WORDCLOUD_STOPWORDS
    ]


@app.get("/api/analytics/wordcloud")
async def get_received_wordcloud(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> dict[str, Any]:
    """Count words in stored viewer comments. Dates filter the comment clock, not staff replies."""
    start_dt, end_dt = _window_bounds(start_date, end_date)
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT m.raw_text, m.metadata_json, m.created_at
                FROM messages m
                LEFT JOIN ai_results a ON m.message_id = a.message_id
                WHERE trim(m.raw_text) != ''
                  AND (a.intent IS NULL OR a.intent != 'human_support_reply')
                """
            )
        ).fetchall()
    counts: dict[str, int] = {}
    token_total = 0
    kept = 0
    for row in rows:
        moment, _ = _message_moment(row["metadata_json"], row["created_at"])
        if not _in_window(moment, start_dt, end_dt):
            continue
        kept += 1
        for token in _wordcloud_tokens(row["raw_text"] or ""):
            counts[token] = counts.get(token, 0) + 1
            token_total += 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:_WORDCLOUD_LIMIT]
    return {
        "words": [{"text": text, "count": count} for text, count in ranked],
        "message_count": kept,
        "token_count": token_total,
        "start_date": start_date,
        "end_date": end_date,
    }


_EPISODE_EXTRACT_RE = re.compile(r"(?:\btập|\btap|\bep\.?)\s*(\d{1,3})\b", re.IGNORECASE | re.UNICODE)
_STREAM_ACTIONS = ("reply", "ignore", "escalate")


def _stream_search_hit(
    needle: str,
    *,
    raw_text: str,
    masked_text: str,
    message_id: str,
    conversation_id: str,
    film_id: str,
    film_title: str,
) -> bool:
    """Match the audience-stream search: message text, ids, and film title when known."""
    if not needle:
        return True
    hay = " ".join(
        part
        for part in (raw_text, masked_text, message_id, conversation_id, film_id, film_title)
        if part
    ).lower()
    return needle in hay


def _audience_action_match(
    action: str | None,
    confidence: float | None,
    escalation_status: str | None,
    action_filter: str | None,
) -> bool:
    """Audience-stream actions. Reply matches the ≥80% card. Escalate matches pending tickets."""
    wanted = (action_filter or "").strip().lower()
    if wanted in {"", "all"}:
        return True
    act = (action or "").strip().lower()
    if wanted == "reply":
        return act == "reply" and float(confidence or 0) >= 0.8
    if wanted == "ignore":
        return act == "ignore"
    if wanted == "escalate":
        return act == "escalate" and (escalation_status or "").strip().lower() == "pending"
    return wanted in _STREAM_ACTIONS and act == wanted


async def _fetch_filtered_rows(
    start_date: str | None = None,
    end_date: str | None = None,
    platform: str | None = None,
    sentiment: str | None = None,
    action: str | None = None,
    film: str | None = None,
    episode: str | None = None,
    q: str | None = None,
    *,
    exclude_staff_replies: bool = True,
    min_confidence: float | None = None,
    pending_only: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Query all processed social messages + AI results matching Module 01 filters."""
    clauses: list[str] = ["a.intent != 'human_support_reply'"] if exclude_staff_replies else ["1 = 1"]
    params: list[Any] = []
    start_dt, end_dt = _window_bounds(start_date, end_date)
    if platform and platform.strip().lower() not in {"", "all"}:
        clauses.append("LOWER(m.channel) LIKE ?")
        params.append(f"%{platform.strip().lower()}%")
    if sentiment and sentiment.strip().lower() not in {"", "all"}:
        clauses.append("LOWER(a.sentiment) = ?")
        params.append(sentiment.strip().lower())
    if action and action.strip().lower() not in {"", "all"}:
        clauses.append("LOWER(a.action) = ?")
        params.append(action.strip().lower())
    where_sql = f"WHERE {' AND '.join(clauses)}"

    async with get_db() as db:
        film_rows = await (await db.execute("SELECT film_id, title FROM kb_films")).fetchall()
        film_lookup = {
            str(r["film_id"]).strip().upper(): str(r["title"] or r["film_id"]).strip()
            for r in film_rows
            if r["film_id"]
        }
        rows = await (
            await db.execute(
                f"""
                SELECT
                    m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                    a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                    a.rag_sources, a.guardrail_passed, a.latency_ms, a.created_at AS processed_at
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                {where_sql}
                ORDER BY a.id DESC
                """,
                tuple(params),
            )
        ).fetchall()
        pending_ids: set[str] = set()
        if pending_only:
            pending_rows = await (
                await db.execute("SELECT message_id FROM escalations WHERE status = 'pending'")
            ).fetchall()
            pending_ids = {str(row["message_id"]) for row in pending_rows if row["message_id"]}

    film_needle = (film or "").strip().lower()
    q_needle = (q or "").strip().lower()
    ep_needle_digits = re.search(r"\d{1,3}", episode.strip()) if (episode and episode.strip()) else None
    target_episode = int(ep_needle_digits.group(0)) if ep_needle_digits else None

    filtered: list[dict[str, Any]] = []
    for r in rows:
        meta = json.loads(r["metadata_json"] or "{}")
        fid = str(meta.get("film_id") or "").strip().upper()
        ftitle = film_lookup.get(fid, "") if fid else ""
        raw_original = str(r["raw_text"] or "")
        ep_match = _EPISODE_EXTRACT_RE.search(raw_original)
        ep_num = int(ep_match.group(1)) if ep_match else None

        if film_needle and film_needle not in fid.lower() and film_needle not in ftitle.lower():
            continue
        if target_episode is not None and ep_num != target_episode:
            continue
        elif episode and episode.strip() and target_episode is None:
            continue

        masked_text = mask_pii(raw_original)
        if not _stream_search_hit(
            q_needle,
            raw_text=raw_original,
            masked_text=masked_text,
            message_id=str(r["message_id"] or ""),
            conversation_id=str(r["conversation_id"] or ""),
            film_id=fid,
            film_title=ftitle,
        ):
            continue

        sources = json.loads(r["rag_sources"] or "[]")
        ts = str(meta.get("created_at") or r["created_at"] or "")
        if not _in_window(parse_iso_datetime(ts), start_dt, end_dt):
            continue
        if min_confidence is not None and float(r["confidence"] or 0) < float(min_confidence):
            continue
        if pending_only and (
            str(r["action"] or "").strip().lower() != "escalate" or str(r["message_id"]) not in pending_ids
        ):
            continue
        filtered.append({
            "message_id": r["message_id"],
            "conversation_id": r["conversation_id"],
            "platform": str(r["channel"] or "unknown").lower(),
            "created_at": ts,
            "film_id": fid,
            "film_title": ftitle or fid,
            "episode": ep_num,
            "topic": str(r["intent"] or "general_inquiry"),
            "sentiment": str(r["sentiment"] or "neutral").lower(),
            "content": masked_text,
            "sources": sources,
            "confidence": float(r["confidence"] or 0.0),
            "action": str(r["action"] or "escalate"),
            "reply_text": str(r["reply_text"] or ""),
            "latency_ms": float(r["latency_ms"] or 0.0),
        })
    return filtered, film_lookup


@app.get("/api/analytics/overview")
async def get_analytics_overview(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    action: str | None = Query(default=None),
    film: str | None = Query(default=None),
    episode: str | None = Query(default=None),
    q: str | None = Query(default=None),
    bucket: Literal["hour", "day"] = Query(default="hour"),
) -> dict[str, Any]:
    """Aggregate Module 01 Overview, Social, Response, Confidence, Film & Episode analytics over ALL matching records."""
    rows, _ = await _fetch_filtered_rows(
        start_date=start_date,
        end_date=end_date,
        platform=platform,
        sentiment=sentiment,
        action=action,
        film=film,
        episode=episode,
        q=q,
    )

    by_platform: dict[str, int] = {}
    by_topic: dict[str, int] = {}
    by_sentiment: dict[str, int] = {}
    by_action: dict[str, int] = {"reply": 0, "escalate": 0, "ignore": 0}
    conf_buckets = {"high": 0, "medium": 0, "low": 0}
    timeline_map: dict[str, dict[str, Any]] = {}
    film_counts: dict[str, dict[str, Any]] = {}
    episode_counts: dict[tuple[str, int], dict[str, Any]] = {}
    conf_sum = 0.0
    lat_sum = 0.0
    grain = _choose_grain(start_date, end_date)

    for item in rows:
        plat = item["platform"]
        by_platform[plat] = by_platform.get(plat, 0) + 1

        topic = item["topic"]
        by_topic[topic] = by_topic.get(topic, 0) + 1

        sent = item["sentiment"]
        by_sentiment[sent] = by_sentiment.get(sent, 0) + 1

        act = item["action"]
        by_action[act] = by_action.get(act, 0) + 1

        conf = item["confidence"]
        conf_sum += conf
        if conf >= 0.8:
            conf_buckets["high"] += 1
        elif conf >= 0.5:
            conf_buckets["medium"] += 1
        else:
            conf_buckets["low"] += 1

        lat_sum += item["latency_ms"]

        moment = parse_iso_datetime(item["created_at"])
        bkey = _bucket_key(moment, grain) if moment is not None else "Không rõ"
        if bkey not in timeline_map:
            timeline_map[bkey] = {"bucket": bkey, "total": 0, "replied": 0, "escalated": 0}
        timeline_map[bkey]["total"] += 1
        if act == "reply":
            timeline_map[bkey]["replied"] += 1
        elif act == "escalate":
            timeline_map[bkey]["escalated"] += 1

        fid = item["film_id"]
        if fid:
            if fid not in film_counts:
                film_counts[fid] = {"film_id": fid, "title": item["film_title"] or fid, "total": 0}
            film_counts[fid]["total"] += 1

        ep = item["episode"]
        if ep is not None:
            ekey = (fid or "CHUNG", ep)
            if ekey not in episode_counts:
                episode_counts[ekey] = {
                    "film_id": fid or "CHUNG",
                    "title": item["film_title"] or (fid or "Chưa gắn phim"),
                    "episode": ep,
                    "total": 0,
                }
            episode_counts[ekey]["total"] += 1

    total = len(rows)
    denom = max(total, 1)
    reply_n = by_action.get("reply", 0)
    esc_n = by_action.get("escalate", 0)
    ign_n = by_action.get("ignore", 0)

    if grain == "day":
        _fill_day_buckets(timeline_map, *_window_bounds(start_date, end_date))
    timeline = sorted(timeline_map.values(), key=lambda x: (x["bucket"] == "Không rõ", x["bucket"]))
    support_tickets, support_pending = await _escalation_window_counts(start_date, end_date)

    return {
        "total": total,
        "by_platform": dict(sorted(by_platform.items(), key=lambda kv: kv[1], reverse=True)),
        "by_topic": dict(sorted(by_topic.items(), key=lambda kv: kv[1], reverse=True)),
        "by_sentiment": dict(sorted(by_sentiment.items(), key=lambda kv: kv[1], reverse=True)),
        "by_action": by_action,
        "response": {
            "reply": reply_n,
            "escalate": esc_n,
            "ignore": ign_n,
            "handoff_rate": round((esc_n / denom) * 100, 1) if total > 0 else 0.0,
            "avg_confidence": round(conf_sum / denom, 4) if total > 0 else 0.0,
            "confidence_buckets": conf_buckets,
            "avg_latency_ms": round(lat_sum / denom, 1) if total > 0 else 0.0,
        },
        "timeline": timeline,
        "timeline_grain": grain,
        "timeline_label": "Theo ngày" if grain == "day" else "Theo giờ",
        "support": {
            "escalations": support_tickets,
            "pending": support_pending,
        },
        "by_film": sorted(film_counts.values(), key=lambda x: x["total"], reverse=True)[:10],
        "by_episode": sorted(episode_counts.values(), key=lambda x: x["total"], reverse=True)[:10],
    }


@app.get("/api/reports/export")
async def export_analytics_report(
    format: Literal["csv", "xlsx"] = Query(default="csv"),
    report: Literal["messages", "trends"] = Query(default="messages"),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    action: str | None = Query(default=None),
    film: str | None = Query(default=None),
    episode: str | None = Query(default=None),
    q: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None),
    pending_only: bool = Query(default=False),
    exclude_staff_replies: bool = Query(default=False),
) -> StreamingResponse:
    """Export all matching Module 01 analytics/messages to UTF-8 BOM CSV or multi-sheet XLSX."""
    if report == "trends":
        trends = await get_film_sentiment_trends()
        summary = trends["summary"]
        summary_rows = [
            ("Tong binh luan da phan tich", summary["total_analyzed"]),
            ("Luot thao luan phim", summary["total_film_mentions"]),
            ("Tich cuc", summary["positive_count"]),
            ("Trung tinh", summary["neutral_count"]),
            ("Tieu cuc", summary["negative_count"]),
            ("Ty le tich cuc (%)", summary["positive_rate"]),
            ("Phim dan dau", (summary.get("top_film") or {}).get("title", "")),
        ]
        headers = ["film_id", "title", "genre", "total", "positive", "neutral", "negative", "positive_rate", "benchmark_diff"]
        detail_rows = [
            [
                f["film_id"], f["title"], f["genre"], f["total"],
                f["positive"], f["neutral"], f["negative"], f["positive_rate"], f["benchmark_diff"],
            ]
            for f in trends.get("top_films", [])
        ]
    else:
        rows, _ = await _fetch_filtered_rows(
            start_date=start_date,
            end_date=end_date,
            platform=platform,
            sentiment=sentiment,
            action=action,
            film=film,
            episode=episode,
            q=q,
            exclude_staff_replies=exclude_staff_replies,
            min_confidence=min_confidence,
            pending_only=pending_only,
        )
        total = len(rows)
        reply_n = sum(1 for r in rows if r["action"] == "reply")
        esc_n = sum(1 for r in rows if r["action"] == "escalate")
        ign_n = sum(1 for r in rows if r["action"] == "ignore")
        avg_conf = round(sum(r["confidence"] for r in rows) / max(total, 1) * 100, 1) if total else 0.0
        summary_rows = [
            ("Tong ban ghi xuat", total),
            ("Tu dong tra loi (reply)", reply_n),
            ("Chuyen ho tro (escalate)", esc_n),
            ("Bo qua (ignore)", ign_n),
            ("Do tin cay trung binh (%)", avg_conf),
            ("Bo loc nen tang", platform or "all"),
            ("Bo loc cam xuc", sentiment or "all"),
            ("Bo loc hanh dong", action or "all"),
            ("Bo loc phim", film or ""),
            ("Bo loc tap", episode or ""),
        ]
        headers = [
            "message_id", "platform", "created_at", "film_id", "film_title",
            "episode", "topic", "sentiment", "content", "sources",
            "confidence", "action", "reply_text",
        ]
        detail_rows = [
            [
                r["message_id"],
                r["platform"],
                r["created_at"],
                r["film_id"],
                r["film_title"],
                r["episode"] if r["episode"] is not None else "",
                r["topic"],
                r["sentiment"],
                r["content"],
                ", ".join(r["sources"]),
                round(r["confidence"], 3),
                r["action"],
                r["reply_text"],
            ]
            for r in rows
        ]

    filename = f"lumaplay-{report}.{format}"
    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        writer.writerows(detail_rows)
        payload_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return StreamingResponse(
            io.BytesIO(payload_bytes),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "Tong quan"
    ws_sum.append(["Chi so", "Gia tri"])
    for cell in ws_sum[1]:
        cell.font = Font(bold=True)
    ws_sum.freeze_panes = "A2"
    for label, val in summary_rows:
        ws_sum.append([label, val])
    ws_sum.column_dimensions["A"].width = 32
    ws_sum.column_dimensions["B"].width = 28

    ws_det = wb.create_sheet("Chi tiet")
    ws_det.append(headers)
    for cell in ws_det[1]:
        cell.font = Font(bold=True)
    ws_det.freeze_panes = "A2"
    for row in detail_rows:
        ws_det.append(row)
    for idx, col_name in enumerate(headers, start=1):
        col_letter = openpyxl.utils.get_column_letter(idx)
        ws_det.column_dimensions[col_letter].width = 40 if col_name in {"content", "reply_text"} else 18

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/eval/testsets")
async def get_eval_testsets() -> dict[str, Any]:
    """List independent evaluation testsets available in data/eval/."""
    return {"testsets": eval_list_testsets()}


@app.get("/api/eval/cases")
async def get_default_eval_cases(testset: str = Query(default="core_v1")) -> dict[str, Any]:
    """Return independent LumaPlay test suite cases for Automated Testing."""
    try:
        cases = eval_load_testset(testset)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"testset": testset, "cases": cases}


@app.post("/api/eval/run")
async def run_automated_eval(body: EvalRunRequest) -> dict[str, Any]:
    """Execute automated evaluation suite against LumaResponseEngine & real BM25 Baseline."""
    await _sync_excel_and_reload_engines()
    testset_name = body.testset or ("custom" if body.cases else "core_v1")
    if body.cases:
        cases = [c.model_dump() for c in body.cases]
    else:
        try:
            cases = eval_load_testset(testset_name)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return await asyncio.to_thread(
        eval_run_suite,
        cases,
        body.engine_config,
        True,
        testset_name,
    )


async def _lookup_lumaplay_evidence(
    db: Any,
    q_text: str,
    film_id: str,
    q_time: str,
    conv_id: str,
) -> dict[str, Any]:
    """Fallback SQLite time-filtered lookup for standalone WSS mode when collector is absent."""
    q_lower = q_text.strip().lower()
    resolved_film_id = film_id.strip().upper()
    context_applied = False
    parent_msg_id = None

    if conv_id and any(kw in q_lower for kw in ("tập đó", "tap do", "phim đó", "phim do", "nó", "kênh nào", "kenh nao", "tốn phí", "ton phi")):
        prev = await (
            await db.execute(
                "SELECT message_id, raw_text, metadata_json FROM messages WHERE conversation_id = ? ORDER BY rowid DESC LIMIT 1",
                (conv_id,),
            )
        ).fetchone()
        if prev:
            context_applied = True
            parent_msg_id = prev["message_id"]
            prev_meta = json.loads(prev["metadata_json"] or "{}")
            if not resolved_film_id and prev_meta.get("film_id"):
                resolved_film_id = str(prev_meta["film_id"]).upper()

    tokens = [t for t in re.findall(r"[a-zA-Z0-9À-ỹ]+", q_lower) if len(t) >= 2]
    kb_rows = await (
        await db.execute(
            """
            SELECT source_id, topic, title, content, text, film_id, valid_from, valid_to
            FROM kb_knowledge
            WHERE (valid_from = '' OR valid_from <= ?)
              AND (valid_to = '' OR valid_to >= ?)
              AND (? = '' OR film_id = '' OR upper(film_id) = ?)
            """,
            (q_time, q_time, resolved_film_id, resolved_film_id),
        )
    ).fetchall()

    scored_kb: list[tuple[int, Any]] = []
    for r in kb_rows:
        hay = f"{r['topic']} {r['title']} {r['content']} {r['text']} {r['film_id']}".lower()
        score = sum(1 for tok in tokens if tok in hay)
        is_film_match = bool(resolved_film_id and (r["film_id"] or "").upper() == resolved_film_id)
        if is_film_match:
            score += 3
        if resolved_film_id and not is_film_match and not any(kw in q_lower for kw in ("gói", "giá", "cine", "plus", "vip", "mã")):
            continue
        if score >= 2:
            scored_kb.append((score, r))
    scored_kb.sort(key=lambda x: x[0], reverse=True)

    policy_rows = await (
        await db.execute(
            """
            SELECT policy_id, policy_group, rule, example
            FROM kb_brand_policy
            WHERE effective_from = '' OR effective_from <= ?
            """,
            (q_time,),
        )
    ).fetchall()
    scored_policies: list[tuple[int, Any]] = []
    for r in policy_rows:
        hay = f"{r['policy_group']} {r['rule']} {r['example']}".lower()
        score = sum(1 for tok in tokens if tok in hay)
        if score >= 2:
            scored_policies.append((score, r))
    scored_policies.sort(key=lambda x: x[0], reverse=True)

    qa_rows = await (await db.execute("SELECT stt, question, answer FROM kb_qa")).fetchall()
    scored_qa: list[tuple[int, Any]] = []
    for r in qa_rows:
        hay = f"{r['question']} {r['answer']}".lower()
        score = sum(1 for tok in tokens if tok in hay)
        if score >= 2:
            scored_qa.append((score, r))
    scored_qa.sort(key=lambda x: x[0], reverse=True)

    sched_rows = []
    if resolved_film_id:
        sched_rows = await (
            await db.execute(
                """
                SELECT s.schedule_id, s.film_id, s.episode_id, s.scheduled_release_at,
                       s.valid_from, s.valid_to, s.channel, s.note,
                       e.episode_number, e.episode_title
                FROM kb_schedule_history s
                LEFT JOIN kb_episodes e ON s.episode_id = e.episode_id
                WHERE upper(s.film_id) = ?
                  AND (s.valid_from = '' OR s.valid_from <= ?)
                  AND (s.valid_to = '' OR s.valid_to >= ?)
                ORDER BY s.scheduled_release_at ASC
                LIMIT 3
                """,
                (resolved_film_id, q_time, q_time),
            )
        ).fetchall()

    source_codes: list[str] = []
    answer_parts: list[str] = []

    if any(kw in q_lower for kw in ("lịch", "chiếu", "tập", "mấy giờ", "phát")) and sched_rows:
        s0 = sched_rows[0]
        source_codes.append(f"kb://lumaplay/{s0['schedule_id']}")
        ep_label = f"Tập {s0['episode_number']}" if s0["episode_number"] else s0["episode_id"]
        answer_parts.append(
            f"{ep_label} ({s0['film_id']}) dự kiến phát lúc {s0['scheduled_release_at']} trên {s0['channel'] or 'LumaPlay'} (hiệu lực tại {q_time})."
        )

    for _, kb in scored_kb[:2]:
        sid = kb["source_id"]
        if sid:
            uri = sid if sid.startswith("kb://") else f"kb://lumaplay/{sid}"
            if uri not in source_codes:
                source_codes.append(uri)
        snippet = (kb["content"] or kb["text"] or kb["title"] or "").strip()
        if snippet and len(answer_parts) < 2:
            answer_parts.append(snippet[:220])

    if not answer_parts and scored_policies:
        _, pol = scored_policies[0]
        source_codes.append(f"kb://lumaplay/{pol['policy_id']}")
        answer_parts.append((pol["rule"] or "").strip()[:220])

    if not answer_parts and scored_qa:
        _, qa = scored_qa[0]
        source_codes.append(f"kb://lumaplay/QA_{qa['stt']}")
        answer_parts.append((qa["answer"] or "").strip()[:220])

    if not source_codes:
        return {
            "action": "escalate",
            "confidence": 0.45,
            "answer": "",
            "source_codes": [],
            "reason": f"Không tìm thấy bằng chứng còn hiệu lực tại thời điểm {q_time}",
            "film_id": resolved_film_id,
            "context_applied": context_applied,
            "parent_msg_id": parent_msg_id,
            "has_schedule": bool(sched_rows),
        }

    return {
        "action": "reply",
        "confidence": 0.94,
        "answer": " ".join(answer_parts),
        "source_codes": source_codes,
        "reason": None,
        "film_id": resolved_film_id,
        "context_applied": context_applied,
        "parent_msg_id": parent_msg_id,
        "has_schedule": bool(sched_rows),
    }


def _normalize_question_time(raw_time: str) -> str:
    """Convert SQL/UI timestamp strings into ISO-8601 with +07:00 default offset."""
    cleaned = raw_time.strip()
    if not cleaned:
        return utc_now_iso()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?", cleaned):
        parts = cleaned.replace(" ", "T")
        if len(parts) == 16:
            parts += ":00"
        return f"{parts}+07:00"
    return cleaned


@app.post("/api/demo/query")
async def query_lumaplay_time_machine(body: DemoQueryRequest) -> dict[str, Any]:
    """Run the official M1-M4 LumaResponseEngine with time-travel, history, and Excel auto-sync."""
    return await run_demo_query(body)


async def run_demo_query(
    body: DemoQueryRequest, request_id: UUID | None = None, *, viewer_id: str | None = None,
    community_parent_id: str | None = None,
    community_request_hash: str | None = None,
    community_spoiler: bool = False,
) -> dict[str, Any]:
    await _sync_excel_and_reload_engines()
    q_text = body.question.strip()
    q_time = body.question_time.strip()
    iso_time = _normalize_question_time(q_time)
    conv_id = body.conversation_id or f"CONV_DEMO_{uuid4().hex[:6]}"
    film_id = body.film_id.strip().upper()
    request_key = f"{conv_id}:{request_id}" if request_id else None
    prefix = "WEB" if viewer_id else "DEMO"
    msg_id = f"{prefix}_{hashlib.sha256(request_key.encode()).hexdigest()[:32] if request_key else uuid4().hex[:8]}"

    history_turns: list[dict[str, Any]] = []
    parent_msg_id: str | None = None
    async with get_db() as db:
        prev_rows = await (
            await db.execute(
                """
                SELECT m.message_id, m.raw_text, m.metadata_json, m.created_at, a.intent, a.reply_text
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                WHERE m.conversation_id = ? AND m.message_id != ?
                ORDER BY a.id ASC
                """,
                (conv_id, msg_id),
            )
        ).fetchall()
        for pr in prev_rows:
            if pr["intent"] == "human_support_reply" or not (pr["raw_text"] or "").strip():
                continue
            meta = json.loads(pr["metadata_json"] or "{}")
            parent_msg_id = pr["message_id"]
            history_turns.append({
                "message_id": pr["message_id"],
                "created_at": meta.get("created_at") or pr["created_at"],
                "content": pr["raw_text"],
                "film_id": meta.get("film_id"),
            })

    envelope = {
        "type": "event",
        "run_id": conv_id if viewer_id else f"demo_{conv_id}",
        "event_id": f"EVT_{msg_id}",
        "business_event_id": msg_id,
        "event_time": iso_time,
        "payload": {
            "message_id": msg_id,
            "conversation_id": conv_id,
            "social_user_id": viewer_id or "SOC_DEMO_ANON",
            "platform": body.platform,
            "film_id": film_id or None,
            "parent_message_id": parent_msg_id,
            "conversation_history": history_turns or None,
            "pipeline_stage": "ANALYZED_ONLY",
            "content": q_text,
            "created_at": iso_time,
        },
    }

    is_ranking = ranking_intent(q_text) is not None
    is_review = film_review_sentiment(q_text, has_film=True) is not None
    if is_ranking or is_review or film_feedback_question(q_text):
        result = await asyncio.to_thread(_get_fallback_engine().process_envelope, envelope)
    else:
        llm_base = os.getenv("SYNAPSE_LLM_URL") or os.getenv("SYNAPSE_TRACK_URL", "http://127.0.0.1:8768")
        try:
            result = await request_collector("POST", "respond", envelope, base_url=llm_base)
        except HTTPException:
            try:
                result = await request_collector("POST", "respond", envelope)
            except HTTPException:
                result = await asyncio.to_thread(_get_fallback_engine().process_envelope, envelope)

    resolved_ctx = result.get("trace", {}).get("resolved_context", {})
    context_applied = bool(resolved_ctx.get("used_history"))
    resolved_film = resolved_ctx.get("film_id")
    if not is_ranking:
        resolved_film = resolved_film or (film_id or None)
    action = result.get("action")
    if action not in {"reply", "ignore", "escalate"}:
        action = "escalate"

    event_payload = MockEventPayload(
        message_id=msg_id,
        conversation_id=conv_id,
        user_id=viewer_id or "SOC_DEMO_ANON",
        channel=body.platform,
        text=q_text,
        timestamp=iso_time,
        action=action,
        intent=str(result.get("intent") or "general_inquiry"),
        sentiment=str(result.get("sentiment") or "neutral"),
        confidence=float(result.get("confidence") or 0.0),
        reply_text=str(result.get("reply_text") or result.get("answer") or ""),
        rag_sources=list(result.get("rag_sources") or result.get("citations") or []),
        guardrail_passed=bool(result.get("guardrail_passed", False)),
        latency_ms=int(result.get("latency_ms") or 0),
        escalation_reason=result.get("escalation_reason"),
        metadata={
            "film_id": resolved_film,
            "parent_message_id": parent_msg_id,
            "community_parent_id": community_parent_id,
            "community_request_hash": community_request_hash,
            "community_spoiler": community_spoiler,
            "context_applied": context_applied,
            "context_resolution": resolved_ctx.get("context_resolution"),
            "generation_mode": result.get("trace", {}).get("generation_mode"),
            "created_at": q_time or iso_time,
            "trace_steps": [
                f"Đầu vào: \"{q_text[:80]}\" (phim={resolved_film or 'Chung'}, lúc={q_time or iso_time})",
                f"Ngữ cảnh M3: {'Đã nối mạch hội thoại' if context_applied else 'Câu hỏi độc lập'}",
                f"Truy xuất RAG: {len(result.get('rag_sources') or result.get('citations') or [])} nguồn trích dẫn",
                f"Guardrails & Sinh câu trả lời ({result.get('trace', {}).get('generation_mode') or 'RAG'}): {action.upper()} ({int((result.get('confidence') or 0) * 100)}%)",
            ],
        },
    )
    saved = await ingest_event(event_payload, infer_delivery=False)
    assert saved is not None
    saved["context_applied"] = context_applied
    saved["trace"] = result.get("trace")
    return saved


_ROOM_SPOILER_RE = re.compile(
    r"\b(?:spoil|tiet lo|doan ket|ket phim|hung thu|thu pham la|chet o cuoi|cuoi phim)\b",
    re.IGNORECASE,
)


def _detect_room_spoiler(text: str) -> bool:
    plain = unicodedata.normalize("NFD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return bool(_ROOM_SPOILER_RE.search(plain))


async def _ensure_default_live_rooms(db) -> None:
    count_row = await (await db.execute("SELECT COUNT(*) AS cnt FROM live_rooms")).fetchone()
    if count_row and int(count_row["cnt"] or 0) > 0:
        return
    now_iso = utc_now_iso()
    defaults = [
        ("ROOM_CHUYENXECUOI", "FILM002", "Công chiếu cộng đồng: Chuyến Xe Cuối"),
        ("ROOM_FROSTGLOW", "FILM001", "Chiếu cuối tuần: Frost & Glow"),
    ]
    for room_id, film_id, title in defaults:
        film_exists = await (await db.execute("SELECT 1 FROM kb_films WHERE film_id = ?", (film_id,))).fetchone()
        if film_exists:
            await db.execute(
                """
                INSERT OR IGNORE INTO live_rooms (
                    room_id, film_id, title, host_user_id, status,
                    slow_mode_seconds, spoiler_filter_enabled, pinned_seq, created_at, updated_at
                )
                VALUES (?, ?, ?, NULL, 'live', 0, 1, NULL, ?, ?)
                """,
                (room_id, film_id, title, now_iso, now_iso),
            )
    await db.commit()


def _format_room_msg(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["is_spoiler"] = bool(d.get("is_spoiler"))
    return d


async def _build_room_payload(db, room_row: Any) -> dict[str, Any]:
    room = dict(room_row)
    fid = str(room["film_id"]).upper()
    room["spoiler_filter_enabled"] = bool(room.get("spoiler_filter_enabled"))
    room["video_url"] = _resolve_film_video_url(fid)
    room["viewer_count"] = max(1, room_manager.viewer_count(str(room["room_id"])))
    film_row = await (await db.execute("SELECT title, genre, runtime_minutes, synopsis FROM kb_films WHERE upper(film_id) = ?", (fid,))).fetchone()
    if film_row:
        room["film_title"] = film_row["title"]
        room["genre"] = film_row["genre"]
        room["runtime_minutes"] = film_row["runtime_minutes"]
        room["synopsis"] = film_row["synopsis"]
    pinned_msg = None
    if room.get("pinned_seq"):
        p_row = await (
            await db.execute(
                "SELECT seq, room_id, request_id, user_id, username, role, text, is_spoiler, moderation_status, created_at FROM room_messages WHERE room_id = ? AND seq = ? AND moderation_status != 'removed'",
                (room["room_id"], room["pinned_seq"]),
            )
        ).fetchone()
        if p_row:
            pinned_msg = _format_room_msg(p_row)
    room["pinned_message"] = pinned_msg
    return room


class LiveRoomCreateRequest(BaseModel):
    film_id: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=2, max_length=120)
    slow_mode_seconds: int = Field(default=0, ge=0, le=120)
    spoiler_filter_enabled: bool = True


class LiveRoomSettingsRequest(BaseModel):
    status: Literal["live", "ended"] | None = None
    slow_mode_seconds: int | None = Field(default=None, ge=0, le=120)
    spoiler_filter_enabled: bool | None = None
    pinned_seq: int | None = None
    clear_pin: bool = False


class LiveRoomChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    request_id: UUID
    is_spoiler: bool = False


class LiveRoomModerateRequest(BaseModel):
    action: Literal["mark_spoiler", "restore", "remove", "pin"]
    reason: str = Field(default="", max_length=120)


@app.get("/api/rooms")
async def list_live_rooms() -> list[dict[str, Any]]:
    async with get_db() as db:
        await _ensure_default_live_rooms(db)
        rows = await (await db.execute("SELECT * FROM live_rooms ORDER BY CASE WHEN status = 'live' THEN 0 ELSE 1 END, created_at DESC")).fetchall()
        return [await _build_room_payload(db, r) for r in rows]


@app.post("/api/rooms")
async def create_live_room(body: LiveRoomCreateRequest, request: Request) -> dict[str, Any]:
    user = request.state.user
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator access required")
    fid = body.film_id.strip().upper()
    now_iso = utc_now_iso()
    room_id = f"ROOM_{fid}_{uuid4().hex[:6].upper()}"
    async with get_db() as db:
        film = await (await db.execute("SELECT 1 FROM kb_films WHERE upper(film_id) = ?", (fid,))).fetchone()
        if film is None:
            raise HTTPException(404, detail="Film not found")
        await db.execute(
            """
            INSERT INTO live_rooms (
                room_id, film_id, title, host_user_id, status,
                slow_mode_seconds, spoiler_filter_enabled, pinned_seq, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'live', ?, ?, NULL, ?, ?)
            """,
            (room_id, fid, body.title.strip(), user["id"], int(body.slow_mode_seconds), int(body.spoiler_filter_enabled), now_iso, now_iso),
        )
        await db.commit()
        row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        return await _build_room_payload(db, row)


@app.get("/api/rooms/{room_id}")
async def get_live_room(room_id: str) -> dict[str, Any]:
    async with get_db() as db:
        await _ensure_default_live_rooms(db)
        row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        if row is None:
            raise HTTPException(404, detail="Live room not found")
        room_payload = await _build_room_payload(db, row)
        msg_rows = await (
            await db.execute(
                """
                SELECT seq, room_id, request_id, user_id, username, role, text,
                       is_spoiler, moderation_status, moderation_reason, created_at
                FROM room_messages
                WHERE room_id = ? AND moderation_status != 'removed'
                ORDER BY seq DESC LIMIT 80
                """,
                (room_id,),
            )
        ).fetchall()
    messages = [_format_room_msg(r) for r in reversed(msg_rows)]
    latest_seq = messages[-1]["seq"] if messages else 0
    return {"room": room_payload, "messages": messages, "latest_seq": latest_seq}


@app.get("/api/rooms/{room_id}/messages")
async def get_live_room_messages(
    room_id: str,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    async with get_db() as db:
        row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        if row is None:
            raise HTTPException(404, detail="Live room not found")
        msg_rows = await (
            await db.execute(
                """
                SELECT seq, room_id, request_id, user_id, username, role, text,
                       is_spoiler, moderation_status, moderation_reason, created_at
                FROM room_messages
                WHERE room_id = ? AND seq > ? AND moderation_status != 'removed'
                ORDER BY seq ASC LIMIT ?
                """,
                (room_id, after_seq, limit),
            )
        ).fetchall()
    messages = [_format_room_msg(r) for r in msg_rows]
    latest_seq = messages[-1]["seq"] if messages else after_seq
    return {"room_id": room_id, "messages": messages, "latest_seq": latest_seq}


async def _create_and_broadcast_room_message(
    *,
    room_id: str,
    user: dict[str, Any],
    text: str,
    request_id: str,
    is_spoiler: bool,
) -> tuple[dict[str, Any], bool]:
    cleaned = text.strip()
    if not cleaned:
        raise HTTPException(422, detail="Message cannot be empty")
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    async with get_db() as db:
        room = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        if room is None:
            raise HTTPException(404, detail="Live room not found")
        existing = await (
            await db.execute(
                """
                SELECT seq, room_id, request_id, user_id, username, role, text,
                       is_spoiler, moderation_status, moderation_reason, created_at
                FROM room_messages
                WHERE room_id = ? AND request_id = ?
                """,
                (room_id, request_id),
            )
        ).fetchone()
        if existing is not None:
            return _format_room_msg(existing), True

        if room["status"] != "live":
            raise HTTPException(400, detail="Phòng chiếu đã kết thúc")

        slow_sec = int(room["slow_mode_seconds"] or 0)
        if slow_sec > 0 and user.get("role") not in {"operator", "admin"}:
            last_row = await (
                await db.execute(
                    "SELECT created_at FROM room_messages WHERE room_id = ? AND user_id = ? ORDER BY seq DESC LIMIT 1",
                    (room_id, user["id"]),
                )
            ).fetchone()
            if last_row and last_row["created_at"]:
                last_dt = parse_iso_datetime(str(last_row["created_at"]))
                if last_dt is not None:
                    elapsed = (now_dt - last_dt.astimezone(timezone.utc)).total_seconds()
                    if elapsed < slow_sec:
                        wait_s = max(1, int(slow_sec - elapsed + 0.99))
                        raise HTTPException(429, detail=f"Chế độ gửi chậm đang bật: vui lòng chờ {wait_s}s")

        auto_spoiler = bool(room["spoiler_filter_enabled"]) and _detect_room_spoiler(cleaned)
        final_spoiler = bool(is_spoiler or auto_spoiler)
        mod_status = "hidden_spoiler" if final_spoiler else "visible"
        mod_reason = "auto_spoiler" if auto_spoiler else ("author_spoiler" if is_spoiler else "")

        cur = await db.execute(
            """
            INSERT INTO room_messages (
                room_id, request_id, user_id, username, role, text,
                is_spoiler, moderation_status, moderation_reason, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                room_id,
                request_id,
                user["id"],
                user["username"],
                user["role"],
                cleaned,
                int(final_spoiler),
                mod_status,
                mod_reason,
                now_iso,
            ),
        )
        seq = int(cur.lastrowid)
        await db.commit()
        saved = await (
            await db.execute(
                """
                SELECT seq, room_id, request_id, user_id, username, role, text,
                       is_spoiler, moderation_status, moderation_reason, created_at
                FROM room_messages WHERE seq = ?
                """,
                (seq,),
            )
        ).fetchone()
    msg_payload = _format_room_msg(saved)
    await room_manager.broadcast(room_id, {"type": "room_message", "data": msg_payload})
    return msg_payload, False


@app.post("/api/rooms/{room_id}/messages")
async def post_live_room_message(room_id: str, body: LiveRoomChatRequest, request: Request) -> dict[str, Any]:
    msg, duplicate = await _create_and_broadcast_room_message(
        room_id=room_id,
        user=request.state.user,
        text=body.text,
        request_id=str(body.request_id),
        is_spoiler=body.is_spoiler,
    )
    return {"message": msg, "duplicate": duplicate}


@app.patch("/api/rooms/{room_id}/settings")
async def update_live_room_settings(room_id: str, body: LiveRoomSettingsRequest, request: Request) -> dict[str, Any]:
    user = request.state.user
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator access required")
    now_iso = utc_now_iso()
    async with get_db() as db:
        row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        if row is None:
            raise HTTPException(404, detail="Live room not found")
        next_status = body.status if body.status is not None else row["status"]
        next_slow = body.slow_mode_seconds if body.slow_mode_seconds is not None else int(row["slow_mode_seconds"] or 0)
        next_spoiler = int(body.spoiler_filter_enabled) if body.spoiler_filter_enabled is not None else int(row["spoiler_filter_enabled"])
        next_pin = None if body.clear_pin else (body.pinned_seq if body.pinned_seq is not None else row["pinned_seq"])
        await db.execute(
            """
            UPDATE live_rooms
            SET status = ?, slow_mode_seconds = ?, spoiler_filter_enabled = ?, pinned_seq = ?, updated_at = ?
            WHERE room_id = ?
            """,
            (next_status, next_slow, next_spoiler, next_pin, now_iso, room_id),
        )
        await db.commit()
        updated = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        payload = await _build_room_payload(db, updated)
    await room_manager.broadcast(room_id, {"type": "room_state", "data": payload})
    return payload


@app.post("/api/rooms/{room_id}/messages/{seq}/moderate")
async def moderate_live_room_message(
    room_id: str,
    seq: int,
    body: LiveRoomModerateRequest,
    request: Request,
) -> dict[str, Any]:
    user = request.state.user
    if user.get("role") not in {"operator", "admin"}:
        raise HTTPException(403, detail="Operator access required")
    now_iso = utc_now_iso()
    async with get_db() as db:
        msg = await (await db.execute("SELECT * FROM room_messages WHERE room_id = ? AND seq = ?", (room_id, seq))).fetchone()
        if msg is None:
            raise HTTPException(404, detail="Room message not found")
        if body.action == "pin":
            await db.execute(
                "UPDATE live_rooms SET pinned_seq = ?, updated_at = ? WHERE room_id = ?",
                (seq, now_iso, room_id),
            )
            await db.commit()
            room_row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
            room_payload = await _build_room_payload(db, room_row)
            await room_manager.broadcast(room_id, {"type": "room_state", "data": room_payload})
            return {"seq": seq, "action": "pin", "room": room_payload}

        if body.action == "mark_spoiler":
            await db.execute(
                "UPDATE room_messages SET is_spoiler = 1, moderation_status = 'hidden_spoiler', moderation_reason = ? WHERE room_id = ? AND seq = ?",
                (body.reason or "moderator_spoiler", room_id, seq),
            )
        elif body.action == "restore":
            await db.execute(
                "UPDATE room_messages SET is_spoiler = 0, moderation_status = 'visible', moderation_reason = '' WHERE room_id = ? AND seq = ?",
                (room_id, seq),
            )
        else:
            await db.execute(
                "UPDATE room_messages SET moderation_status = 'removed', moderation_reason = ? WHERE room_id = ? AND seq = ?",
                (body.reason or "moderator_removed", room_id, seq),
            )
            await db.execute(
                "UPDATE live_rooms SET pinned_seq = NULL, updated_at = ? WHERE room_id = ? AND pinned_seq = ?",
                (now_iso, room_id, seq),
            )
        await db.commit()
        updated_msg = await (await db.execute("SELECT * FROM room_messages WHERE room_id = ? AND seq = ?", (room_id, seq))).fetchone()
        room_row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        room_payload = await _build_room_payload(db, room_row)
    msg_out = _format_room_msg(updated_msg)
    await room_manager.broadcast(room_id, {"type": "room_moderated", "data": msg_out})
    await room_manager.broadcast(room_id, {"type": "room_state", "data": room_payload})
    return {"seq": seq, "action": body.action, "message": msg_out}


@app.websocket("/ws/rooms/{room_id}")
async def room_websocket_endpoint(websocket: WebSocket, room_id: str) -> None:
    """Real-time Watch Party WebSocket with catch-up replay from after_seq."""
    await websocket.accept()
    after_seq = int(websocket.query_params.get("after_seq") or 0)
    try:
        first_frame = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        token = first_frame
        if first_frame.lstrip().startswith("{"):
            parsed = json.loads(first_frame)
            token = str(parsed.get("token") or "")
            if "after_seq" in parsed:
                after_seq = int(parsed.get("after_seq") or 0)
        user = await get_current_user(f"Bearer {token}")
    except (HTTPException, TimeoutError, WebSocketDisconnect, ValueError, json.JSONDecodeError):
        with suppress(RuntimeError):
            await websocket.close(code=1008)
        return

    async with get_db() as db:
        await _ensure_default_live_rooms(db)
        room_row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
        if room_row is None:
            await websocket.close(code=1008)
            return
        room_manager.connect(room_id, websocket, int(user["id"]))
        room_payload = await _build_room_payload(db, room_row)
        catchup_rows = await (
            await db.execute(
                """
                SELECT seq, room_id, request_id, user_id, username, role, text,
                       is_spoiler, moderation_status, moderation_reason, created_at
                FROM room_messages
                WHERE room_id = ? AND seq > ? AND moderation_status != 'removed'
                ORDER BY seq ASC LIMIT 100
                """,
                (room_id, after_seq),
            )
        ).fetchall()

    await websocket.send_json({
        "type": "room_catchup",
        "data": {"room": room_payload, "messages": [_format_room_msg(r) for r in catchup_rows]},
    })
    await room_manager.broadcast(room_id, {"type": "room_state", "data": room_payload})

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except json.JSONDecodeError:
                continue
            ftype = frame.get("type")
            if ftype == "ping":
                await websocket.send_json({"type": "pong"})
            elif ftype == "chat":
                try:
                    req_id = str(UUID(str(frame.get("request_id") or uuid4())))
                    await _create_and_broadcast_room_message(
                        room_id=room_id,
                        user=user,
                        text=str(frame.get("text") or ""),
                        request_id=req_id,
                        is_spoiler=bool(frame.get("is_spoiler")),
                    )
                except HTTPException as exc:
                    await websocket.send_json({"type": "room_error", "data": {"status": exc.status_code, "detail": exc.detail}})
    except WebSocketDisconnect:
        room_manager.disconnect(room_id, websocket)
        async with get_db() as db:
            room_row = await (await db.execute("SELECT * FROM live_rooms WHERE room_id = ?", (room_id,))).fetchone()
            if room_row is not None:
                await room_manager.broadcast(room_id, {"type": "room_state", "data": await _build_room_payload(db, room_row)})


@app.websocket("/ws/dashboard")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Stream real-time events to connected Dashboard clients."""
    await websocket.accept()
    try:
        token = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        user = await get_current_user(f"Bearer {token}")
        if user["role"] not in {"operator", "admin"}:
            raise HTTPException(403)
    except (HTTPException, TimeoutError, WebSocketDisconnect):
        with suppress(RuntimeError):
            await websocket.close(code=1008)
        return
    manager.active_connections.append(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


@app.post("/mock/event")
async def post_mock_event(payload: MockEventPayload) -> dict[str, Any]:
    """Ingest a mock event into SQLite and broadcast it to the Dashboard."""
    record = await ingest_event(payload, infer_delivery=True)
    return {"status": "ingested", "data": record}


@app.post("/api/events")
async def post_official_event(payload: MockEventPayload) -> dict[str, Any]:
    """Ingest an official AI Engine result without auto-marking delivery_status as sent."""
    record = await ingest_event(payload, infer_delivery=False)
    return {"status": "ingested", "data": record}


@app.post("/api/chat/send")
async def send_chat_message(body: ChatSendRequest) -> dict[str, Any]:
    """Handle sending a follow-up viewer question (M3) or an Admin CSKH manual reply."""
    if body.mode == "viewer":
        return await run_demo_query(
            DemoQueryRequest(
                question=body.text,
                film_id=body.film_id,
                question_time=body.question_time,
                conversation_id=body.conversation_id,
                platform=body.platform,
            ),
            request_id=body.request_id,
        )

    msg_id = f"ADMIN_{uuid4().hex[:8]}"
    now = utc_now_iso()
    admin_event = MockEventPayload(
        message_id=msg_id,
        conversation_id=body.conversation_id,
        user_id=body.reviewed_by,
        channel=body.platform,
        text="",
        timestamp=now,
        action="reply",
        intent="human_support_reply",
        sentiment="neutral",
        confidence=1.0,
        reply_text=body.text.strip(),
        rag_sources=["Human_CSKH"],
        guardrail_passed=True,
        latency_ms=0,
        metadata={"sender_role": "admin", "reviewed_by": body.reviewed_by, "created_at": now},
    )
    return await ingest_event(admin_event, infer_delivery=False)


def _window_bounds(start_date: str | None, end_date: str | None) -> tuple[datetime | None, datetime | None]:
    """Parse the dashboard picker into timezone-aware bounds. Comment time is compared to these."""
    return (
        parse_iso_datetime(start_date) if start_date else None,
        parse_iso_datetime(end_date) if end_date else None,
    )


def _in_window(
    moment: datetime | None,
    start: datetime | None,
    end: datetime | None,
    *,
    end_exclusive: bool = False,
) -> bool:
    if start is None and end is None:
        return True
    if moment is None:
        return False
    if start is not None and moment < start:
        return False
    if end is not None and (moment >= end if end_exclusive else moment > end):
        return False
    return True


def _previous_bounds(
    start: datetime | None, end: datetime | None
) -> tuple[datetime | None, datetime | None]:
    """Equal-length window immediately before ``start``. The shared edge belongs to the current window."""
    if start is None or end is None or end < start:
        return None, None
    span = end - start
    if span.total_seconds() <= 0:
        return None, None
    return start - span, start


def _choose_grain(start_date: str | None, end_date: str | None) -> str:
    """Day buckets when the selected window is longer than 48 hours. Hour buckets otherwise."""
    start, end = _window_bounds(start_date, end_date)
    if start is not None and end is not None and (end - start) <= timedelta(hours=48):
        return "hour"
    return "day"


def _bucket_key(moment: datetime, grain: str) -> str:
    local = moment.astimezone(VN_TZ)
    if grain == "hour":
        return local.strftime("%Y-%m-%d %Hh")
    return local.strftime("%Y-%m-%d")


def _fill_day_buckets(
    timeline_map: dict[str, dict[str, Any]],
    start: datetime | None,
    end: datetime | None,
) -> None:
    """Draw every calendar day in the selected window so an empty hour series cannot hide the mass."""
    if start is None or end is None:
        return
    day = start.astimezone(VN_TZ).date()
    last = end.astimezone(VN_TZ).date()
    if (last - day).days > 400:
        return
    while day <= last:
        key = day.isoformat()
        timeline_map.setdefault(key, {"bucket": key, "total": 0, "replied": 0, "escalated": 0})
        day += timedelta(days=1)


def _change_pct(current: int, previous: int | None) -> int | None:
    if previous is None or previous <= 0:
        return None
    return round((current - previous) / previous * 100)


async def _escalation_window_counts(start_date: str | None, end_date: str | None) -> tuple[int, int]:
    """Escalation tickets in the comment-time window, and how many of those are still pending."""
    start, end = _window_bounds(start_date, end_date)
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT e.status, m.metadata_json, m.created_at AS msg_at
                FROM escalations e
                JOIN messages m ON e.message_id = m.message_id
                """
            )
        ).fetchall()
    tickets = pending = 0
    for row in rows:
        moment, _ = _message_moment(row["metadata_json"], row["msg_at"])
        if not _in_window(moment, start, end):
            continue
        tickets += 1
        if row["status"] == "pending":
            pending += 1
    return tickets, pending


def _build_date_clause(column: str, start_date: str | None, end_date: str | None) -> tuple[str, list[str]]:
    """Build parameterized SQL date range filter clauses."""
    clauses: list[str] = []
    params: list[str] = []
    if start_date:
        clauses.append(f"{column} >= ?")
        params.append(start_date)
    if end_date:
        clauses.append(f"{column} <= ?")
        params.append(end_date)
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


@app.get("/api/stats")
async def get_stats(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return aggregated metrics for Live Metrics. Counts use comment time, not ingest time."""
    start_dt, end_dt = _window_bounds(start_date, end_date)
    prev_start, prev_end = _previous_bounds(start_dt, end_dt)
    del_where, del_params = _build_date_clause("updated_at", start_date, end_date)

    async with get_db() as db:
        ai_rows = await (
            await db.execute(
                """
                SELECT a.action, a.confidence, a.guardrail_passed, a.latency_ms,
                       m.metadata_json, m.created_at AS msg_at
                FROM ai_results a
                JOIN messages m ON m.message_id = a.message_id
                WHERE a.intent != 'human_support_reply'
                """
            )
        ).fetchall()

        current_latency: list[float] = []
        reply_count = ignore_count = guardrail_blocked = 0
        high_confidence_replies = 0
        total_messages = 0
        previous_total = 0 if prev_start is not None else None
        for row in ai_rows:
            moment, _ = _message_moment(row["metadata_json"], row["msg_at"])
            in_current = _in_window(moment, start_dt, end_dt)
            in_previous = prev_start is not None and _in_window(moment, prev_start, prev_end, end_exclusive=True)
            if in_previous and previous_total is not None:
                previous_total += 1
            if not in_current:
                continue
            total_messages += 1
            action = row["action"]
            if action == "reply":
                reply_count += 1
                if float(row["confidence"] or 0) >= 0.8:
                    high_confidence_replies += 1
            elif action == "ignore":
                ignore_count += 1
            if not row["guardrail_passed"]:
                guardrail_blocked += 1
            current_latency.append(float(row["latency_ms"] or 0))

        current_latency.sort()
        p95_latency = current_latency[int(0.95 * (len(current_latency) - 1))] if current_latency else 0
        avg_latency = round(sum(current_latency) / len(current_latency), 1) if current_latency else 0.0

        del_cursor = await db.execute(
            f"""
            SELECT
                SUM(CASE WHEN status = 'sent' THEN 1 ELSE 0 END) AS sent_count,
                SUM(CASE WHEN status = 'retrying' THEN 1 ELSE 0 END) AS retrying_count,
                SUM(CASE WHEN status = 'dlq' THEN 1 ELSE 0 END) AS dlq_count
            FROM delivery_logs{del_where}
            """,
            tuple(del_params),
        )
        del_row = await del_cursor.fetchone()

    tickets, pending = await _escalation_window_counts(start_date, end_date)
    return {
        "total_messages": total_messages,
        "reply_count": reply_count,
        "ignore_count": ignore_count,
        "escalate_count": tickets,
        "high_confidence_replies": high_confidence_replies,
        "previous_total": previous_total,
        "total_change_pct": _change_pct(total_messages, previous_total),
        "guardrail_blocked": guardrail_blocked,
        "avg_latency_ms": avg_latency,
        "p95_latency_ms": p95_latency,
        "sent_count": del_row["sent_count"] or 0,
        "retrying_count": del_row["retrying_count"] or 0,
        "dlq_count": del_row["dlq_count"] or 0,
        "pending_escalations": pending,
    }


def _shape_stream_row(row: Any) -> dict[str, Any]:
    item = dict(row)
    item.pop("result_seq", None)
    item["raw_text"] = mask_pii(item.get("raw_text"))
    item["rag_sources"] = json.loads(item["rag_sources"] or "[]")
    item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
    item["guardrail_passed"] = bool(item["guardrail_passed"])
    item["track"] = json.loads(item["track"]) if item.get("track") else None
    return item


def _stream_query_active(*values: str | None) -> bool:
    for value in values:
        text = (value or "").strip().lower()
        if text and text != "all":
            return True
    return False


@app.get("/api/messages")
async def list_recent_messages(
    limit: int = Query(default=50, ge=1, le=500),
    page: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    q: str | None = Query(default=None),
    action: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    film: str | None = Query(default=None),
    episode: str | None = Query(default=None),
) -> list[dict[str, Any]] | dict[str, Any]:
    """Return processed messages joined with AI results.

    A plain ``limit`` stays a list for older callers. A date window, ``page``,
    ``offset``, or a stream filter returns ``{items, total, page, limit, offset, counts}``.
    ``action=reply`` is Tự trả lời, ``ignore`` is Bỏ qua, and ``escalate`` is
    Chờ hỗ trợ (the stored action, including tickets that are no longer pending).
    Search matches comment text, message id, conversation id, and film title.
    Staff replies are left out so the window matches the KPI comment corpus.
    """
    start_dt, end_dt = _window_bounds(start_date, end_date)
    querying = (
        page is not None
        or offset is not None
        or start_dt is not None
        or end_dt is not None
        or _stream_query_active(q, action, platform, sentiment, film, episode)
    )
    if not querying:
        date_filtered = start_dt is not None or end_dt is not None
        async with get_db() as db:
            cursor = await db.execute(
                f"""
                SELECT
                    m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                    a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                    a.rag_sources, a.guardrail_passed, a.latency_ms, a.created_at AS received_at,
                    (SELECT reference_json FROM track_imports i WHERE i.message_id = m.message_id
                     ORDER BY i.event_row_id DESC LIMIT 1) AS track,
                    d.status AS delivery_status, d.retry_count
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                LEFT JOIN delivery_logs d ON m.message_id = d.message_id
                ORDER BY a.id DESC
                {"" if date_filtered else "LIMIT ?"}
                """,
                () if date_filtered else (limit,),
            )
            rows = await cursor.fetchall()

        if date_filtered:
            matched = []
            for row in rows:
                moment, _ = _message_moment(row["metadata_json"], row["created_at"])
                if _in_window(moment, start_dt, end_dt):
                    matched.append((moment or datetime.min.replace(tzinfo=VN_TZ), row))
            matched.sort(key=lambda pair: pair[0], reverse=True)
            rows = [row for _, row in matched[:limit]]
        return [_shape_stream_row(row) for row in rows]

    action_filter = (action or "").strip().lower()
    if action_filter == "all":
        action_filter = ""
    platform_filter = (platform or "").strip().lower()
    if platform_filter == "all":
        platform_filter = ""
    sentiment_filter = (sentiment or "").strip().lower()
    if sentiment_filter == "all":
        sentiment_filter = ""
    film_needle = (film or "").strip().lower()
    if film_needle == "all":
        film_needle = ""
    episode_text = (episode or "").strip()
    episode_digits = re.search(r"\d{1,3}", episode_text) if episode_text else None
    target_episode = int(episode_digits.group(0)) if episode_digits else None
    q_needle = (q or "").strip().lower()

    async with get_db() as db:
        film_rows = await (await db.execute("SELECT film_id, title FROM kb_films")).fetchall()
        film_lookup = {
            str(r["film_id"]).strip().upper(): str(r["title"] or "").strip()
            for r in film_rows
            if r["film_id"]
        }
        rows = await (
            await db.execute(
                """
                SELECT
                    a.id AS result_seq,
                    m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                    a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                    a.rag_sources, a.guardrail_passed, a.latency_ms, a.created_at AS received_at,
                    (SELECT reference_json FROM track_imports i WHERE i.message_id = m.message_id
                     ORDER BY i.event_row_id DESC LIMIT 1) AS track,
                    d.status AS delivery_status, d.retry_count
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                LEFT JOIN delivery_logs d ON m.message_id = d.message_id
                WHERE a.intent != 'human_support_reply'
                """
            )
        ).fetchall()

    ranked: list[tuple[datetime, int, Any]] = []
    if not (episode_text and target_episode is None):
        for row in rows:
            moment, _ = _message_moment(row["metadata_json"], row["created_at"])
            if not _in_window(moment, start_dt, end_dt):
                continue
            if platform_filter and platform_filter not in str(row["channel"] or "").lower():
                continue
            sentiment_value = str(row["sentiment"] or "neutral").strip().lower()
            if sentiment_filter and sentiment_value != sentiment_filter:
                continue
            raw_text = str(row["raw_text"] or "")
            if target_episode is not None:
                episode_found = _EPISODE_EXTRACT_RE.search(raw_text)
                if episode_found is None or int(episode_found.group(1)) != target_episode:
                    continue
            try:
                meta = json.loads(row["metadata_json"] or "{}")
            except json.JSONDecodeError:
                meta = {}
            film_id = str(meta.get("film_id") or "").strip()
            film_title = film_lookup.get(film_id.upper(), "") or str(meta.get("film_title") or "").strip()
            if film_needle and film_needle not in film_id.lower() and film_needle not in film_title.lower():
                continue
            if not _stream_search_hit(
                q_needle,
                raw_text=raw_text,
                masked_text=mask_pii(raw_text),
                message_id=str(row["message_id"] or ""),
                conversation_id=str(row["conversation_id"] or ""),
                film_id=film_id,
                film_title=film_title,
            ):
                continue
            ranked.append((moment or datetime.min.replace(tzinfo=VN_TZ), int(row["result_seq"] or 0), row))
    ranked.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)

    counts = {"all": len(ranked), "reply": 0, "ignore": 0, "escalate": 0}
    matched_rows: list[Any] = []
    for _, _, row in ranked:
        act = str(row["action"] or "").strip().lower()
        if act in counts:
            counts[act] += 1
        if action_filter and act != action_filter:
            continue
        matched_rows.append(row)

    if page is not None:
        start = (page - 1) * limit
    elif offset is not None:
        start = offset
    else:
        start = 0
    page_number = page if page is not None else (start // limit) + 1
    page_rows = matched_rows[start : start + limit]
    return {
        "items": [_shape_stream_row(row) for row in page_rows],
        "total": len(matched_rows),
        "page": page_number,
        "limit": limit,
        "offset": start,
        "counts": counts,
    }


def _build_conversation_threads(rows: list[Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Group message+AI rows by conversation_id and compute thread stats."""
    grouped: dict[str, dict[str, Any]] = {}
    latest_seq: dict[str, int] = {}
    users_by_conv: dict[str, set[str]] = {}
    for row in rows:
        item = dict(row)
        seq = item.pop("result_seq")
        item["raw_text"] = mask_pii(item.get("raw_text"))
        item["rag_sources"] = json.loads(item["rag_sources"] or "[]")
        item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
        item["guardrail_passed"] = bool(item["guardrail_passed"])
        conv_id = item["conversation_id"]
        if conv_id not in grouped:
            grouped[conv_id] = {
                "conversation_id": conv_id,
                "user_id": item["user_id"],
                "channel": item["channel"],
                "film_id": item["metadata"].get("film_id"),
                "user_count": 0,
                "message_count": 0,
                "reply_count": 0,
                "escalate_count": 0,
                "ignore_count": 0,
                "messages": [],
            }
            users_by_conv[conv_id] = set()
        elif not grouped[conv_id]["film_id"] and item["metadata"].get("film_id"):
            grouped[conv_id]["film_id"] = item["metadata"].get("film_id")

        if item["intent"] != "human_support_reply" and item["user_id"]:
            users_by_conv[conv_id].add(item["user_id"])

        action = item.get("action")
        grouped[conv_id]["message_count"] += 1
        if action == "reply":
            grouped[conv_id]["reply_count"] += 1
        elif action == "escalate":
            grouped[conv_id]["escalate_count"] += 1
        elif action == "ignore":
            grouped[conv_id]["ignore_count"] += 1

        grouped[conv_id]["messages"].append((seq, item))
        latest_seq[conv_id] = max(latest_seq.get(conv_id, 0), seq)

    threads: list[dict[str, Any]] = []
    for conv_id, thread in grouped.items():
        ordered = sorted(
            thread["messages"],
            key=lambda pair: (
                parse_iso_datetime(pair[1]["metadata"].get("created_at") or pair[1].get("created_at"))
                or datetime.min.replace(tzinfo=VN_TZ),
                pair[0],
            ),
        )
        thread["messages"] = [pair[1] for pair in ordered]
        thread["user_count"] = len(users_by_conv[conv_id])
        threads.append(thread)

    threads.sort(key=lambda t: latest_seq[t["conversation_id"]], reverse=True)
    return threads, latest_seq


@app.get("/api/conversations")
async def list_conversations(
    limit: int = Query(default=60, ge=1, le=200),
    q: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    action: str | None = Query(default=None),
    multi_turn_only: bool = Query(default=False),
    post_only: bool = Query(default=False),
) -> list[dict[str, Any]]:
    """Return messages grouped by conversation_id with server-side filtering across all threads."""
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT
                    a.id AS result_seq,
                    m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                    a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                    a.rag_sources, a.guardrail_passed, a.latency_ms, a.created_at AS received_at
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                ORDER BY a.id ASC
                """
            )
        ).fetchall()

    threads, _ = _build_conversation_threads(rows)
    needle = q.strip().lower() if q else ""
    channel_filter = channel.strip().lower() if channel and channel != "all" else ""
    action_filter = action.strip().lower() if action and action != "all" else ""

    filtered: list[dict[str, Any]] = []
    for thread in threads:
        if channel_filter and channel_filter not in (thread.get("channel") or "").lower():
            continue
        if multi_turn_only and thread["message_count"] < 2:
            continue
        if post_only and not thread["conversation_id"].upper().startswith("POST"):
            continue
        if action_filter and not any(m.get("action") == action_filter for m in thread["messages"]):
            continue
        if needle:
            hay_parts = [
                thread["conversation_id"],
                thread.get("user_id") or "",
                thread.get("film_id") or "",
                *(m.get("raw_text") or "" for m in thread["messages"]),
                *(m.get("reply_text") or "" for m in thread["messages"]),
                *(m.get("user_id") or "" for m in thread["messages"]),
                *(m.get("message_id") or "" for m in thread["messages"]),
            ]
            if not any(needle in part.lower() for part in hay_parts):
                continue
        filtered.append(thread)
        if len(filtered) >= limit:
            break
    return filtered


@app.get("/api/conversations/{conversation_id}")
async def get_conversation_detail(conversation_id: str) -> dict[str, Any]:
    """Return a single conversation thread with all of its messages in chronological order."""
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT
                    a.id AS result_seq,
                    m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                    a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                    a.rag_sources, a.guardrail_passed, a.latency_ms, a.created_at AS received_at
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                WHERE m.conversation_id = ?
                ORDER BY a.id ASC
                """,
                (conversation_id,),
            )
        ).fetchall()

    if not rows:
        raise HTTPException(status_code=404, detail=f"Conversation {conversation_id} not found")
    threads, _ = _build_conversation_threads(rows)
    return threads[0]


@app.get("/api/escalations")
async def list_escalations(
    status: str = Query(default="pending"),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    """Return escalation tickets filtered by status. Dates use the comment clock, same as the live cards."""
    query = """
        SELECT
            e.id, e.message_id, e.reason, e.status, e.human_reply, e.reviewed_by, e.reviewed_at, e.created_at,
            m.channel, m.user_id, m.raw_text, m.metadata_json, m.created_at AS comment_at,
            a.intent, a.sentiment, a.confidence, a.reply_text AS ai_draft_reply, a.rag_sources
        FROM escalations e
        JOIN messages m ON e.message_id = m.message_id
        JOIN ai_results a ON e.message_id = a.message_id
    """
    params: tuple[Any, ...] = ()
    if status == "approved":
        query += " WHERE e.status IN ('approved', 'edited_sent')"
    elif status != "all":
        query += " WHERE e.status = ?"
        params = (status,)
    query += " ORDER BY e.id DESC"

    async with get_db() as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()

    start_dt, end_dt = _window_bounds(start_date, end_date)
    items = []
    for row in rows:
        moment, raw_ts = _message_moment(row["metadata_json"], row["comment_at"])
        if not _in_window(moment, start_dt, end_dt):
            continue
        item = dict(row)
        item.pop("metadata_json", None)
        item.pop("comment_at", None)
        item["created_at"] = raw_ts or item.get("created_at")
        item["raw_text"] = mask_pii(item.get("raw_text"))
        item["rag_sources"] = json.loads(item["rag_sources"] or "[]")
        items.append(item)
    return items


@app.post("/api/escalations/{escalation_id}/resolve")
async def resolve_escalation(escalation_id: int, body: ResolveEscalationRequest) -> dict[str, Any]:
    """Approve, edit-and-send, or dismiss an escalation ticket."""
    now = utc_now_iso()
    async with get_db() as db:
        cursor = await db.execute("SELECT id, message_id FROM escalations WHERE id = ?", (escalation_id,))
        row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Escalation {escalation_id} not found")

        await db.execute(
            """
            UPDATE escalations
            SET status = ?, human_reply = ?, reviewed_by = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (body.status, body.human_reply, body.reviewed_by, now, escalation_id),
        )
        await db.commit()

    resolved_payload = {
        "id": escalation_id,
        "message_id": row["message_id"],
        "status": body.status,
        "human_reply": body.human_reply,
        "reviewed_by": body.reviewed_by,
        "reviewed_at": now,
    }
    await manager.broadcast({"type": "escalation_resolved", "data": resolved_payload})
    return {"status": "resolved", "data": resolved_payload}


@app.get("/api/delivery-logs")
async def list_delivery_logs(status: str = Query(default="all")) -> list[dict[str, Any]]:
    """Return delivery retry and DLQ logs for the System Health tab."""
    query = """
        SELECT d.id, d.message_id, d.status, d.retry_count, d.last_error, d.updated_at,
               m.channel, m.raw_text
        FROM delivery_logs d
        JOIN messages m ON d.message_id = m.message_id
    """
    params: tuple[Any, ...] = ()
    if status != "all":
        query += " WHERE d.status = ?"
        params = (status,)
    query += " ORDER BY d.id DESC LIMIT 100"

    async with get_db() as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()

    return [{**dict(row), "raw_text": mask_pii(row["raw_text"])} for row in rows]


@app.post("/api/auth/register")
async def register_user(body: RegisterRequest, request: Request) -> dict[str, Any]:
    """Register a viewer account enforcing the password policy."""
    validate_password_strength(body.password)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    expires_at = (now_dt + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    password_hash = hash_password(body.password)
    raw_token = secrets.token_urlsafe(32)
    token_digest = hash_token(raw_token)
    user_agent = (request.headers.get("user-agent") or "")[:120]

    clean_email = body.email.strip().lower()
    derived_handle = re.sub(r"[^a-zA-Z0-9_.-]", "", clean_email.split("@")[0])[:30] or "operator"
    username = body.username or f"{derived_handle}_{secrets.token_hex(2)}"
    full_name = f"{body.first_name.strip()} {body.last_name.strip()}".strip()

    async with get_db() as db:
        existing = await (
            await db.execute(
                "SELECT id FROM users WHERE username = ? OR lower(email) = ?",
                (username, clean_email),
            )
        ).fetchone()
        if existing is not None:
            raise HTTPException(status_code=409, detail="Email hoặc tên đăng nhập đã được sử dụng")

        cursor = await db.execute(
            """
            INSERT INTO users (username, email, password_hash, role, bio, links_json, created_at)
            VALUES (?, ?, ?, 'viewer', ?, '[]', ?)
            """,
            (username, clean_email, password_hash, full_name, now),
        )
        user_id = cursor.lastrowid
        await db.execute(
            "INSERT INTO sessions (token_hash, user_id, user_agent, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
            (token_digest, user_id, user_agent, expires_at, now),
        )
        await db.execute(
            """
            INSERT INTO ai_configs (user_id, provider, model_name, api_keys_json, active_key_index, local_endpoint, updated_at)
            VALUES (?, 'openai', 'gpt-4o-mini', '[]', 0, 'http://localhost:11434', ?)
            """,
            (user_id, now),
        )
        await db.commit()

    return {
        "token": raw_token,
        "expires_at": expires_at,
        "user": {
            "id": user_id,
            "username": username,
            "email": clean_email,
            "role": "viewer",
            "bio": full_name,
            "links": [],
        },
    }


@app.post("/api/auth/login")
async def login_user(body: LoginRequest, request: Request) -> dict[str, Any]:
    """Authenticate credentials (by username or email) with OWASP lockout and constant-time check."""
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    expires_at = (now_dt + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    user_agent = (request.headers.get("user-agent") or "")[:120]
    identifier = body.username.strip()

    async with get_db() as db:
        row = await (
            await db.execute(
                """
                SELECT id, username, email, password_hash, role, bio, links_json, failed_attempts, locked_until
                FROM users WHERE username = ? OR lower(email) = lower(?)
                """,
                (identifier, identifier),
            )
        ).fetchone()

        if row is not None and row["locked_until"] and row["locked_until"] > now:
            raise HTTPException(
                status_code=429,
                detail="Tài khoản tạm khóa 5 phút do đăng nhập sai quá 5 lần (OWASP Brute-force Protection)",
            )

        stored_hash = row["password_hash"] if row is not None else DUMMY_HASH
        is_valid = verify_password(body.password, stored_hash)

        if row is None or not is_valid:
            if row is not None:
                attempts = (row["failed_attempts"] or 0) + 1
                locked_until = (
                    (now_dt + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
                    if attempts >= MAX_FAILED_ATTEMPTS
                    else None
                )
                await db.execute(
                    "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
                    (attempts, locked_until, row["id"]),
                )
                await db.commit()
            raise HTTPException(status_code=401, detail="Tên đăng nhập hoặc mật khẩu không đúng")

        raw_token = secrets.token_urlsafe(32)
        token_digest = hash_token(raw_token)
        await db.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE id = ?",
            (row["id"],),
        )
        await db.execute(
            "INSERT INTO sessions (token_hash, user_id, user_agent, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
            (token_digest, row["id"], user_agent, expires_at, now),
        )
        await db.commit()

    return {
        "token": raw_token,
        "expires_at": expires_at,
        "user": {
            "id": row["id"],
            "username": row["username"],
            "email": row["email"],
            "role": row["role"],
            "bio": row["bio"],
            "links": json.loads(row["links_json"] or "[]"),
        },
    }


@app.post("/api/auth/logout")
async def logout_user(authorization: str | None = Header(default=None)) -> dict[str, str]:
    """Revoke the current session token on the server."""
    if authorization and authorization.startswith("Bearer "):
        token_digest = hash_token(authorization.removeprefix("Bearer ").strip())
        async with get_db() as db:
            await db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest,))
            await db.commit()
    return {"status": "logged_out"}


@app.post("/api/auth/logout-all")
async def logout_all_sessions(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, str]:
    """Revoke all active sessions for the authenticated user."""
    async with get_db() as db:
        await db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        await db.commit()
    return {"status": "all_sessions_revoked"}


@app.get("/api/auth/sessions")
async def list_active_sessions(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    """List active non-expired sessions for the authenticated user."""
    now = utc_now_iso()
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT substr(token_hash, 1, 10) AS session_id, user_agent, expires_at, created_at
                FROM sessions WHERE user_id = ? AND expires_at > ?
                ORDER BY created_at DESC
                """,
                (user["id"], now),
            )
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/auth/change-password")
async def change_password(
    body: ChangePasswordRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    """Verify current password, enforce complexity on new password, and revoke old sessions."""
    validate_password_strength(body.new_password)
    async with get_db() as db:
        row = await (
            await db.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],))
        ).fetchone()
        if row is None or not verify_password(body.current_password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Mật khẩu hiện tại không đúng")

        new_hash = hash_password(body.new_password)
        await db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user["id"]))
        await db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        await db.commit()
    return {"status": "password_updated"}


@app.get("/api/auth/me")
async def get_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Return the currently authenticated user profile."""
    return user


@app.put("/api/profile")
async def update_profile(
    body: ProfileUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Update operator public email, bio (max 160 chars), and up to 5 profile links."""
    cleaned_links = [link.strip() for link in body.links if link.strip()][:5]
    async with get_db() as db:
        await db.execute(
            "UPDATE users SET email = ?, bio = ?, links_json = ? WHERE id = ?",
            (body.email.strip(), body.bio.strip(), json.dumps(cleaned_links), user["id"]),
        )
        await db.commit()
        row = await (
            await db.execute(
                "SELECT id, username, email, role, bio, links_json, created_at FROM users WHERE id = ?",
                (user["id"],),
            )
        ).fetchone()
    result = dict(row)
    result["links"] = json.loads(result.pop("links_json", "[]") or "[]")
    return result


def _format_ai_config(row: Any) -> dict[str, Any]:
    raw_keys: list[str] = json.loads(row["api_keys_json"] or "[]")
    active_idx = row["active_key_index"] if raw_keys else 0
    if raw_keys and active_idx >= len(raw_keys):
        active_idx = 0
    return {
        "provider": row["provider"],
        "model_name": row["model_name"],
        "masked_keys": [mask_api_key(k) for k in raw_keys],
        "key_count": len(raw_keys),
        "active_key_index": active_idx,
        "active_key_masked": mask_api_key(raw_keys[active_idx]) if raw_keys else None,
        "local_endpoint": row["local_endpoint"],
        "updated_at": row["updated_at"],
    }


@app.get("/api/profile/ai-config")
async def get_ai_config(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Return the user's AI provider, masked key pool, and local endpoint settings."""
    async with get_db() as db:
        row = await (
            await db.execute("SELECT * FROM ai_configs WHERE user_id = ?", (user["id"],))
        ).fetchone()
        if row is None:
            now = utc_now_iso()
            await db.execute(
                """
                INSERT INTO ai_configs (user_id, provider, model_name, api_keys_json, active_key_index, local_endpoint, updated_at)
                VALUES (?, 'openai', 'gpt-4o-mini', '[]', 0, 'http://localhost:11434', ?)
                """,
                (user["id"], now),
            )
            await db.commit()
            row = await (
                await db.execute("SELECT * FROM ai_configs WHERE user_id = ?", (user["id"],))
            ).fetchone()
    return _format_ai_config(row)


@app.put("/api/profile/ai-config")
async def update_ai_config(
    body: AIConfigUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Update AI provider, model, key pool, or local AI endpoint."""
    now = utc_now_iso()
    async with get_db() as db:
        row = await (
            await db.execute("SELECT * FROM ai_configs WHERE user_id = ?", (user["id"],))
        ).fetchone()
        existing_keys: list[str] = json.loads(row["api_keys_json"] or "[]") if row else []
        cleaned_keys = (
            [k.strip() for k in body.api_keys if k.strip()]
            if body.api_keys is not None
            else existing_keys
        )

        await db.execute(
            """
            INSERT INTO ai_configs (user_id, provider, model_name, api_keys_json, active_key_index, local_endpoint, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                provider = excluded.provider,
                model_name = excluded.model_name,
                api_keys_json = excluded.api_keys_json,
                local_endpoint = excluded.local_endpoint,
                updated_at = excluded.updated_at
            """,
            (
                user["id"],
                body.provider,
                body.model_name,
                json.dumps(cleaned_keys),
                body.local_endpoint.rstrip("/"),
                now,
            ),
        )
        await db.commit()
        updated = await (
            await db.execute("SELECT * FROM ai_configs WHERE user_id = ?", (user["id"],))
        ).fetchone()
    return _format_ai_config(updated)


@app.post("/api/profile/ai-config/rotate-key")
async def rotate_api_key(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Rotate to the next API key in the user's configured key pool."""
    now = utc_now_iso()
    async with get_db() as db:
        row = await (
            await db.execute("SELECT * FROM ai_configs WHERE user_id = ?", (user["id"],))
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="AI config not found")
        keys: list[str] = json.loads(row["api_keys_json"] or "[]")
        if len(keys) < 2:
            raise HTTPException(status_code=400, detail="Cần ít nhất 2 API key trong pool để xoay")

        next_idx = (row["active_key_index"] + 1) % len(keys)
        await db.execute(
            "UPDATE ai_configs SET active_key_index = ?, updated_at = ? WHERE user_id = ?",
            (next_idx, now, user["id"]),
        )
        await db.commit()
        updated = await (
            await db.execute("SELECT * FROM ai_configs WHERE user_id = ?", (user["id"],))
        ).fetchone()
    return _format_ai_config(updated)


@app.post("/api/profile/ai-config/test-local")
async def test_local_ai(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Ping the configured local AI endpoint (e.g., Ollama /api/tags or /v1/models)."""
    async with get_db() as db:
        row = await (
            await db.execute("SELECT local_endpoint FROM ai_configs WHERE user_id = ?", (user["id"],))
        ).fetchone()
    endpoint = (row["local_endpoint"] if row else "http://localhost:11434").rstrip("/")

    async with httpx.AsyncClient(timeout=3.0) as client:
        for path in ("/api/tags", "/v1/models", "/health"):
            try:
                res = await client.get(f"{endpoint}{path}")
                if res.status_code == 200:
                    return {
                        "connected": True,
                        "endpoint": endpoint,
                        "probe_path": path,
                        "detail": "Kết nối Local AI thành công!",
                    }
            except Exception:
                continue

    return {
        "connected": False,
        "endpoint": endpoint,
        "probe_path": None,
        "detail": f"Không thể kết nối tới {endpoint} (Hãy chắc chắn Ollama/LocalAI đang bật)",
    }
