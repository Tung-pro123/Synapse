"""Distinguish film reviews from questions before producing engagement metrics."""

import re

from .text_utils import normalize_vi, strip_accents

_QUESTION = re.compile(
    r"\b(?:co\s+(?:hay|te|chan|dang xem)\b.*\b(?:khong|ko|k|hong|hem)\b|"
    r"co\s+(?:hay|te|chan|dang xem)(?:\s+(?:a|nhi|vay|ban))?$|"
    r"(?:hay|te|chan)\s+(?:khong|ko|k|hong|hem)\b|"
    r"duoc\s+khen\s+gi|bi\s+che\s+gi|khen\s+che\s+gi|noi\s+gi\s+ve|phan\s+anh\s+gi|"
    r"bao nhieu|may luot|may sao|the nao|nhu nao|ra sao|cho hoi|nen xem|"
    r"khi nao|may gio|lam sao|sao lai|co nen|dang xem khong|"
    r"sao roi|co\s+(?:phu de|thuyet minh|tren|chieu)\b.*\b(?:khong|ko|k)\b)\b"
)
_METRIC = re.compile(
    r"\b(?:tuong tac|thao luan|ban luan|binh luan|loi khen|loi che|luot thich|luot like|"
    r"luot nhac|phan hoi|cam xuc|nhan xet|danh gia|ty le tich cuc|ti le tich cuc|"
    r"khen|khen che|che bai|che phim|duoc yeu thich|nhieu nguoi thich)\b"
)
_PRAISE = re.compile(
    r"\b(?:phim|tap|doan ket|dien xuat)\s+(?:(?:nay|do|ay)\s+)?(?:(?:rat|qua|cuc ky|cuc|kha|that)\s+)?"
    r"(?:hay|cuon|dinh|dep|tot)(?!\s+hoac)\b|"
    r"\b(?:hay qua|hay lam|hay that|hay vai|hay ghe|rat hay|qua hay|tuyet voi|xuat sac|rat thich|"
    r"yeu thich|cuon qua|dinh qua|dep qua|5 sao|10 diem|dien rat tot|nghe lai may lan|xem di xem lai)\b"
)
_CRITICISM = re.compile(
    r"\b(?:khong|ko|k|chua|chang)\s+(?:(?:duoc|qua|he|may)\s+)?(?:hay|cuon|thich|dang xem)\b|"
    r"\b(?:phim|tap|doan ket|dien xuat)\s+(?:(?:nay|do|ay)\s+)?(?:(?:rat|qua|that)\s+)?(?:te|chan|do|hut hang)\b|"
    r"\b(?:te qua|te lam|qua te|chan qua|qua chan|phi thoi gian|that vong ve phim|that vong voi phim|hut hang)\b"
)
_NEUTRAL = re.compile(r"\b(?:binh thuong|tam duoc|cung on|kha on|duoc thoi|khong hay khong do)\b")
_SERVICE = re.compile(
    r"\b(?:ung dung|hoan tien|tai khoan|mat khau|bi loi|ho tro|giat lag|quang cao|quyen chieu|"
    r"khong xem duoc|khong mo duoc|bi tru tien|gia goi|gia han|otp|loi\s+[ev]\d+|"
    r"lich phat|phat song|spoil|dung ke het|lo ket)\b"
)


def film_feedback_question(text: str) -> bool:
    query = strip_accents(text).strip(" ?.!")
    norm = normalize_vi(text)
    if _SERVICE.search(query):
        return False
    has_metric = bool(_METRIC.search(query) or re.search(r"\bchê\b", norm))
    return bool(
        has_metric and (("?" in text) or _QUESTION.search(query) or re.search(
            r"\b(?:xem|thong ke|cho biet|dem|tong|so|thong tin|nguoi xem noi gi)\b", query,
        ))
        or re.search(r"\b(?:phim|tap)\b.*\b(?:co hay|hay khong|hay ko|hai long|dang xem|co nen xem|duoc yeu thich)", query)
        and ("?" in text or _QUESTION.search(query))
        or re.search(r"\b(?:hay|dang xem|nen xem|hot)\s+(?:khong|ko|k|hong)\b", query)
        or re.search(r"\b(?:moi nguoi|khan gia|nguoi xem)\s+(?:noi gi|nhan xet gi|danh gia ra sao)\b", query)
        or re.match(r"^(?:danh gia|nhan xet)\s+(?:phim\b|film\d+\b)", query)
    )


def film_review_sentiment(text: str, *, has_film: bool, film_title: str = "") -> str | None:
    """Return a review sentiment only for an opinion tied to a resolved film."""
    if not has_film:
        return None
    norm = normalize_vi(text)
    query = strip_accents(text).strip(" ?.!")
    if film_title:
        query = re.sub(rf"(?<!\w){re.escape(strip_accents(film_title))}(?!\w)", "phim", query)
    if "?" in text or _QUESTION.search(query) or _SERVICE.search(query):
        return None
    if _NEUTRAL.search(query):
        return "neutral"
    clauses = re.split(r"\b(?:nhung|tuy nhien|bu lai)\b", query, maxsplit=1)
    if len(clauses) > 1:
        sentiments = {film_review_sentiment(clause, has_film=True) for clause in clauses}
        if {"positive", "negative"} <= sentiments:
            return "neutral"
    negative = bool(_CRITICISM.search(query) or query in {"te", "chan", "do"})
    positive = bool(_PRAISE.search(query) or re.search(r"\bđáng xem\b", norm) or re.search(r"\b(?:hay|cuon|dinh)$", query) or
                    any(emoji in text for emoji in ("😍", "👍", "❤️", "🤩")))
    if negative:
        return "negative"
    return "positive" if positive else None
