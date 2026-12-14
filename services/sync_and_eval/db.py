"""Async SQLite database layer for the Synapse Dashboard and Evaluation service."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import AsyncIterator

import aiosqlite
from services.streaming.review_store import REVIEW_SCHEMA
from .absa_schema import absa_migration_statements

DB_PATH = Path(os.getenv("SYNAPSE_DASHBOARD_DB") or Path(__file__).resolve().parent / "synapse.db")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS film_comment_reports (
    message_id TEXT NOT NULL REFERENCES messages(message_id),
    reporter_id INTEGER NOT NULL REFERENCES users(id),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    resolution TEXT NOT NULL DEFAULT '',
    reviewed_by TEXT,
    reviewed_at TEXT,
    PRIMARY KEY (message_id, reporter_id)
);
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    action TEXT NOT NULL CHECK(action IN ('reply', 'ignore', 'escalate')),
    intent TEXT NOT NULL,
    sentiment TEXT NOT NULL,
    confidence REAL NOT NULL,
    reply_text TEXT NOT NULL DEFAULT '',
    rag_sources TEXT NOT NULL DEFAULT '[]',
    guardrail_passed INTEGER NOT NULL DEFAULT 1,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS escalations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'approved', 'edited_sent', 'dismissed')),
    human_reply TEXT,
    reviewed_by TEXT,
    reviewed_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS delivery_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK(status IN ('sent', 'retrying', 'dlq')),
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (message_id) REFERENCES messages(message_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'operator',
    bio TEXT NOT NULL DEFAULT '',
    links_json TEXT NOT NULL DEFAULT '[]',
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    user_agent TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ai_configs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    provider TEXT NOT NULL DEFAULT 'openai',
    model_name TEXT NOT NULL DEFAULT 'gpt-4o-mini',
    api_keys_json TEXT NOT NULL DEFAULT '[]',
    active_key_index INTEGER NOT NULL DEFAULT 0,
    local_endpoint TEXT NOT NULL DEFAULT 'http://localhost:11434',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS raw_wss_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT,
    sequence_number INTEGER,
    business_event_id TEXT,
    event_time TEXT,
    pipeline_stage TEXT,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'RECEIVED',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_business_events (
    business_event_id TEXT PRIMARY KEY,
    first_event_id TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_films (
    film_id TEXT PRIMARY KEY,
    title TEXT,
    content_type TEXT,
    genre TEXT,
    subgenre TEXT,
    language TEXT,
    origin_country TEXT,
    age_rating TEXT,
    release_at TEXT,
    runtime_minutes TEXT,
    synopsis TEXT,
    access_tier TEXT,
    status TEXT
);

CREATE TABLE IF NOT EXISTS kb_episodes (
    episode_id TEXT PRIMARY KEY,
    film_id TEXT,
    season TEXT,
    episode_number TEXT,
    episode_title TEXT,
    runtime_minutes TEXT,
    available_from TEXT,
    is_finale TEXT
);

CREATE TABLE IF NOT EXISTS kb_schedule_history (
    schedule_id TEXT PRIMARY KEY,
    film_id TEXT,
    episode_id TEXT,
    announced_at TEXT,
    scheduled_release_at TEXT,
    valid_from TEXT,
    valid_to TEXT,
    channel TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS kb_knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT,
    category TEXT,
    topic TEXT,
    title TEXT,
    sub_title TEXT,
    content TEXT,
    text TEXT,
    urls TEXT,
    film_id TEXT,
    valid_from TEXT,
    valid_to TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS kb_qa (
    stt TEXT PRIMARY KEY,
    question TEXT,
    answer TEXT
);

CREATE TABLE IF NOT EXISTS kb_brand_policy (
    policy_id TEXT PRIMARY KEY,
    policy_group TEXT,
    rule TEXT,
    severity TEXT,
    example TEXT,
    effective_from TEXT
);

CREATE TABLE IF NOT EXISTS kb_automation_policy (
    rule_id TEXT PRIMARY KEY,
    rule_type TEXT,
    condition TEXT,
    action TEXT,
    setting_value TEXT,
    comment TEXT
);

CREATE TABLE IF NOT EXISTS kb_social_profiles (
    social_user_id TEXT PRIMARY KEY,
    platform TEXT,
    display_alias TEXT,
    profile_created_at TEXT,
    is_brand_account TEXT,
    moderation_note TEXT
);

CREATE INDEX IF NOT EXISTS idx_ai_results_action ON ai_results(action);
CREATE INDEX IF NOT EXISTS idx_ai_results_created_at ON ai_results(created_at);
CREATE INDEX IF NOT EXISTS idx_messages_created_at ON messages(created_at);

CREATE TABLE IF NOT EXISTS track_imports (
    source TEXT NOT NULL,
    event_row_id INTEGER NOT NULL,
    message_id TEXT,
    reference_json TEXT,
    PRIMARY KEY (source, event_row_id)
);
CREATE INDEX IF NOT EXISTS idx_track_imports_message ON track_imports(message_id, event_row_id DESC);
CREATE INDEX IF NOT EXISTS idx_escalations_status ON escalations(status);
CREATE INDEX IF NOT EXISTS idx_delivery_logs_status ON delivery_logs(status);
CREATE INDEX IF NOT EXISTS idx_raw_wss_business_id ON raw_wss_events(business_event_id);
CREATE INDEX IF NOT EXISTS idx_raw_wss_stage ON raw_wss_events(pipeline_stage);
CREATE INDEX IF NOT EXISTS idx_kb_knowledge_film ON kb_knowledge(film_id);
CREATE INDEX IF NOT EXISTS idx_kb_knowledge_valid ON kb_knowledge(valid_from, valid_to);
CREATE INDEX IF NOT EXISTS idx_kb_schedule_film ON kb_schedule_history(film_id);
CREATE INDEX IF NOT EXISTS idx_kb_episodes_film ON kb_episodes(film_id);

CREATE TABLE IF NOT EXISTS comment_sentiment_analyses (
    message_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    film_id TEXT,
    content_version INTEGER NOT NULL DEFAULT 1,
    analysis_version TEXT NOT NULL,
    parent_id TEXT,
    parent_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('labeled', 'uncertain', 'pending', 'skipped')),
    routing TEXT NOT NULL,
    intents_json TEXT NOT NULL DEFAULT '[]',
    opinions_json TEXT NOT NULL DEFAULT '[]',
    has_film_praise INTEGER NOT NULL DEFAULT 0,
    has_overall_praise INTEGER NOT NULL DEFAULT 0,
    has_playback_issue INTEGER NOT NULL DEFAULT 0,
    confidence REAL NOT NULL DEFAULT 0.0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    human_verified INTEGER NOT NULL DEFAULT 0,
    reviewed_by TEXT,
    reviewed_at TEXT,
    initial_routing TEXT NOT NULL DEFAULT '',
    router_score REAL,
    local_pred_json TEXT,
    teacher_pred_json TEXT,
    disagreement INTEGER NOT NULL DEFAULT 0,
    consumed_by_run_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comment_absa_film_src ON comment_sentiment_analyses(film_id, source, status);

CREATE TABLE IF NOT EXISTS absa_retrain_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('running', 'skipped', 'rejected', 'promoted', 'failed')),
    unconsumed_gold_count INTEGER NOT NULL DEFAULT 0,
    unconsumed_silver_count INTEGER NOT NULL DEFAULT 0,
    candidate_model_dir TEXT,
    candidate_router_path TEXT,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS absa_jobs (
    job_id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    source TEXT NOT NULL,
    film_id TEXT,
    text TEXT NOT NULL,
    parent_id TEXT,
    parent_text TEXT NOT NULL DEFAULT '',
    content_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    allow_llm INTEGER,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued', 'processing', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TEXT NOT NULL,
    last_error TEXT,
    created_job_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_absa_jobs_msg_ver ON absa_jobs(message_id, content_version);
CREATE INDEX IF NOT EXISTS idx_absa_jobs_status_avail ON absa_jobs(status, available_at, job_id);

CREATE TABLE IF NOT EXISTS comment_public_replies (
    message_id TEXT PRIMARY KEY REFERENCES messages(message_id) ON DELETE CASCADE,
    film_id TEXT NOT NULL,
    content_version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'skipped'
        CHECK(status IN ('pending', 'published', 'skipped', 'handoff', 'hidden')),
    reply_text TEXT NOT NULL DEFAULT '',
    rag_sources_json TEXT NOT NULL DEFAULT '[]',
    needs_private_support INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS film_playback_alerts (
    alert_id INTEGER PRIMARY KEY,
    film_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','cleared')),
    opened_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    cleared_at TEXT,
    seen_at TEXT,
    viewer_count INTEGER NOT NULL,
    evidence_json TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_playback_one_active ON film_playback_alerts(film_id) WHERE status='active';

CREATE TABLE IF NOT EXISTS viewer_watch_state (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    film_id TEXT NOT NULL,
    saved INTEGER NOT NULL DEFAULT 0,
    position_seconds REAL NOT NULL DEFAULT 0.0,
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, film_id)
);

CREATE TABLE IF NOT EXISTS live_rooms (
    room_id TEXT PRIMARY KEY,
    film_id TEXT NOT NULL,
    title TEXT NOT NULL,
    host_user_id INTEGER REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'live' CHECK(status IN ('live', 'ended')),
    slow_mode_seconds INTEGER NOT NULL DEFAULT 0,
    spoiler_filter_enabled INTEGER NOT NULL DEFAULT 1,
    pinned_seq INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS room_messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT NOT NULL REFERENCES live_rooms(room_id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    username TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    text TEXT NOT NULL,
    is_spoiler INTEGER NOT NULL DEFAULT 0,
    moderation_status TEXT NOT NULL DEFAULT 'visible'
        CHECK(moderation_status IN ('visible', 'hidden_spoiler', 'pending_review', 'removed')),
    moderation_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (room_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_room_messages_room_seq ON room_messages(room_id, seq);
"""


