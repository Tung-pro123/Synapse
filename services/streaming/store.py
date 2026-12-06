import json
import sqlite3
import threading
from pathlib import Path


class ResultStore:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=15, check_same_thread=False)
        self.lock = threading.Lock()
        self.connection.execute("PRAGMA busy_timeout = 15000")
        self.connection.execute("PRAGMA journal_mode = WAL")
        with self.connection:
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS results (
                    run_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    route TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (run_id, message_id)
                )
            """)

    def close(self):
        self.connection.close()

    def get(self, run_id, message_id):
        with self.lock:
            row = self.connection.execute(
                "SELECT route, payload FROM results WHERE run_id = ? AND message_id = ?",
                (run_id, message_id),
            ).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def save(self, run_id, route, payload):
        with self.lock, self.connection:
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO results VALUES (?, ?, ?, ?)",
                (run_id, payload["message_id"], route, json.dumps(payload, ensure_ascii=False)),
            )
        if cursor.rowcount == 1:
            return route, payload
        return self.get(run_id, payload["message_id"])

    def export(self, run_id, failures):
        operator = "=" if failures else "!="
        with self.lock:
            rows = self.connection.execute(
                f"SELECT payload FROM results WHERE run_id = ? AND route {operator} ? ORDER BY rowid",
                (run_id, "dlq"),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def counts(self, run_id):
        with self.lock:
            rows = self.connection.execute(
                "SELECT route, COUNT(*) FROM results WHERE run_id = ? GROUP BY route",
                (run_id,),
            ).fetchall()
        return dict(rows)
