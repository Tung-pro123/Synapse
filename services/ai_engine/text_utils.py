"""Vietnamese text normalization and point-in-time datetime helpers."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))

_PUNCT_SPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"\w+", re.UNICODE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CARD_RE = re.compile(r"(?<!\d)(?:\d[\s-]?){12,18}\d(?!\d)")
_CCCD_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")
_VN_PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){8,10}(?!\d)")
_LUMAPLAY_SIGNAL_RE = re.compile(
    r"\b(?:lumaplay|phim|tap|ep|lich|chieu|phat song|goi|cine|plus|premium|free|thu20|e103|v502|"
    r"thanh toan|hoan tien|hoan phi|gia han|tai khoan|mat khau|password|otp|ban quyen|dmca|"
    r"phu de|thuyet minh|spoil|spoiler|4k|offline|ngoai tuyen|thiet bi|nuoc ngoai|"
    r"wifi|mat mang|khong mang|khong co mang|len may bay|tai ve|man hinh|xem chung|xem duoc khong|"
    r"vi dien tu|ma loi|tai cham|khong phat duoc|khong mo duoc|dang nhap|kenh|"
    r"nhac phim|dien vien|the loai|thoi luong|bao nhieu phut|cskh|"
    r"cai do|cai kia|tap do|tap nay|phim do|phim nay|goi do|goi nay)\b",
    re.IGNORECASE,
)
_OFF_TOPIC_KEYWORDS = (
    "mua vang",
    "gia vang",
    "gia xang",
    "chung khoan",
    "bitcoin",
    "thoi tiet",
    "troi mua",
    "an trua",
    "an toi",
    "an sang",
    "an com",
    "mon gi",
    "uong gi",
    "tra sua",
    "ca phe",
    "diem danh",
    "bong da",
    "xo so",
    "nau an",
    "chao ca nha",
    "chao moi nguoi",
)


def has_lumaplay_domain_signal(text: str | None) -> bool:
    """Return True if the utterance contains LumaPlay domain terms, FILM codes, or episode coreferences."""
    if not text:
        return False
    ascii_text = strip_accents(text)
    if _LUMAPLAY_SIGNAL_RE.search(ascii_text):
        return True
    return bool(re.search(r"\bfilm\d+\b", ascii_text))


def is_explicit_off_topic(text: str | None) -> bool:
    """Detect conversational off-topic chatter or unrelated non-LumaPlay questions."""
    if not text or has_lumaplay_domain_signal(text):
        return False
    norm = normalize_vi(text)
    ascii_text = strip_accents(text)
    if "mưa" in norm:
        return True
    if any(kw in ascii_text for kw in _OFF_TOPIC_KEYWORDS):
        return True
    return not re.search(r"[a-z0-9]", ascii_text)


def mask_pii(text: str | None) -> str:
    """Mask sensitive personal data (email, bank card, 12-digit CCCD, VN phone) without mutating prices/dates/IDs."""
    if not text:
        return "" if text == "" else ""
    masked = _EMAIL_RE.sub("[email]", str(text))
    masked = _CARD_RE.sub("[số thẻ]", masked)
    masked = _CCCD_RE.sub("[cccd]", masked)
    masked = _VN_PHONE_RE.sub("[sđt]", masked)
    return masked


def normalize_vi(text: str | None) -> str:
    """Normalize Vietnamese text to NFC casefolded single-spaced string."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFC", str(text)).casefold()
    return _PUNCT_SPACE_RE.sub(" ", cleaned).strip()


def strip_accents(text: str | None) -> str:
    """Convert Vietnamese text to accent-free lowercase string."""
    if not text:
        return ""
    text_nfc = unicodedata.normalize("NFC", str(text)).replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", text_nfc)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return _PUNCT_SPACE_RE.sub(" ", without_marks.casefold()).strip()


def tokenize(text: str | None, include_ascii: bool = True) -> list[str]:
    """Tokenize Vietnamese text, optionally adding accent-stripped tokens for hybrid recall."""
    norm = normalize_vi(text)
    if not norm:
        return []
    tokens = _WORD_RE.findall(norm)
    if include_ascii:
        ascii_tokens = _WORD_RE.findall(strip_accents(norm))
        seen = set(tokens)
        for tok in ascii_tokens:
            if tok not in seen:
                tokens.append(tok)
                seen.add(tok)
    return tokens


def parse_iso_datetime(value: object, default_tz: timezone = VN_TZ) -> datetime | None:
    """Parse ISO-8601 or common Vietnamese datetime strings into timezone-aware UTC+7 datetimes."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=default_tz)
    raw = str(value).strip()
    if not raw or raw.lower() in {"null", "none", "nan", "nat", "-"}:
        return None
    normalized = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=default_tz)
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
    ):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.replace(tzinfo=default_tz)
        except ValueError:
            continue
    return None


def format_vn_datetime(value: object) -> str:
    """Format a datetime or ISO string concisely in Vietnam time (HH:MM ngày DD/MM/YYYY)."""
    dt = parse_iso_datetime(value)
    if dt is None:
        return str(value or "")
    local_dt = dt.astimezone(VN_TZ)
    return f"{local_dt.strftime('%H:%M')} ngày {local_dt.strftime('%d/%m/%Y')}"