async def init_db(db_path: Path | None = None) -> None:
    """Initialize SQLite tables, migrate missing columns, and enable WAL mode."""
    target = db_path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(target) as db:
        await db.executescript(SCHEMA_SQL)
        # Serialize column checks and ALTERs with the nightly SQLite writer.
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(REVIEW_SCHEMA)
        # Lightweight column migration for existing local DBs
        user_cols = {
            row[1] for row in await (await db.execute("PRAGMA table_info(users)")).fetchall()
        }
        msg_cols = {
            row[1] for row in await (await db.execute("PRAGMA table_info(messages)")).fetchall()
        }
        if "metadata_json" not in msg_cols:
            await db.execute("ALTER TABLE messages ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'")
        if "content_version" not in msg_cols:
            await db.execute("ALTER TABLE messages ADD COLUMN content_version INTEGER NOT NULL DEFAULT 1")
        if "updated_at" not in msg_cols:
            await db.execute("ALTER TABLE messages ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
        for col, sql in (
            ("is_spoiler", "ALTER TABLE messages ADD COLUMN is_spoiler INTEGER NOT NULL DEFAULT 0"),
            ("moderation_status", "ALTER TABLE messages ADD COLUMN moderation_status TEXT NOT NULL DEFAULT 'visible'"),
            ("moderation_reason", "ALTER TABLE messages ADD COLUMN moderation_reason TEXT NOT NULL DEFAULT ''"),
            ("moderated_by", "ALTER TABLE messages ADD COLUMN moderated_by TEXT"),
            ("moderated_at", "ALTER TABLE messages ADD COLUMN moderated_at TEXT"),
        ):
            if col not in msg_cols:
                await db.execute(sql)
        report_cols = {
            row[1] for row in await (await db.execute("PRAGMA table_info(film_comment_reports)")).fetchall()
        }
        for col, sql in (
            ("status", "ALTER TABLE film_comment_reports ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'"),
            ("resolution", "ALTER TABLE film_comment_reports ADD COLUMN resolution TEXT NOT NULL DEFAULT ''"),
            ("reviewed_by", "ALTER TABLE film_comment_reports ADD COLUMN reviewed_by TEXT"),
            ("reviewed_at", "ALTER TABLE film_comment_reports ADD COLUMN reviewed_at TEXT"),
        ):
            if col not in report_cols:
                await db.execute(sql)
        absa_cols = {
            row[1] for row in await (await db.execute("PRAGMA table_info(comment_sentiment_analyses)")).fetchall()
        }
        for sql in absa_migration_statements(absa_cols):
            await db.execute(sql)
        migrations = [
            ("bio", "ALTER TABLE users ADD COLUMN bio TEXT NOT NULL DEFAULT ''"),
            ("links_json", "ALTER TABLE users ADD COLUMN links_json TEXT NOT NULL DEFAULT '[]'"),
            ("failed_attempts", "ALTER TABLE users ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0"),
            ("locked_until", "ALTER TABLE users ADD COLUMN locked_until TEXT"),
        ]
        for col, sql in migrations:
            if col not in user_cols:
                await db.execute(sql)

        sess_cols = {
            row[1] for row in await (await db.execute("PRAGMA table_info(sessions)")).fetchall()
        }
        if "token_hash" not in sess_cols:
            await db.execute("DROP TABLE IF EXISTS sessions")
            await db.execute(
                """
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    user_agent TEXT NOT NULL DEFAULT '',
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """
            )
        await db.commit()


@asynccontextmanager
async def get_db(db_path: Path | None = None) -> AsyncIterator[aiosqlite.Connection]:
    """Yield an async SQLite connection configured with Row factory and WAL mode."""
    target = db_path or DB_PATH
    db = await aiosqlite.connect(target)
    try:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA foreign_keys=ON;")
        yield db
    finally:
        await db.close()
