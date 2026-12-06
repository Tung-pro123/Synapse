"""FastAPI backend for the Synapse Command Center Dashboard."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import httpx
from pydantic import BaseModel, Field

from services.sync_and_eval.db import get_db, init_db
from services.sync_and_eval.load_official_data import sync_if_excel_changed
from services.sync_and_eval.wss_ingestor import WssStreamManager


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

    provider: Literal["openai", "deepseek", "openrouter", "ollama_local"] = "openai"
    model_name: str = "gpt-4o-mini"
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

    async def connect(self, websocket: WebSocket) -> None:
        """Accept and register a new WebSocket client."""
        await websocket.accept()
        self.active_connections.append(websocket)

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


async def build_wss_status_payload() -> dict[str, Any]:
    """Combine SQLite ingestion counters with live WssStreamManager connection state."""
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

    return {
        "total_raw_events": raw_row["total_raw_events"] or 0,
        "analyzed_only_count": raw_row["analyzed_only_count"] or 0,
        "duplicate_ignored": raw_row["duplicate_ignored"] or 0,
        "unique_processed": proc_row["unique_processed"] or 0,
        "latest_sequence_number": raw_row["latest_sequence_number"] or 0,
        "last_event_time": raw_row["last_event_time"],
        **wss_manager.get_state(),
    }


async def _handle_live_wss_event(mapped: dict[str, Any], _fields: dict[str, Any]) -> None:
    """Ingest a mapped production WSS event, enrich via live Excel KB if needed, and broadcast."""
    await sync_if_excel_changed()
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
    """Broadcast updated WSS connection state to all connected dashboard clients."""
    status_payload = await build_wss_status_payload()
    await manager.broadcast({"type": "wss_status", "data": status_payload})


wss_manager = WssStreamManager(
    on_event=_handle_live_wss_event,
    on_state_change=_handle_wss_state_change,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize SQLite schema, sync official Excel data, and stop WSS stream on shutdown."""
    await init_db()
    await sync_if_excel_changed()
    yield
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
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.url.path.startswith(("/api/auth", "/api/profile")):
        response.headers["Cache-Control"] = "no-store"
    return response


