import json
import sqlite3
from contextlib import closing
from pathlib import Path


REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS tmdb_reviews (
    review_id TEXT PRIMARY KEY, film_id TEXT NOT NULL, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, sentiment TEXT NOT NULL, message_json TEXT NOT NULL
);
"""


def save_reviews(path, messages):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.execute(REVIEW_SCHEMA)
        for msg in messages:
            meta = msg["metadata"]
            db.execute("""
                INSERT INTO tmdb_reviews VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(review_id) DO UPDATE SET
                    updated_at=excluded.updated_at, sentiment=excluded.sentiment,
                    message_json=excluded.message_json
                WHERE julianday(excluded.updated_at) >= julianday(tmdb_reviews.updated_at)
                  AND excluded.message_json != tmdb_reviews.message_json
            """, (msg["message_id"], meta["film_id"], msg["timestamp"], meta["updated_at"],
                  meta["classification"]["sentiment"], json.dumps(msg, ensure_ascii=False)))
        return db.total_changes
