"""Point-in-time film rankings from official, deduplicated Track 2 comments."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

from .feedback import film_review_sentiment
from .kb import KnowledgeBase
from .text_utils import VN_TZ, format_vn_datetime, parse_iso_datetime, strip_accents

SOURCE_TABLE = "Track 2 / Social_Events"
DASHBOARD_SOURCE_TABLE = "Social_Events / Nhận xét giả lập"
FILM_SOURCE_ID_RE = re.compile(
    r"TREND_film_(FILM\d{1,10})_(all|facebook|youtube|tiktok)_(\d{1,10})_(\d{1,10}(?:u\d{6})?)_(\d{1,18})_(archive|dashboard)"
    r"(?:_(\d{1,18}))?"
)
DASHBOARD_COMMENT_SQL = """
    SELECT m.rowid AS comment_row_id, m.message_id, m.channel, m.raw_text, m.metadata_json,
           m.created_at, a.sentiment, a.intent, a.action, f.title AS film_title
    FROM messages m JOIN ai_results a ON m.message_id = a.message_id
    LEFT JOIN kb_films f ON f.film_id = upper(json_extract(m.metadata_json, '$.film_id'))
    WHERE a.intent != 'human_support_reply' AND m.channel != 'film_support'
      AND COALESCE(m.moderation_status, 'visible') != 'removed'
"""
PUBLIC_ABSA_FROM = """
    FROM comment_sentiment_analyses s
    JOIN messages m ON m.message_id = s.message_id AND m.content_version = s.content_version
    LEFT JOIN absa_jobs j ON j.message_id = s.message_id AND j.content_version = s.content_version
"""
PUBLIC_ABSA_WHERE = """
    s.source NOT IN ('film_support', 'human_support_reply')
    AND m.channel != 'film_support'
    AND COALESCE(m.moderation_status, 'visible') != 'removed'
    AND s.status IN ('pending', 'labeled', 'uncertain')
"""
PUBLIC_ABSA_SELECT = """
    SELECT s.message_id, s.source, s.film_id, s.content_version, s.analysis_version,
           CASE WHEN s.status = 'pending' AND j.status = 'failed' THEN 'failed' ELSE s.status END AS status,
           s.routing, s.intents_json AS intents, s.opinions_json AS opinions, s.has_film_praise,
           s.has_overall_praise, s.has_playback_issue, s.created_at, s.updated_at