async def ingest_event(event: MockEventPayload, infer_delivery: bool = True) -> dict[str, Any]:
    """Persist an incoming event to SQLite and broadcast it over WebSocket."""
    now = utc_now_iso()
    safe_user_id = event.user_id or "unknown"
    delivery_status = event.delivery_status
    if infer_delivery and delivery_status is None and event.action == "reply":
        delivery_status = "dlq" if event.retry_count >= 3 else ("retrying" if event.retry_count > 0 else "sent")

    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO messages (message_id, conversation_id, user_id, channel, raw_text, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                raw_text = excluded.raw_text,
                channel = excluded.channel,
                metadata_json = excluded.metadata_json
            """,
            (
                event.message_id,
                event.conversation_id,
                safe_user_id,
                event.channel,
                event.text,
                json.dumps(event.metadata, ensure_ascii=False),
                event.timestamp,
            ),
        )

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
                latency_ms = excluded.latency_ms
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
    record["delivery_status"] = delivery_status
    await manager.broadcast({"type": "new_event", "data": record})
    return record


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}


@app.get("/api/wss/status")
async def get_wss_status() -> dict[str, Any]:
    """Return ingestion statistics and live connection state from the production WSS stream."""
    return await build_wss_status_payload()


@app.post("/api/wss/connect")
async def connect_wss_stream(body: WssConnectRequest) -> dict[str, Any]:
    """Connect or switch the background production WebSocket ingestor to a new URL."""
    target_url = body.wss_url.strip()
    if not target_url.startswith(("ws://", "wss://")):
        raise HTTPException(
            status_code=400,
            detail="Địa chỉ WebSocket phải bắt đầu bằng ws:// hoặc wss://",
        )
    await wss_manager.start(target_url)
    return await build_wss_status_payload()


@app.post("/api/wss/disconnect")
async def disconnect_wss_stream() -> dict[str, Any]:
    """Stop the background production WebSocket ingestor."""
    await wss_manager.stop()
    return await build_wss_status_payload()


@app.get("/api/wss/logs")
async def get_wss_logs(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """Return raw WSS events, processed business events, and blocked duplicates."""
    async with get_db() as db:
        raw_rows = await (
            await db.execute(
                """
                SELECT event_id, run_id, sequence_number, business_event_id,
                       event_time, pipeline_stage, status, created_at
                FROM raw_wss_events
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        ).fetchall()

        proc_rows = await (
            await db.execute(
                """
                SELECT business_event_id, first_event_id, processed_at
                FROM processed_business_events
                ORDER BY processed_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        ).fetchall()

        dup_rows = await (
            await db.execute(
                """
                SELECT event_id, sequence_number, business_event_id, pipeline_stage, created_at
                FROM raw_wss_events
                WHERE status = 'DUPLICATE_IGNORED'
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        ).fetchall()

    return {
        "raw_events": [dict(r) for r in raw_rows],
        "processed_events": [dict(r) for r in proc_rows],
        "duplicates_blocked": [dict(r) for r in dup_rows],
    }


@app.get("/api/dataset/stats")
async def get_dataset_stats() -> dict[str, Any]:
    """Return row counts of loaded official BTC LumaPlay tables (auto-syncing Excel edits)."""
    await sync_if_excel_changed()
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
    """Force reload of official Excel workbooks into SQLite."""
    reloaded = await sync_if_excel_changed(force=True)
    stats = await get_dataset_stats()
    return {"reloaded": reloaded is not None, **stats}


async def _lookup_lumaplay_evidence(
    db: Any,
    q_text: str,
    film_id: str,
    q_time: str,
    conv_id: str,
) -> dict[str, Any]:
    """Shared time-filtered RAG lookup across Knowledge, Schedule_History, Brand_Policy, and QA."""
    q_lower = q_text.strip().lower()
    resolved_film_id = film_id.strip().upper()
    context_applied = False
    parent_msg_id = None

    # M3 Context resolution: if question refers to "tập đó" / "phim đó", inspect previous turn in conversation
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

    # Time-filtered Brand_Policy & QA fallback/enrichment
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


@app.post("/api/demo/query")
async def query_lumaplay_time_machine(body: DemoQueryRequest) -> dict[str, Any]:
    """Query official LumaPlay KB, Schedule_History, Brand_Policy & QA (auto-syncing Excel edits)."""
    await sync_if_excel_changed()
    q_text = body.question.strip()
    q_time = body.question_time.strip()
    conv_id = body.conversation_id or f"CONV_DEMO_{uuid4().hex[:6]}"
    film_id = body.film_id.strip().upper()

    async with get_db() as db:
        evidence = await _lookup_lumaplay_evidence(db, q_text, film_id, q_time, conv_id)

    action: Literal["reply", "ignore", "escalate"] = evidence["action"]
    msg_id = f"DEMO_{uuid4().hex[:8]}"
    event_payload = MockEventPayload(
        message_id=msg_id,
        conversation_id=conv_id,
        user_id="SOC_DEMO_ANON",
        channel=body.platform,
        text=q_text,
        timestamp=q_time,
        action=action,
        intent="schedule_inquiry" if evidence["has_schedule"] else "knowledge_inquiry",
        sentiment="neutral",
        confidence=evidence["confidence"],
        reply_text=evidence["answer"],
        rag_sources=evidence["source_codes"],
        guardrail_passed=action == "reply",
        latency_ms=45,
        escalation_reason=evidence["reason"],
        metadata={
            "film_id": evidence["film_id"] or None,
            "parent_message_id": evidence["parent_msg_id"],
            "context_applied": evidence["context_applied"],
            "created_at": q_time,
        },
    )
    saved = await ingest_event(event_payload)
    saved["context_applied"] = evidence["context_applied"]
    return saved


@app.websocket("/ws/dashboard")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Stream real-time events to connected Dashboard clients."""
    await manager.connect(websocket)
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
        return await query_lumaplay_time_machine(
            DemoQueryRequest(
                question=body.text,
                film_id=body.film_id,
                question_time=body.question_time,
                conversation_id=body.conversation_id,
                platform=body.platform,
            )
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
    """Return aggregated metrics for Live Metrics and System Health tabs."""
    ai_where, ai_params = _build_date_clause("created_at", start_date, end_date)
    del_where, del_params = _build_date_clause("updated_at", start_date, end_date)
    esc_where, esc_params = _build_date_clause("created_at", start_date, end_date)
    esc_filter = f"{esc_where} AND status = 'pending'" if esc_where else " WHERE status = 'pending'"

    async with get_db() as db:
        cursor = await db.execute(
            f"""
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN action = 'reply' THEN 1 ELSE 0 END) AS reply_count,
                SUM(CASE WHEN action = 'ignore' THEN 1 ELSE 0 END) AS ignore_count,
                SUM(CASE WHEN action = 'escalate' THEN 1 ELSE 0 END) AS escalate_count,
                SUM(CASE WHEN guardrail_passed = 0 THEN 1 ELSE 0 END) AS guardrail_blocked,
                COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
            FROM ai_results{ai_where}
            """,
            tuple(ai_params),
        )
        ai_row = await cursor.fetchone()

        lat_cursor = await db.execute(
            f"SELECT latency_ms FROM ai_results{ai_where} ORDER BY latency_ms ASC",
            tuple(ai_params),
        )
        latencies = [row["latency_ms"] for row in await lat_cursor.fetchall()]
        p95_latency = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0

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

        esc_cursor = await db.execute(
            f"SELECT COUNT(*) AS pending_escalations FROM escalations{esc_filter}",
            tuple(esc_params),
        )
        esc_row = await esc_cursor.fetchone()

    return {
        "total_messages": ai_row["total"] or 0,
        "reply_count": ai_row["reply_count"] or 0,
        "ignore_count": ai_row["ignore_count"] or 0,
        "escalate_count": ai_row["escalate_count"] or 0,
        "guardrail_blocked": ai_row["guardrail_blocked"] or 0,
        "avg_latency_ms": round(float(ai_row["avg_latency_ms"] or 0), 1),
        "p95_latency_ms": p95_latency,
        "sent_count": del_row["sent_count"] or 0,
        "retrying_count": del_row["retrying_count"] or 0,
        "dlq_count": del_row["dlq_count"] or 0,
        "pending_escalations": esc_row["pending_escalations"] or 0,
    }


@app.get("/api/messages")
async def list_recent_messages(
    limit: int = Query(default=50, ge=1, le=500),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    """Return recent processed messages joined with AI results."""
    msg_where, msg_params = _build_date_clause("a.created_at", start_date, end_date)
    async with get_db() as db:
        cursor = await db.execute(
            f"""
            SELECT
                m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                a.rag_sources, a.guardrail_passed, a.latency_ms,
                d.status AS delivery_status, d.retry_count
            FROM messages m
            JOIN ai_results a ON m.message_id = a.message_id
            LEFT JOIN delivery_logs d ON m.message_id = d.message_id
            {msg_where}
            ORDER BY a.id DESC
            LIMIT ?
            """,
            (*msg_params, limit),
        )
        rows = await cursor.fetchall()

    results = []
    for row in rows:
        item = dict(row)
        item["rag_sources"] = json.loads(item["rag_sources"] or "[]")
        item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
        item["guardrail_passed"] = bool(item["guardrail_passed"])
        results.append(item)
    return results


@app.get("/api/conversations")
async def list_conversations(limit: int = Query(default=30, ge=1, le=200)) -> list[dict[str, Any]]:
    """Return messages grouped by conversation_id for multi-turn M3 context view."""
    async with get_db() as db:
        rows = await (
            await db.execute(
                """
                SELECT
                    m.message_id, m.conversation_id, m.user_id, m.channel, m.raw_text, m.metadata_json, m.created_at,
                    a.action, a.intent, a.sentiment, a.confidence, a.reply_text,
                    a.rag_sources, a.guardrail_passed, a.latency_ms
                FROM messages m
                JOIN ai_results a ON m.message_id = a.message_id
                ORDER BY a.id ASC
                """
            )
        ).fetchall()

    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = dict(row)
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
                "messages": [],
            }
        grouped[conv_id]["messages"].append(item)

    threads = list(grouped.values())
    threads.reverse()
    return threads[:limit]


@app.get("/api/escalations")
async def list_escalations(status: str = Query(default="pending")) -> list[dict[str, Any]]:
    """Return escalation tickets filtered by status (or 'all')."""
    query = """
        SELECT
            e.id, e.message_id, e.reason, e.status, e.human_reply, e.reviewed_by, e.reviewed_at, e.created_at,
            m.channel, m.user_id, m.raw_text,
            a.intent, a.sentiment, a.confidence, a.reply_text AS ai_draft_reply, a.rag_sources
        FROM escalations e
        JOIN messages m ON e.message_id = m.message_id
        JOIN ai_results a ON e.message_id = a.message_id
    """
    params: tuple[Any, ...] = ()
    if status != "all":
        query += " WHERE e.status = ?"
        params = (status,)
    query += " ORDER BY e.id DESC"

    async with get_db() as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()

    items = []
    for row in rows:
        item = dict(row)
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

    return [dict(row) for row in rows]


@app.post("/api/auth/register")
async def register_user(body: RegisterRequest, request: Request) -> dict[str, Any]:
    """Register a new operator account enforcing OWASP password policy."""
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
            VALUES (?, ?, ?, 'operator', ?, '[]', ?)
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
            "role": "operator",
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
