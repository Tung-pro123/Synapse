"""Async SQLite database layer for the Synapse Dashboard and Evaluation service."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import AsyncIterator

import aiosqlite

DB_PATH = Path(os.getenv("SYNAPSE_DASHBOARD_DB") or Path(__file__).resolve().parent / "synapse.db")

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    raw_text TEXT NOT NULL,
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
"""


async def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    """Initialize SQLite tables, migrate missing columns, and enable WAL mode."""
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(SCHEMA_SQL)
        # Lightweight column migration for existing local DBs
        user_cols = {
            row[1] for row in await (await db.execute("PRAGMA table_info(users)")).fetchall()
        }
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
async def get_db(db_path: Path = DB_PATH) -> AsyncIterator[aiosqlite.Connection]:
    """Yield an async SQLite connection configured with Row factory and WAL mode."""
    db = await aiosqlite.connect(db_path)
    try:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA foreign_keys=ON;")
        yield db
    finally:
        await db.close()
