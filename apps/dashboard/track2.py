import json
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


OFFICIAL_URL = "wss://hackathon.devcare.io.vn/api/v1/ws/tracks/abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe"
PAGE_SIZE = 30


def event_summary(row_id, received_at, envelope):
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    content = payload.get("content") or payload.get("text")
    return {
        "id": row_id,
        "received_at": received_at,
        **{key: envelope.get(key) for key in (
            "run_id", "event_id", "business_event_id", "event_time", "sequence_number", "is_replay",
        )},
        **{key: payload.get(key) for key in (
            "message_id", "platform", "film_id", "conversation_id", "pipeline_stage", "topic",
            "sentiment", "priority",
        )},
        "content": content[:240] if isinstance(content, str) else None,
    }


def search_text(value):
    return unicodedata.normalize("NFC", str(value)).casefold()


def validate_url(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or any(c.isspace() for c in url):
        raise ValueError("Nhập URL WebSocket hợp lệ.")
    try:
        address = urlsplit(url)
        port = address.port
    except ValueError as error:
        raise ValueError("Địa chỉ hoặc cổng WebSocket không hợp lệ.") from error
    if not address.hostname or address.username is not None or address.fragment or port == 0:
        raise ValueError("URL cần có tên máy chủ và không chứa tài khoản hay fragment.")
    if address.scheme == "wss":
        return
    if address.scheme == "ws" and address.hostname in {"localhost", "127.0.0.1", "::1"}:
        return
    raise ValueError("Dùng wss:// cho BTC hoặc ws:// trên máy local.")


class TrackReceiver:
    def __init__(self, database, default_url=OFFICIAL_URL):
        validate_url(default_url)
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS track_events (
                    id INTEGER PRIMARY KEY,
                    source_url TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    envelope TEXT NOT NULL
                )
            """)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.url = default_url
        self.status = "idle"
        self.detail = ""
        self.session = {}
        self.count = 0

    def snapshot(self):
        with self.lock:
            return {
                "url": self.url, "status": self.status, "detail": self.detail,
                "session": dict(self.session), "count": self.count,
            }

    def page(self, before=None, query=""):
        needle = search_text(query)

        def matches(frame):
            envelope = json.loads(frame)
            payload = envelope.get("payload")
            if not isinstance(payload, dict):
                payload = {}
            values = [envelope.get(key) for key in ("event_id", "business_event_id", "run_id")]
            values.extend(payload.get(key) for key in (
                "content", "text", "message_id", "film_id", "conversation_id", "topic", "platform",
            ))
            return any(needle in search_text(value) for value in values if value is not None)

        with closing(sqlite3.connect(self.database)) as db:
            db.create_function("matches_query", 1, matches)
            conditions = []
            parameters = []
            if before is not None:
                conditions.append("id < ?")
                parameters.append(before)
            if needle:
                conditions.append("matches_query(envelope)")
            where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            rows = db.execute(
                f"SELECT id, received_at, envelope FROM track_events {where} ORDER BY id DESC LIMIT ?",
                (*parameters, PAGE_SIZE + 1),
            ).fetchall()
            total = db.execute("SELECT COUNT(*) FROM track_events").fetchone()[0]
        events = [event_summary(row_id, received, json.loads(frame))
                  for row_id, received, frame in rows[:PAGE_SIZE]]
        return {"events": events, "total": total, "more": len(rows) > PAGE_SIZE}

    def event(self, row_id):
        with closing(sqlite3.connect(self.database)) as db:
            row = db.execute(
                "SELECT received_at, envelope FROM track_events WHERE id = ?", (row_id,)
            ).fetchone()
        if row is not None:
            return {"id": row_id, "received_at": row[0], "envelope": json.loads(row[1])}

    def export_events(self):
        with closing(sqlite3.connect(self.database)) as db:
            for (frame,) in db.execute("SELECT envelope FROM track_events ORDER BY id"):
                yield json.dumps(json.loads(frame), ensure_ascii=False, separators=(",", ":")) + "\n"

    def start(self, url):
        validate_url(url)
        with self.lock:
            self.stop.set()
            stop = threading.Event()
            self.stop = stop
            self.url = url
            self.status = "connecting"
            self.detail = ""
            self.session = {}
            self.count = 0
        worker = threading.Thread(target=self._receive, args=(url, stop), daemon=True)
        worker.start()
        return worker

    def disconnect(self):
        with self.lock:
            self.stop.set()
            self.status = "idle"
            self.detail = ""
            self.session = {}

    def _status(self, stop, status, detail="", session=None):
        with self.lock:
            if not stop.is_set():
                self.status = status
                self.detail = detail
                if session is not None:
                    self.session = session

    def _persist(self, db, stop, url, frame):
        with self.lock:
            if stop.is_set():
                return
            received_at = datetime.now(timezone.utc).isoformat()
            with db:
                db.execute(
                    "INSERT INTO track_events (source_url, received_at, envelope) VALUES (?, ?, ?)",
                    (url, received_at, frame),
                )
            self.count += 1
            self.status = "receiving"
            self.detail = ""

    def _receive(self, url, stop):
        delay = 1
        try:
            with closing(sqlite3.connect(self.database, timeout=5)) as db:
                while not stop.is_set():
                    connected_at = None
                    try:
                        self._status(stop, "connecting", session={})
                        with connect(url, open_timeout=5, close_timeout=1, max_size=4 * 1024 * 1024) as socket:
                            connected_at = time.monotonic()
                            self._status(stop, "open")
                            while not stop.is_set():
                                try:
                                    frame = socket.recv(timeout=1)
                                except TimeoutError:
                                    continue
                                try:
                                    envelope = json.loads(frame)
                                except (ValueError, UnicodeError):
                                    self._status(stop, "error", "Máy chủ gửi bản tin JSON không hợp lệ.")
                                    continue
                                if not isinstance(envelope, dict):
                                    continue
                                kind = envelope.get("type")
                                if kind == "connection_established":
                                    fields = ("track_code", "track_id", "environment", "stream_mode", "authentication")
                                    session = {field: envelope[field] for field in fields if field in envelope}
                                    self._status(stop, "waiting", session=session)
                                elif kind == "event":
                                    if isinstance(frame, bytes):
                                        frame = frame.decode("utf-8-sig")
                                    self._persist(db, stop, url, frame)
                                elif kind == "error":
                                    detail = " ".join(str(envelope.get(field) or "") for field in ("code", "message"))
                                    self._status(stop, "error", detail.strip()[:300])
                    except (WebSocketException, OSError, ValueError) as error:
                        if connected_at is not None and time.monotonic() - connected_at > 20:
                            delay = 1
                        self._status(stop, "retrying", f"{type(error).__name__}. Thử lại sau {delay} giây.")
                        stop.wait(delay)
                        delay = min(delay * 2, 30)
        except sqlite3.Error as error:
            self._status(stop, "error", f"Lỗi lưu SQLite: {error}")
