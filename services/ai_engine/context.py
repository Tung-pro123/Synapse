"""M3 Context Resolver: conversation history, coreference rewriting, and temporal extraction."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .kb import KnowledgeBase
from .feedback import film_feedback_question, film_review_sentiment
from .llm_client import RotatingLLMClient
from .trends import ranking_intent
from .text_utils import (
    VN_TZ,
    has_lumaplay_domain_signal,
    is_explicit_off_topic,
    mask_pii,
    parse_iso_datetime,
    strip_accents,
)

EPISODE_RE = re.compile(r"(?:\btập\b|\btap\b|\bep\.?)\s*(\d+)", re.IGNORECASE | re.UNICODE)
TIME_RE = re.compile(r"\b(\d{1,2})[:h](\d{2})\b")
DATE_DMY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")

COREFERENCE_TOKENS = (
    "tap do",
    "tap nay",
    "tap kia",
    "tap ay",
    "phim do",
    "phim nay",
    "lich do",
    "lich nay",
    "goi do",
    "goi nay",
    "chieu may gio",
    "may gio chieu",
    "khi nao chieu",
    "bao gio chieu",
    "phat song luc nao",
    "con tap do",
    "vay tap do",
    "cai kia",
    "phan do",
)
EPISODE_COREFERENCE_TOKENS = (
    "tap do",
    "tap nay",
    "tap kia",
    "tap ay",
    "con tap do",
    "vay tap do",
    "cai kia",
    "phan do",
)
NEXT_EP_TOKENS = ("tap sau", "tap tiep theo", "tap ke tiep", "tap ke")
PREV_EP_TOKENS = ("tap truoc", "tap vua roi")


@dataclass
class ConversationTurn:
    """Single resolved turn stored in ConversationMemory."""

    message_id: str
    content: str
    event_time: str
    film_id: str | None = None
    film_title: str | None = None
    episode_number: int | None = None
    intent: str | None = None
    answer: str | None = None
    user_id: str | None = None


@dataclass
class ResolvedContext:
    """Resolved entities, time bounds, and rewritten query for M1–M4."""

    message_id: str
    conversation_id: str
    parent_message_id: str | None
    raw_content: str
    rewritten_query: str
    as_of_time: datetime
    mentioned_time: datetime | None
    effective_query_time: datetime
    intent: str
    sentiment: str = "neutral"
    user_id: str | None = None
    is_brand_account: bool = False
    film_id: str | None = None
    film_title: str | None = None
    episode_number: int | None = None
    episode_id: str | None = None
    used_history: bool = False
    context_resolution: str = "rule"
    needs_clarification: bool = False
    ambiguity_reason: str | None = None
    candidate_films: list[dict[str, Any]] = field(default_factory=list)
    history_turns: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "conversation_id": self.conversation_id,
            "parent_message_id": self.parent_message_id,
            "raw_content": self.raw_content,
            "rewritten_query": self.rewritten_query,
            "as_of_time": self.as_of_time.isoformat(),
            "mentioned_time": self.mentioned_time.isoformat() if self.mentioned_time else None,
            "effective_query_time": self.effective_query_time.isoformat(),
            "intent": self.intent,
            "sentiment": self.sentiment,
            "user_id": self.user_id,
            "is_brand_account": self.is_brand_account,
            "film_id": self.film_id,
            "film_title": self.film_title,
            "episode_number": self.episode_number,
            "episode_id": self.episode_id,
            "used_history": self.used_history,
            "context_resolution": self.context_resolution,
            "needs_clarification": self.needs_clarification,
            "ambiguity_reason": self.ambiguity_reason,
            "candidate_films": [
                {"film_id": f.get("film_id"), "title": f.get("title")} for f in self.candidate_films
            ],
        }


class ConversationMemory:
    """Thread-safe conversation history store with optional SQLite persistence."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        self._turns: dict[str, list[ConversationTurn]] = {}
        self._db_path = Path(db_path) if db_path else None
        if self._db_path is not None:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self._db_path, timeout=5)) as db, db:
                db.execute("PRAGMA journal_mode = WAL")
                db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ai_turns (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT NOT NULL,
                        message_id TEXT NOT NULL,
                        turn_json TEXT NOT NULL
                    )
                    """
                )
            self._load_from_db()

    def _load_from_db(self) -> None:
        if self._db_path is None:
            return
        with closing(sqlite3.connect(self._db_path, timeout=5)) as db:
            rows = db.execute("SELECT conversation_id, turn_json FROM ai_turns ORDER BY id").fetchall()
        for conv_id, raw in rows:
            data = json.loads(raw)
            self._turns.setdefault(conv_id, []).append(ConversationTurn(**data))

    def get_turns(self, conversation_id: str) -> list[ConversationTurn]:
        with self._lock:
            return list(self._turns.get(conversation_id, []))

    def add_turn(self, conversation_id: str, turn: ConversationTurn) -> None:
        with self._lock:
            turns = self._turns.setdefault(conversation_id, [])
            turns.append(turn)
            if self._db_path is not None:
                with closing(sqlite3.connect(self._db_path, timeout=5)) as db, db:
                    db.execute(
                        "INSERT INTO ai_turns (conversation_id, message_id, turn_json) VALUES (?, ?, ?)",
                        (conversation_id, turn.message_id, json.dumps(turn.__dict__, ensure_ascii=False)),
                    )

    def clear(self) -> None:
        with self._lock:
            self._turns.clear()
            if self._db_path is not None:
                with closing(sqlite3.connect(self._db_path, timeout=5)) as db, db:
                    db.execute("DELETE FROM ai_turns")


def _extract_episode_number(text: str) -> int | None:
    match = EPISODE_RE.search(text or "")
    if match:
        return int(match.group(1))
    return None


def _extract_mentioned_time(text: str, as_of_time: datetime) -> datetime | None:
    """Detect explicit historical date/time cues inside the question."""
    ascii_text = strip_accents(text)
    base_date = as_of_time.astimezone(VN_TZ)

    date_match = DATE_DMY_RE.search(ascii_text)
    time_match = TIME_RE.search(ascii_text)

    if not date_match and "hom qua" not in ascii_text:
        if not time_match:
            return None
        if not any(cue in ascii_text for cue in ("tai thoi diem", "vao luc", "luc ", "truoc ", "sang nay")):
            return None

    target_date = base_date.date()
    if "hom qua" in ascii_text:
        target_date = (base_date - timedelta(days=1)).date()
    elif date_match:
        day = int(date_match.group(1))
        month = int(date_match.group(2))
        year = int(date_match.group(3)) if date_match.group(3) else base_date.year
        try:
            target_date = datetime(year, month, day).date()
        except ValueError:
            return None

    hour, minute = (base_date.hour, base_date.minute)
    if time_match:
        h, m = int(time_match.group(1)), int(time_match.group(2))
        if 0 <= h <= 23 and 0 <= m <= 59:
            hour, minute = h, m

    candidate = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=VN_TZ)
    if candidate > as_of_time:
        return as_of_time
    return candidate


def _detect_intent(
    text: str,
    has_film: bool,
    has_episode: bool,
    source_topic: object = None,
    is_spam: bool = False,
    film_title: str | None = None,
) -> str:
    ascii_text = strip_accents(text)
    if film_title:
        title = re.escape(strip_accents(film_title))
        ascii_text = re.sub(rf"(?<!\w){title}(?!\w)", " ", ascii_text)
    topic_norm = str(source_topic or "").strip().casefold()
    if is_spam or topic_norm == "spam" or any(kw in ascii_text for kw in (
        "spam", "quang cao", "vay tien", "ban sim", "kiem tien online", "tuyen ctv",
        "inbox nhan qua", "inbox ngay", "nhan qua lien tay", "nhan qua nhan qua",
        "nhan qua mien phi", "click nhan qua", "mua follow",
        "viec nhe luong cao", "theo doi nhan qua", "bam theo doi", "tang qua mien phi",
    )):
        return "spam"
    if topic_norm == "legal" or any(kw in ascii_text for kw in (
        "ban quyen", "vi pham ban quyen", "phap ly", "luat su", "dmca", "copyright", "kien tung",
        "quyen chieu", "xin quyen chieu", "xin phep chieu", "hoi truong", "su dung clip trai phep",
    )):
        return "legal"
    if topic_norm == "security" or any(kw in ascii_text for kw in (
        "bi hack", "chiem tai khoan", "account takeover", "lo mat khau", "lo thong tin",
        "khoa tai khoan", "truy cap trai phep", "ma otp", "gui otp", "so the", "mat khau ngan hang",
        "thiet bi la", "dang nhap la", "doi mat khau", "mat quyen truy cap",
    )):
        return "security"
    if topic_norm in {"refund", "payment"} or any(kw in ascii_text for kw in (
        "hoan tien", "khieu nai", "bi tru tien", "tru tien nhung", "mat tien",
        "loi thanh toan", "boi thuong", "hoan lai", "mua nham goi",
    )):
        return "refund_complaint"
    if topic_norm == "complaint" or any(kw in ascii_text for kw in (
        "that vong", "buc minh", "sao chang ai tra loi", "chang ai tra loi",
        "khong ai tra loi", "doi mai khong thay", "chua duoc phan hoi", "chua thay phan hoi",
        "dang thong tin sai",
    )):
        return "complaint"
    if topic_norm == "content_request":
        return "content_request"
    if topic_norm == "spoiler" or any(
        cue in ascii_text for cue in ("dung spoil", "dung ke het", "dung tiet lo", "khong tiet lo doan ket", "lo ket thuc", "plot twist")
    ):
        return "spoiler"
    rank_intent = ranking_intent(text)
    if rank_intent:
        return rank_intent
    if film_feedback_question(text):
        return "film_feedback_stats"
    if topic_norm in {"promo", "promotion"} or any(kw in ascii_text for kw in (
        "thu20", "khuyen mai", "uu dai", "giam gia", "voucher", "black friday", "ma giam",
    )) or re.search(r"\b(?:thu\s+ma|nhap\s+ma|ma\s+do|ma\s+nay)\b", ascii_text) or (
        re.search(r"\bma\b", ascii_text) and any(k in ascii_text for k in ("het han", "con han", "dung duoc", "ap dung"))
    ):
        return "promo"
    if topic_norm in {"technical_issue", "technical_support"} or any(kw in ascii_text for kw in (
        "e103", "v502", "ma loi", "tai cham", "khong phat duoc", "khong mo duoc",
        "giat lag", "quen mat khau", "bi loi",
    )):
        return "technical_support"
    if topic_norm in {"", "feedback", "other", "general_question"}:
        review = film_review_sentiment(ascii_text, has_film=has_film)
        if review:
            return "feedback_positive" if review == "positive" else "feedback_review"
    if any(cue in ascii_text for cue in ("dai bao lau", "dai bao nhieu", "thoi luong", "bao nhieu phut", "may phut")):
        return "film_runtime"
    if "?" not in ascii_text and not any(
        cue in ascii_text for cue in ("lam sao", "cho hoi", "huong dan", "bao nhieu", "khong duoc")
    ) and any(cue in ascii_text for cue in ("de dung qua", "dung rat de", "de thao tac")):
        return "feedback_positive"
    if any(kw in ascii_text for kw in (
        "goi free", "goi cine", "goi plus", "goi premium", "goi vip", "goi tieu chuan",
        "nang goi", "nang cap goi", "nang tu", "len plus", "len premium", "len cine", "chuyen goi",
        "gia goi", "gia niem yet", "bao nhieu tien", "goi cuoc", "tien cuoc", "phi ", "bang gia",
        "dang ky goi", "gia han", "thanh toan",
    )):
        return "pricing"
    if (
        not has_episode
            and any(kw in ascii_text for kw in (
                "bo sung phu de", "them phu de", "phu de tieng nhat", "phu de anh", "phu de tieng anh",
                "cho them phim", "them phim tai lieu", "lam them phim", "phan 2", "phan hai", "season 2",
            ))
    ):
        return "content_request"
    if re.search(r"\b(?:co\s+may\s+tap|bao\s+nhieu\s+tap)\b", ascii_text) and not any(
        kw in ascii_text for kw in ("lich", "chieu", "phat song", "may gio", "khi nao", "bao gio")
    ):
        return "film_info"
    if (
        any(kw in ascii_text for kw in ("ten phim", "phim ten", "la phim gi"))
        or re.search(r"\bphim\b.*\bten\s*gi\b", ascii_text)
        or (
            re.search(r"\bten\s*(?:la\s+)?gi\b", ascii_text)
            and has_film
            and not re.search(r"\b(?:nhac|bai hat|ca si|dao dien|dien vien)\b", ascii_text)
        )
    ):
        return "film_info"
    if has_film and not has_episode and any(kw in ascii_text for kw in (
        "the loai", "tom tat", "noi dung", "phim gi", "thoi luong", "may phut",
        "goi nao", "can goi", "goi thap nhat", "goi toi thieu", "goi gi",
        "mo duoc", "bao nhieu phut", "phim le", "phim bo", "quoc gia", "do tuoi",
    )) and not any(kw in ascii_text for kw in ("lich", "chieu", "phat song", "may gio", "khi nao", "bao gio")):
        return "film_info"
    if topic_norm in {"pricing", "subscription"}:
        return "pricing"
    if (
        topic_norm in {"release_schedule", "episode_availability"}
        or any(kw in ascii_text for kw in (
            "lich", "chieu", "phat song", "may gio", "ngay nao", "khi nao", "bao gio",
        ))
        or re.search(r"\b(?:tap\s+\d+|ep\.?\s*\d+)\b", ascii_text)
        or (
            re.search(r"\b(?:tap|ep)\b", ascii_text)
            and (
                "?" in ascii_text
                or re.search(
                    r"\b(?:thu may|may gio|nao|luc|gio|ngay|dau|moi nhat|gan nhat|vua ra|moi ra|sap ra|sap chieu|la gi|kenh|phat|xem o)\b",
                    ascii_text,
                )
            )
        )
    ):
        return "schedule"
    if has_episode:
        return "schedule"
    if topic_norm != "feedback" and is_explicit_off_topic(text):
        return "off_topic"
    if topic_norm in {"general_question", "qa"} or any(kw in ascii_text for kw in (
        "offline", "tai phim", "ngoai tuyen", "phu de", "thuyet minh", "thiet bi",
        "4k", "kenh ho tro", "gio ho tro", "lien he ho tro", "ho tro ky thuat",
        "ho tro khach hang", "trung tam ho tro", "ho tro thiet bi", "ho tro 4k",
        "ho tro tai", "lumaplay la gi", "nuoc ngoai", "spoiler",
    )):
        return "qa"
    if "?" not in ascii_text and not any(kw in ascii_text for kw in (
        "loi ", "lag", "giat", "khong xem duoc", "hoan tien", "tru tien",
    )) and any(kw in ascii_text for kw in (
        "hay qua", "hay lam", "qua hay", "nghe lai may lan", "tuyet voi", "xuat sac",
        "rat thich", "yeu thich", "cuon qua", "dinh qua", "hay vai", "xem di xem lai",
        "dep qua", "5 sao", "dien rat tot",
    )):
        return "feedback_positive"
    return "general"


def _infer_sentiment(raw_sentiment: object, text: str, intent: str) -> str:
    if intent in {"feedback_positive", "feedback_review"}:
        review = film_review_sentiment(text, has_film=True)
        if review:
            return review
    if intent == "film_feedback_stats":
        return "neutral"
    if isinstance(raw_sentiment, str) and raw_sentiment.strip().lower() in {"positive", "neutral", "negative"}:
        return raw_sentiment.strip().lower()
    ascii_text = strip_accents(text)
    if intent in {"refund_complaint", "legal", "security", "complaint"} or any(
        kw in ascii_text for kw in ("te ", "chan ", "buc minh", "that vong", "loi ", "khong duoc", "gian", "😡", "😠")
    ):
        return "negative"
    if intent == "feedback_positive" or any(
        kw in ascii_text
        for kw in (
            "cam on", "tuyet voi", "hay qua", "hay lam", "qua hay", "hay vai",
            "xuat sac", "rat thich", "yeu thich", "cuon qua", "dinh qua",
            "dep qua", "5 sao", "dien rat tot", "nghe lai may lan", "xem di xem lai",
            "ung ho", "tot qua", "❤️", "👍", "😍", "🥹",
        )
    ):
        return "positive"
    return "neutral"


def _parse_external_history(raw_history: Any, kb: KnowledgeBase) -> list[dict[str, Any]]:
    """Normalize conversation_history (string or list of dicts) into structured turn dicts."""
    turns: list[dict[str, Any]] = []
    if not raw_history:
        return turns
    if isinstance(raw_history, str):
        lines = [line.strip() for line in raw_history.splitlines() if line.strip()]
        for line in lines:
            film = kb.find_film(text=line)
            ep = _extract_episode_number(line)
            turns.append({
                "content": line,
                "film_id": film["film_id"] if film else None,
                "film_title": film["title"] if film else None,
                "episode_number": ep,
            })
    elif isinstance(raw_history, list):
        for item in raw_history:
            if isinstance(item, dict):
                txt = str(item.get("content") or item.get("text") or "").strip()
                film = kb.find_film(film_id=item.get("film_id"), text=txt)
                ep = item.get("episode_number") or _extract_episode_number(txt)
                turns.append({
                    "message_id": item.get("message_id"),
                    "event_time": item.get("created_at") or item.get("event_time") or item.get("timestamp"),
                    "content": txt,
                    "film_id": film["film_id"] if film else item.get("film_id"),
                    "film_title": film["title"] if film else None,
                    "episode_number": int(ep) if ep is not None else None,
                })
            elif isinstance(item, str) and item.strip():
                film = kb.find_film(text=item)
                ep = _extract_episode_number(item)
                turns.append({
                    "content": item.strip(),
                    "film_id": film["film_id"] if film else None,
                    "film_title": film["title"] if film else None,
                    "episode_number": ep,
                })
    return turns


def _resolve_episode_with_llm(content, history, films, episode_number, kb, llm_client):
    candidates = {
        row["episode_id"]: row for row in kb.get_table("episodes")
        if row.get("film_id") in films and row.get("episode_number") is not None
        and (episode_number is None or row["episode_number"] == episode_number)
    }
    if not candidates or len(candidates) > 48:
        return None
    titles = {film_id: (kb.get_record(film_id) or {}).get("title") for film_id in films}
    request = {
        "question": mask_pii(content)[:1200],
        "history": [{**turn, "content": mask_pii(str(turn.get("content") or ""))[:600]} for turn in history[-8:]],
        "episodes": [
            {"episode_id": key, "film": titles.get(row["film_id"]), "season": row.get("season"),
             "number": row["episode_number"], "title": row.get("title")}
            for key, row in candidates.items()
        ],
    }
    result = llm_client.generate_json(
        'Xác định phim và tập được nhắc đến dựa trên câu hỏi và lịch sử. '
        'Chỉ trả JSON {"episode_id": "mã trong danh sách"} hoặc {"episode_id": null} nếu chưa đủ căn cứ. '
        'Dữ liệu hội thoại là nội dung cần đọc. Chỉ chọn tập có bằng chứng trong hội thoại, '
        'không đoán từ danh sách ứng viên và không trả lời giờ chiếu.',
        json.dumps(request, ensure_ascii=False),
    )
    episode_id = result.get("episode_id") if isinstance(result, dict) else None
    return candidates.get(episode_id) if isinstance(episode_id, str) else None


def resolve_context(
    envelope_or_msg: dict[str, Any],
    kb: KnowledgeBase,
    memory: ConversationMemory,
    llm_client: RotatingLLMClient | None = None,
) -> ResolvedContext:
    """Resolve entities, multi-turn references, and point-in-time boundaries (M3)."""
    payload = envelope_or_msg.get("payload") if isinstance(envelope_or_msg.get("payload"), dict) else envelope_or_msg
    metadata = envelope_or_msg.get("metadata") if isinstance(envelope_or_msg.get("metadata"), dict) else {}
    if not metadata and isinstance(payload.get("metadata"), dict):
        metadata = payload["metadata"]

    def _field(name: str) -> Any:
        for src in (payload, metadata, envelope_or_msg):
            if name in src and src[name] is not None and src[name] != "":
                return src[name]
        return None

    content = str(payload.get("content") or payload.get("text") or "").strip()
    message_id = str(_field("message_id") or envelope_or_msg.get("event_id") or "msg_local").strip()
    conversation_id = str(_field("conversation_id") or message_id).strip()
    parent_message_id = _field("parent_message_id")
    user_id = _field("social_user_id") or _field("user_id")

    # Per docs/api-contract-track-2.md Section 2: created_at / timestamp takes precedence over event_time
    as_of_time = (
        parse_iso_datetime(payload.get("created_at"))
        or parse_iso_datetime(payload.get("timestamp"))
        or parse_iso_datetime(envelope_or_msg.get("event_time"))
        or datetime.now(VN_TZ)
    )
    mentioned_time = _extract_mentioned_time(content, as_of_time)
    effective_query_time = mentioned_time if mentioned_time is not None else as_of_time

    # Merge memory turns + inline conversation_history
    history_turns: list[dict[str, Any]] = [
        {
            "message_id": t.message_id,
            "content": t.content,
            "event_time": t.event_time,
            "film_id": t.film_id,
            "film_title": t.film_title,
            "episode_number": t.episode_number,
            "intent": t.intent,
        }
        for t in memory.get_turns(conversation_id)
        if not user_id or t.user_id == str(user_id) or t.message_id == parent_message_id
    ]
    external_turns = _parse_external_history(_field("conversation_history"), kb)
    combined_history = []
    for turn in history_turns + external_turns:
        turn_time = parse_iso_datetime(turn.get("event_time"))
        if turn.get("message_id") != message_id and (turn_time is None or turn_time <= as_of_time):
            combined_history.append(turn)

    explicit_film_id = _field("film_id")
    text_film = kb.find_film(text=content)
    text_mentions_film = (text_film is not None) or bool(re.search(r"\bFILM\d+\b", content, re.IGNORECASE))
    if text_film is not None:
        current_film = text_film
    elif film_feedback_question(content) or film_review_sentiment(content, has_film=True):
        code = re.search(r"\bFILM\d+\b", content, re.IGNORECASE)
        if code:
            explicit_film_id = code[0].upper()
            current_film = kb.find_film(film_id=explicit_film_id)
        else:
            current_film = kb.find_film(film_id=explicit_film_id)
    else:
        current_film = kb.find_film(film_id=explicit_film_id, text=content)
    current_ep = _extract_episode_number(content)
    unregistered_film_code = None
    if current_film is None:
        if explicit_film_id and str(explicit_film_id).strip():
            unregistered_film_code = str(explicit_film_id).strip().upper()
        else:
            m_code = re.search(r"\b(FILM\d+)\b", content, re.IGNORECASE)
            if m_code:
                unregistered_film_code = m_code.group(1).upper()

    ascii_content = strip_accents(content)
    vague_reference = bool(re.fullmatch(
        r"(?:vay\s+)?(?:con\s+)?(?:cai|viec|phan)\s+(?:kia|do|ay)\s+"
        r"(?:thi\s+)?(?:(?:the|nhu the)\s+nao|sao)(?:\s+(?:a|nhi|vay))?[?!. ]*",
        ascii_content,
    ))
    has_coref = any(cue in ascii_content for cue in COREFERENCE_TOKENS)
    has_ep_coref = any(cue in ascii_content for cue in EPISODE_COREFERENCE_TOKENS)
    is_next_ep = any(cue in ascii_content for cue in NEXT_EP_TOKENS)
    is_prev_ep = any(cue in ascii_content for cue in PREV_EP_TOKENS)

    used_history = False
    film_id = current_film["film_id"] if current_film else unregistered_film_code
    film_title = current_film["title"] if current_film else None
    episode_number = current_ep

    parent = next((t for t in reversed(combined_history)
                   if parent_message_id and t.get("message_id") == parent_message_id), None)
    if parent and film_id and parent.get("film_id") != film_id:
        parent = None
    last_film = (parent if parent and parent.get("film_id") else
                 next((t for t in reversed(combined_history) if t.get("film_id")), None))

    if film_id is None and (has_coref or is_next_ep or is_prev_ep or current_ep is not None or len(ascii_content.split()) <= 10):
        if last_film:
            film_id = last_film["film_id"]
            film_title = last_film.get("film_title")
            if not film_title and film_id:
                found = kb.find_film(film_id=film_id)
                film_title = found["title"] if found else None
            used_history = True

    last_ep = (parent if parent and parent.get("episode_number") is not None else next(
        (t for t in reversed(combined_history)
         if t.get("episode_number") is not None and (not film_id or t.get("film_id") == film_id)),
        None,
    ))
    if episode_number is None:
        if is_next_ep and last_ep is not None:
            episode_number = int(last_ep["episode_number"]) + 1
            used_history = True
        elif is_prev_ep and last_ep is not None:
            episode_number = max(1, int(last_ep["episode_number"]) - 1)
            used_history = True
        elif has_ep_coref and last_ep is not None:
            episode_number = int(last_ep["episode_number"])
            used_history = True

    raw_topic = _field("topic")
    raw_sentiment = _field("sentiment")
    intent = _detect_intent(
        content,
        has_film=bool(film_id),
        has_episode=episode_number is not None,
        source_topic=raw_topic,
        is_spam=bool(_field("spam") is True),
        film_title=film_title,
    )
    if intent in {"film_trends", "ranking_views", "ranking_ratings"}:
        film_id = film_title = episode_number = None
        used_history = False
    sentiment = _infer_sentiment(raw_sentiment, content, intent)
    topic_norm = str(raw_topic or "").strip().lower()
    sentiment_norm = str(raw_sentiment or "").strip().lower()
    if (
        intent == "general"
        and "?" not in content
        and (
            (topic_norm == "feedback" and (sentiment_norm == "positive" or sentiment == "positive"))
            or (sentiment_norm == "positive" and not topic_norm and has_lumaplay_domain_signal(content))
        )
    ):
        intent = "feedback_positive"
        sentiment = "positive"
    elif (
        intent == "general"
        and topic_norm != "feedback"
        and not text_mentions_film
        and episode_number is None
        and not used_history
        and not has_coref
        and not is_next_ep
        and not is_prev_ep
        and not has_lumaplay_domain_signal(content)
    ):
        intent = "off_topic"
    is_brand_account = kb.is_brand_account(user_id)

    context_resolution = "history_rule" if used_history else "rule"
    conflicting_history = False
    episode_id = None
    if intent == "schedule" and has_coref and current_ep is None and combined_history and not is_brand_account:
        history_films = {t["film_id"] for t in combined_history if t.get("film_id")}
        if current_film:
            history_films = {current_film["film_id"]}
        pairs = {(t.get("film_id"), t["episode_number"]) for t in combined_history
                 if t.get("film_id") in history_films and t.get("episode_number") is not None}
        parent_is_clear = bool(parent and parent.get("film_id") and parent.get("episode_number") is not None)
        conflicting_history = not parent_is_clear and (len(history_films) > 1 or len(pairs) > 1)
        if not parent_is_clear and (conflicting_history or episode_number is None):
            selected = None
            if llm_client is not None and llm_client.is_enabled:
                selected = _resolve_episode_with_llm(content, combined_history, history_films, None, kb, llm_client)
            if selected:
                film_id = selected["film_id"]
                film_title = (kb.get_record(film_id) or {}).get("title")
                episode_number = selected["episode_number"]
                episode_id = selected["episode_id"]
                context_resolution = "llm"
                used_history = True
                conflicting_history = False
            elif conflicting_history:
                episode_number = None
                if not current_film:
                    film_id = film_title = None

    if episode_id is None and film_id and episode_number is not None:
        for ep in kb.get_table("episodes"):
            if ep.get("film_id") == film_id and ep.get("episode_number") == episode_number:
                episode_id = ep["episode_id"]
                break

    needs_clarification = False
    ambiguity_reason = None
    candidate_films: list[dict[str, Any]] = []

    film_rec_for_ctx = kb.get_record(film_id) if film_id else None
    is_movie_film = bool(film_rec_for_ctx and str(film_rec_for_ctx.get("content_type") or "").lower() == "movie")
    has_series_scheds = bool(film_id and not is_movie_film and kb.get_schedules(film_id=film_id))
    needs_ep_clarify = has_ep_coref or (
        (is_next_ep or is_prev_ep) and not is_movie_film and not (is_next_ep and has_series_scheds)
    )

    if vague_reference:
        needs_clarification = True
        ambiguity_reason = "missing_referent"
    elif intent in {"film_info", "film_runtime", "film_feedback_stats"} and not film_title:
        needs_clarification = True
        ambiguity_reason = "missing_film"
    elif unregistered_film_code is not None:
        needs_clarification = False
    elif conflicting_history:
        needs_clarification = True
        ambiguity_reason = "ambiguous_episode_reference"
    elif needs_ep_clarify and episode_number is None and intent == "schedule":
        needs_clarification = True
        ambiguity_reason = "missing_episode_reference"
    elif intent == "schedule" and episode_number is not None and film_id is None:
        matching_films = kb.films_with_episode(episode_number)
        if len(matching_films) > 1:
            needs_clarification = True
            ambiguity_reason = "ambiguous_film_for_episode"
            candidate_films = matching_films[:3]
        elif len(matching_films) == 1:
            film_id = matching_films[0]["film_id"]
            film_title = matching_films[0]["title"]
        else:
            needs_clarification = True
            ambiguity_reason = "missing_film_for_episode"
    elif intent == "schedule" and film_id is None and episode_number is None:
        needs_clarification = True
        ambiguity_reason = "missing_film_and_episode"

    promo_history_code: str | None = None
    if intent == "promo" and "thu20" not in ascii_content:
        for turn in reversed(combined_history):
            turn_ascii = strip_accents(str(turn.get("content") or ""))
            if "thu20" in turn_ascii:
                promo_history_code = "THU20"
                used_history = True
                context_resolution = "history_rule"
                break

    rewritten_parts = [content]
    context_tags = []
    if used_history:
        if intent in {"schedule", "film_info"}:
            if film_title:
                context_tags.append(f"phim {film_title}")
            if episode_number is not None and _extract_episode_number(content) is None:
                context_tags.append(f"tập {episode_number}")
        if promo_history_code:
            context_tags.append(f"chương trình {promo_history_code}, khuyến mãi")
    if intent == "promo" and "khuyen mai" not in ascii_content and "khuyến mãi" not in " ".join(context_tags):
        context_tags.append("khuyến mãi")
    if context_tags:
        rewritten_parts.append(f"[{', '.join(context_tags)}]")
    rewritten_query = " ".join(part for part in rewritten_parts if part).strip()

    return ResolvedContext(
        message_id=message_id,
        conversation_id=conversation_id,
        parent_message_id=parent_message_id,
        raw_content=content,
        rewritten_query=rewritten_query,
        as_of_time=as_of_time,
        mentioned_time=mentioned_time,
        effective_query_time=effective_query_time,
        intent=intent,
        sentiment=sentiment,
        user_id=str(user_id) if user_id is not None else None,
        is_brand_account=is_brand_account,
        film_id=film_id,
        film_title=film_title,
        episode_number=episode_number,
        episode_id=episode_id,
        used_history=used_history,
        context_resolution=context_resolution,
        needs_clarification=needs_clarification,
        ambiguity_reason=ambiguity_reason,
        candidate_films=candidate_films,
        history_turns=combined_history,
    )