"""
METRICS = {
    "positive": "bình luận tích cực",
    "total": "bình luận",
    "negative": "bình luận tiêu cực",
    "positive_rate": "tỷ lệ bình luận tích cực",
}
PLATFORMS = {"facebook": "Facebook", "youtube": "YouTube", "tiktok": "TikTok"}
SOURCE_ID_RE = re.compile(
    r"TREND_(positive_rate|positive|total|negative)_(all|facebook|youtube|tiktok)_(\d{1,10})_(\d{1,10}(?:u\d{6})?)_(\d{1,18})_([1-3])"
)
RANKING_RE = re.compile(
    r"\b(?:dang hot|phim hot|hot nhat|top phim|trending|bang xep hang|nhieu nguoi xem nhat|xem nhieu nhat|"
    r"(?:phim|bo phim).{0,80}(?:dan dau|nhieu nhat|cao nhat|thap nhat|hay nhat|noi bat nhat|"
    r"pho bien nhat|yeu thich nhat|quan tam nhat|thinh hanh|luot xem nhat|nao\s+(?:dang\s+)?hot|top\s*1)|"
    r"(?:xep hang|top\s*\d+).{0,40}\bphim)\b"
)
VIEWS_RE = re.compile(r"\b(?:luot xem|nguoi xem nhat|xem nhieu nhat|view[s]?)\b")
STARS_RE = re.compile(r"\b(?:diem\s+(?:cao|thap|danh gia)|\d+\s*sao|rating|luot vote|luot like|luot thich)\b")


def ranking_intent(text: str) -> str | None:
    query = strip_accents(text)
    if re.search(r"\bhot\s+(?:khong|ko|k|hong)\b", query):
        return None
    if not RANKING_RE.search(query) and not (VIEWS_RE.search(query) and re.search(r"\bphim\b", query)):
        return None
    if VIEWS_RE.search(query):
        return "ranking_views"
    if STARS_RE.search(query):
        return "ranking_ratings"
    return "film_trends"


@dataclass(frozen=True)
class TrendQuery:
    metric: str
    platform: str
    start: int
    cutoff: float | int
    limit: int


def _encode_cutoff_token(cutoff: float | int) -> str:
    sec = int(cutoff)
    us = int(round((float(cutoff) - sec) * 1_000_000))
    return f"{sec}u{us:06d}" if us > 0 else str(sec)


def _decode_cutoff_token(token: str) -> float | int:
    if "u" in token:
        sec_s, us_s = token.split("u", 1)
        return int(sec_s) + (int(us_s) / 1_000_000.0)
    return int(token)


@dataclass
class TrackComments:
    comments: list[dict]
    latest_event: dict | None
    boundary: int


def read_track_comments(archive: Path | None, snapshot: int | None = None) -> TrackComments | None:
    """Read each Track 2 comment once directly from the WebSocket archive."""
    if archive is None or not archive.is_file():
        return None
    comments = []
    latest = None
    seen: set[str] = set()
    try:
        with closing(sqlite3.connect(f"{archive.resolve().as_uri()}?mode=ro", uri=True, timeout=3)) as db:
            boundary = snapshot if snapshot is not None else db.execute("SELECT coalesce(max(id), 0) FROM track_events").fetchone()[0]
            rows = db.execute("""
                SELECT coalesce(nullif(json_extract(envelope, '$.business_event_id'), ''),
                                nullif(json_extract(envelope, '$.payload.message_id'), ''),
                                json_extract(envelope, '$.event_id')),
                       json_extract(envelope, '$.payload.film_id'), json_extract(envelope, '$.payload.platform'),
                       json_extract(envelope, '$.payload.sentiment'), json_extract(envelope, '$.payload.content'),
                       coalesce(json_extract(envelope, '$.payload.created_at'), json_extract(envelope, '$.event_time')),
                       received_at, json_extract(envelope, '$.payload.topic'),
                       json_extract(envelope, '$.payload.message_id')
                FROM track_events
                WHERE id <= ? AND json_extract(envelope, '$.type') = 'event'
                  AND json_extract(envelope, '$.environment') = 'OFFICIAL'
                  AND json_extract(envelope, '$.track_id') IN ('track_2', 'abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe')
                  AND json_extract(envelope, '$.payload.pipeline_stage') = 'ANALYZED_ONLY'
                ORDER BY id
            """, (boundary,))
            for key, film, platform, sentiment, content, timestamp, received, topic, message_id in rows:
                if not key:
                    continue
                latest = {
                    "message_id": str(key),
                    "original_message_id": str(message_id or key),
                    "film_id": str(film or "").strip().upper(),
                    "channel": str(platform or "").lower(),
                    "sentiment": sentiment if sentiment in {"positive", "negative"} else "neutral",
                    "raw_text": str(content or ""),
                    "intent": str(topic or ""),
                    "created_at": timestamp,
                    "received_at": received,
                    "duplicate": key in seen,
                    "demo": False,
                }
                if key not in seen:
                    seen.add(key)
                    comments.append(latest)
    except sqlite3.Error:
        return None
    return TrackComments(comments, latest, boundary)


def build_trend_query(text: str, as_of: datetime, effective_time: datetime) -> TrendQuery | None:
    query = strip_accents(text)
    platforms = [name for name in PLATFORMS if re.search(rf"\b{name}\b", query)]
    if len(platforms) > 1 or re.search(
        r"\b(?:instagram|threads|twitter|reddit|the loai|theo gioi tinh|theo do tuoi|"
        r"tu ngay|den ngay|quy nay|nam ngoai|nam nay|ngay mai|thang\s*\d{1,2}|"
        r"\d+\s*(?:thang|nam)\s*(?:qua|gan day)|it nhat|thap nhat|so sanh)\b", query,
    ):
        return None

    if re.search(r"\b(?:ti le|ty le|phan tram)\b", query):
        if not re.search(r"\b(?:tich cuc|khen|hai long)\b", query):
            return None
        metric = "positive_rate"
    elif re.search(r"\b(?:tieu cuc|bi che|cham thap|phan nan)\b", query):
        metric = "negative"
    elif re.search(r"\b(?:thao luan|ban luan|tuong tac|duoc nhac|binh luan)\b", query) and not re.search(
        r"\b(?:tich cuc|khen|yeu thich)\b", query,
    ):
        metric = "total"
    else:
        metric = "positive"

    now = as_of.astimezone(VN_TZ)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = now
    start = None
    iso_date = re.search(r"\b\d{4}-\d{2}-\d{2}\b", query)
    date = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}))?\b", query)
    days = re.search(r"\b(\d{1,3})\s*(ngay|tuan)\s*(?:qua|gan day|tro lai day)\b", query)
    if "hom qua" in query or "hom kia" in query:
        start = today - timedelta(days=2 if "hom kia" in query else 1)
        cutoff = start + timedelta(days=1, seconds=-1)
    elif "hom nay" in query or "trong ngay" in query:
        start = today
    elif "tuan nay" in query:
        start = today - timedelta(days=today.weekday())
    elif "tuan truoc" in query:
        week_start = today - timedelta(days=today.weekday())
        start, cutoff = week_start - timedelta(days=7), week_start - timedelta(seconds=1)
    elif "thang nay" in query:
        start = today.replace(day=1)
    elif "thang truoc" in query:
        cutoff = today.replace(day=1) - timedelta(seconds=1)
        start = cutoff.replace(day=1, hour=0, minute=0, second=0)
    elif days:
        start = now - timedelta(days=max(1, int(days[1])) * (7 if days[2] == "tuan" else 1))
    elif date or iso_date:
        try:
            start = (datetime.fromisoformat(iso_date[0]).replace(tzinfo=VN_TZ) if iso_date
                     else datetime(int(date[3] or now.year), int(date[2]), int(date[1]), tzinfo=VN_TZ))
        except ValueError:
            return None
        if start > now:
            return None
        cutoff = min(now, start + timedelta(days=1, seconds=-1))
        hour = re.search(r"\b(\d{1,2}):(\d{2})\b", query)
        if hour:
            try:
                cutoff = min(cutoff, start.replace(hour=int(hour[1]), minute=int(hour[2])))
            except ValueError:
                return None
    elif effective_time < as_of:
        cutoff = effective_time

    top = re.search(r"\btop\s*(\d+)\b", query)
    limit = min(3, max(1, int(top[1]))) if top else (3 if re.search(r"\b(?:top|nhung phim|bang xep hang)\b", query) else 1)
    cutoff_val: float | int = cutoff.timestamp() if cutoff.microsecond > 0 else int(cutoff.timestamp())
    return TrendQuery(metric, next(iter(platforms), "all"), int(start.timestamp()) if start else 0, cutoff_val, limit)


def dashboard_comment_sentiment(row: sqlite3.Row) -> str | None:
    """Reclassify old local reviews from their original text and exclude queries from demo engagement."""
    if row["message_id"].startswith("DEMO_"):
        if row["intent"] in {"spam", "off_topic", "film_feedback_stats", "film_trends", "out_of_scope_inquiry", "clarification"}:
            return None
        return film_review_sentiment(
            row["raw_text"], has_film=bool(row["film_title"]), film_title=row["film_title"] or "",
        )
    return row["sentiment"] if row["sentiment"] in {"positive", "negative"} else "neutral"


def _archive_counts(
    archive: Path | None, kb: KnowledgeBase, query: TrendQuery, snapshot: int | None = None,
) -> tuple[dict[str, Counter[str]], datetime | None, int] | None:
    data = read_track_comments(archive, snapshot)
    if data is None:
        return None
    counts: dict[str, Counter[str]] = {}
    latest = None
    for comment in data.comments:
        film_id = comment["film_id"]
        when = parse_iso_datetime(comment["created_at"])
        if not film_id or when is None or not query.start <= when.timestamp() <= query.cutoff:
            continue
        if query.platform != "all" and comment["channel"] != query.platform:
            continue
        film = kb.get_record(film_id)
        if not film or not film.get("title"):
            continue
        latest = when if latest is None else max(latest, when)
        count = counts.setdefault(film_id, Counter())
        count["total"] += 1
        count[comment["sentiment"]] += 1
    return counts, latest, data.boundary


def _dashboard_film_counts(
    dashboard_db: Path, film_id: str, query: TrendQuery, snapshot: int | None, demo_only: bool,
) -> tuple[Counter[str], datetime | None, int]:
    counts: Counter[str] = Counter()
    latest = None
    with closing(sqlite3.connect(f"{dashboard_db.resolve().as_uri()}?mode=ro", uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        boundary = snapshot if snapshot is not None else db.execute("SELECT coalesce(max(rowid), 0) FROM messages").fetchone()[0]
        rows = db.execute(DASHBOARD_COMMENT_SQL + """
            AND m.rowid <= ? AND upper(json_extract(m.metadata_json, '$.film_id')) = ?
            AND (? = 'all' OR lower(m.channel) = ?)
            AND (? = 0 OR substr(m.message_id, 1, 5) = 'DEMO_')
        """, (boundary, film_id, query.platform, query.platform, demo_only))
        for row in rows:
            when = parse_iso_datetime(row["created_at"])
            if when is None or not query.start <= when.timestamp() <= query.cutoff:
                continue
            sentiment = dashboard_comment_sentiment(row)
            if sentiment is None:
                continue
            counts[sentiment] += 1
            counts["total"] += 1
            if row["message_id"].startswith("DEMO_"):
                counts["demo"] += 1
            latest = when if latest is None else max(latest, when)
    return counts, latest, boundary


_ABSA_ASPECT_VI = {
    "overall": "tổng thể phim",
    "plot": "cốt truyện",
    "acting": "diễn xuất",
    "director": "đạo diễn",
    "music": "âm nhạc",
    "visual": "hình ảnh",
    "playback": "trải nghiệm phát",
}


def _dashboard_absa_summary(dashboard_db: Path, film_id: str, query: TrendQuery) -> dict | None:
    """Aggregate public ABSA analyses for one film matching Dashboard /api/analytics/trends."""
    from services.streaming.sentiment_runtime import aggregate_absa_rows

    with closing(sqlite3.connect(f"{dashboard_db.resolve().as_uri()}?mode=ro", uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        has_table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='comment_sentiment_analyses'"
        ).fetchone()
        if not has_table:
            return None
        rows = db.execute(
            f"{PUBLIC_ABSA_SELECT} {PUBLIC_ABSA_FROM} WHERE {PUBLIC_ABSA_WHERE} AND upper(s.film_id) = ?",
            (film_id,),
        ).fetchall()

    eligible = []
    for row in rows:
        when = parse_iso_datetime(row["created_at"])
        if when is None or not query.start <= when.timestamp() <= query.cutoff:
            continue
        analysis = dict(row)
        updated = parse_iso_datetime(row["updated_at"])
        if updated is None or updated.timestamp() > query.cutoff:
            analysis["status"] = "pending"
        eligible.append(analysis)
    if not eligible:
        return None
    summary = aggregate_absa_rows(eligible)
    aspects = summary["aspect_counts"]
    return {
        "total": summary["processed_comments"],
        "pending": summary["pending_comments"],
        "failed": summary["failed_comments"],
        "film_praise": summary["film_praise_comments"],
        "overall_praise": summary["overall_praise_comments"],
        "playback_issues": summary["playback_issue_comments"],
        "uncertain": summary["uncertain_comments"],
        "pos_aspects": Counter({asp: counts["positive"] for asp, counts in aspects.items()
                                if asp in _ABSA_ASPECT_VI and counts["positive"]}),
    }


def film_feedback_source(
    archive: Path | None, dashboard_db: Path | None, kb: KnowledgeBase, film_id: str,
    query: TrendQuery, snapshot: int | None = None, archive_snapshot: int | None = None,
) -> dict | None:
    film = kb.find_film(film_id=film_id)
    if film is None:
        return None
    source_suffix = ""
    if dashboard_db is not None:
        archive_data = _archive_counts(archive, kb, query, archive_snapshot) if snapshot is None or archive_snapshot is not None else None
        if archive_snapshot is not None and archive_data is None:
            return None
        try:
            counts, latest, boundary = _dashboard_film_counts(
                dashboard_db, film_id, query, snapshot, demo_only=archive_data is not None,
            )
        except sqlite3.Error:
            return None
        if archive_data is not None:
            grouped_counts, archive_latest, archive_boundary = archive_data
            counts.update(grouped_counts.get(film_id, {}))
            if archive_latest is not None and (latest is None or archive_latest > latest):
                latest = archive_latest
            source_suffix = f"_{archive_boundary}"
    else:
        archive_data = _archive_counts(archive, kb, query, snapshot)
        if archive_data is None:
            return None
        grouped_counts, latest, boundary = archive_data
        counts = grouped_counts.get(film_id, Counter())

    title = film["title"]
    platform = f" trên {PLATFORMS[query.platform]}" if query.platform != "all" else ""
    total, positive, neutral, negative, demo = (counts[key] for key in ("total", "positive", "neutral", "negative", "demo"))
    cutoff = datetime.fromtimestamp(query.cutoff, VN_TZ)
    start = datetime.fromtimestamp(query.start, VN_TZ) if query.start else None
    time_range = f"Từ {format_vn_datetime(start)} đến {format_vn_datetime(cutoff)}" if start else f"Đến {format_vn_datetime(cutoff)}"
    breakdown = f"{positive} tích cực, {neutral} trung tính, {negative} tiêu cực"
    demo_note = f" Có {demo} bình luận giả lập." if demo else ""
    rate_note = f" Tỷ lệ tích cực {positive / total:.1%}." if total else ""
    if total:
        response = f"{title} có {total} bình luận{platform} ({breakdown}).{rate_note}{demo_note}"
    else:
        response = f"Chưa ghi nhận bình luận về {title}{platform} trong khoảng thời gian bạn hỏi."

    absa_note = ""
    if dashboard_db is not None and query.platform == "all":
        absa_stat = _dashboard_absa_summary(dashboard_db, film_id, query)
        if absa_stat and absa_stat["total"] > 0:
            pos_parts = [
                f"{cnt} { _ABSA_ASPECT_VI[asp] }"
                for asp, cnt in absa_stat["pos_aspects"].most_common(3)
            ]
            pos_detail = f" ({', '.join(pos_parts)})" if pos_parts else ""
            absa_note = (
                f" Phân tích theo khía cạnh trên {absa_stat['total']} bình luận công khai: "
                f"{absa_stat['film_praise']} lượt khen phim{pos_detail}, "
                f"{absa_stat['overall_praise']} khen tổng thể, "
                f"{absa_stat['playback_issues']} phản ánh lỗi phát."
            )
            response += absa_note

        if absa_stat and absa_stat["pending"]:
            response += f" Còn {absa_stat['pending']} bình luận đang chờ phân tích khía cạnh."
        if absa_stat and absa_stat["failed"]:
            response += f" Có {absa_stat['failed']} bình luận chưa phân tích được."

    scope = "dashboard" if dashboard_db is not None else "archive"
    cutoff_tok = _encode_cutoff_token(query.cutoff)
    return {
        "source_id": f"TREND_film_{film_id}_{query.platform}_{query.start}_{cutoff_tok}_{boundary}_{scope}{source_suffix}",
        "source_table": DASHBOARD_SOURCE_TABLE if dashboard_db is not None else SOURCE_TABLE,
        "title": f"Tương tác phim · {title}",
        "content": f"{time_range} (UTC+7){platform}. {title} có {total} bình luận ({breakdown}), "
                   f"{demo} bình luận giả lập.{rate_note}{absa_note}"
                   f"{f' Bản ghi mới nhất: {format_vn_datetime(latest)}.' if latest and total else ''}",
        "answer": response,
        "valid_to": cutoff.isoformat(),
    }


def trend_source(
    archive: Path | None, kb: KnowledgeBase, query: TrendQuery, snapshot: int | None = None,
) -> dict | None:
    archive_data = _archive_counts(archive, kb, query, snapshot)
    if archive_data is None:
        return None
    counts, latest, boundary = archive_data

    def score(count: Counter[str]) -> int | Fraction:
        if query.metric == "positive_rate":
            return Fraction(count["positive"], count["total"])
        return count[query.metric]

    ranked = sorted(((film, count) for film, count in counts.items() if score(count) > 0),
                    key=lambda row: (-score(row[1]), -row[1]["total"], row[0]))
    if not ranked:
        return None

    names = []
    for film, count in ranked[:query.limit]:
        value = f"{float(score(count)):.1%} ({count['positive']}/{count['total']})" if query.metric == "positive_rate" else str(score(count))
        names.append((str(kb.get_record(film)["title"]), value))
    metric = METRICS[query.metric]
    platform = f" trên {PLATFORMS[query.platform]}" if query.platform != "all" else ""
    cutoff = format_vn_datetime(datetime.fromtimestamp(query.cutoff, VN_TZ))
    period = f"Từ {format_vn_datetime(datetime.fromtimestamp(query.start, VN_TZ))} đến {cutoff}" if query.start else f"Đến {cutoff}"
    ranked_text = "; ".join(f"{title} ({value})" for title, value in names)
    if query.limit == 1:
        title, value = names[0]
        tied = sum(score(row[1]) == score(ranked[0][1]) for row in ranked) - 1
        note = f", đồng hạng với {tied} phim khác" if tied else ""
        description = f"{metric} {value}" if query.metric == "positive_rate" else f"{value} {metric}"
        answer = f"Theo dữ liệu Track 2{platform}, {title} dẫn đầu với {description}{note}."
    else:
        label = metric if query.metric == "positive_rate" else f"số {metric}"
        answer = f"Theo {label} Track 2{platform}, top {len(names)}: {ranked_text}."
    if latest:
        answer += f" Dữ liệu đến {latest.astimezone(VN_TZ):%d/%m/%Y}."

    cutoff_tok = _encode_cutoff_token(query.cutoff)
    return {
        "source_id": f"TREND_{query.metric}_{query.platform}_{query.start}_{cutoff_tok}_{boundary}_{query.limit}",
        "source_table": SOURCE_TABLE,
        "title": "Xu hướng phim · Track 2",
        "content": f"{period} (UTC+7){platform}. Chỉ số xếp hạng: {metric}. Kết quả: {ranked_text}. "
                   f"Mẫu gồm {sum(count['total'] for count in counts.values())} bình luận gắn phim, "
                   "tính một lần mỗi mã nghiệp vụ.",
        "answer": answer,
        "valid_to": datetime.fromtimestamp(query.cutoff, VN_TZ).isoformat(),
    }


def resolve_trend_source(
    source_id: str, archive: Path | None, kb: KnowledgeBase, dashboard_db: Path | None = None,
) -> dict | None:
    film_match = FILM_SOURCE_ID_RE.fullmatch(source_id)
    if film_match:
        film_id, platform, start, cutoff, snapshot, scope, archive_snapshot = film_match.groups()
        if scope == "dashboard" and dashboard_db is None:
            return None
        query = TrendQuery("total", platform, int(start), _decode_cutoff_token(cutoff), 1)
        return film_feedback_source(
            archive, dashboard_db if scope == "dashboard" else None, kb, film_id, query, int(snapshot),
            int(archive_snapshot) if archive_snapshot is not None else None,
        )
    match = SOURCE_ID_RE.fullmatch(source_id)
    if match is None:
        return None
    metric, platform, start, cutoff, snapshot, limit = match.groups()
    return trend_source(archive, kb, TrendQuery(metric, platform, int(start), _decode_cutoff_token(cutoff), int(limit)), int(snapshot))
