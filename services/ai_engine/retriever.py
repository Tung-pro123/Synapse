"""M1 Time-Aware Hybrid Retriever: strict point-in-time SQL-like filtering + Vietnamese BM25."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .context import ResolvedContext
from .kb import KnowledgeBase
from .text_utils import format_vn_datetime, parse_iso_datetime, strip_accents, tokenize

INACTIVE_STATUSES = {"cancelled", "canceled", "expired", "inactive", "superseded", "archived", "deleted"}


@dataclass
class ExcludedSource:
    """Record filtered out by temporal or entity constraints, tracked for X-Ray audit."""

    source_id: str
    source_table: str
    reason: str
    detail: str
    snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_table": self.source_table,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass
class RetrievalResult:
    """Output of M1 retrieval: valid time-bounded sources, excluded sources, and brand policies."""

    valid_sources: list[dict[str, Any]] = field(default_factory=list)
    excluded_sources: list[ExcludedSource] = field(default_factory=list)
    policies: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid_sources": [
                {
                    "source_id": s["source_id"],
                    "source_table": s["source_table"],
                    "score": round(float(s.get("_score", 1.0)), 4),
                    "summary": s.get("_summary") or s.get("title") or s.get("question") or s.get("note") or "",
                }
                for s in self.valid_sources
            ],
            "excluded_sources": [e.to_dict() for e in self.excluded_sources],
            "policy_ids": [p["source_id"] for p in self.policies],
        }


def check_temporal_validity(
    row: dict[str, Any],
    query_time: datetime,
    as_of_time: datetime,
) -> tuple[bool, str | None, str | None]:
    """Check whether a KB row is announced and still valid at query_time <= as_of_time."""
    announced_dt = parse_iso_datetime(row.get("announced_at"))
    effective_dt = parse_iso_datetime(row.get("effective_from"))
    start_dt = max((dt for dt in (announced_dt, effective_dt) if dt is not None), default=None)
    end_dt = parse_iso_datetime(row.get("effective_to"))
    status = str(row.get("status") or "active").strip().lower()

    if start_dt is not None and start_dt > as_of_time:
        return False, "FUTURE_LEAK", f"Công bố lúc {format_vn_datetime(start_dt)} (sau thời điểm hỏi)"
    if start_dt is not None and start_dt > query_time:
        return False, "FUTURE_LEAK", f"Có hiệu lực từ {format_vn_datetime(start_dt)} (sau mốc hỏi)"
    if status in INACTIVE_STATUSES:
        return False, "EXPIRED", f"Bản ghi ở trạng thái '{status}'"
    if end_dt is not None and end_dt <= query_time:
        return False, "EXPIRED", f"Hết hiệu lực từ {format_vn_datetime(end_dt)}"
    return True, None, None


def _doc_text(row: dict[str, Any]) -> str:
    table = row.get("source_table")
    if table == "knowledge":
        return f"{row.get('topic', '')} {row.get('title', '')} {row.get('content', '')}"
    if table == "qa":
        return f"{row.get('topic', '')} {row.get('question', '')} {row.get('answer', '')}"
    return " ".join(str(v) for v in row.values() if isinstance(v, (str, int, float)))


def _bm25_rank(query_text: str, rows: list[dict[str, Any]], intent: str) -> list[tuple[float, dict[str, Any]]]:
    if not rows:
        return []
    query_tokens = set(tokenize(query_text, include_ascii=True))
    if not query_tokens:
        return []

    docs_tokens: list[list[str]] = [tokenize(_doc_text(r), include_ascii=True) for r in rows]
    df: Counter[str] = Counter()
    for toks in docs_tokens:
        df.update(set(toks))
    avg_len = sum(len(t) for t in docs_tokens) / max(len(docs_tokens), 1)
    n_docs = len(rows)

    ascii_query = strip_accents(query_text)
    scored: list[tuple[float, dict[str, Any]]] = []
    for row, toks in zip(rows, docs_tokens):
        if not toks:
            continue
        tf_counts = Counter(toks)
        score = 0.0
        for term in query_tokens.intersection(tf_counts):
            freq_df = df[term]
            idf = math.log1p((n_docs - freq_df + 0.5) / (freq_df + 0.5))
            tf = tf_counts[term]
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(toks) / max(avg_len, 1.0)))

        # Topic and tier boosts for crisp ranking
        topic = str(row.get("topic") or "").lower()
        if intent == "promo" and topic != "promo":
            # Do not fall back to regular pricing docs when user specifically asks about a promo/voucher
            continue
        if intent == topic and score > 0:
            score += 1.5
        doc_ascii = strip_accents(_doc_text(row))
        if "vip" in ascii_query and "vip" in doc_ascii and score > 0:
            score += 1.8
        if ("tieu chuan" in ascii_query or "basic" in ascii_query) and "tieu chuan" in doc_ascii and score > 0:
            score += 1.8

        if score >= 0.6:
            enriched = dict(row)
            enriched["_score"] = score
            scored.append((score, enriched))

    scored.sort(key=lambda item: (-item[0], item[1]["source_id"]))
    return scored


def _retrieve_schedules(ctx: ResolvedContext, kb: KnowledgeBase) -> tuple[list[dict[str, Any]], list[ExcludedSource]]:
    valid_candidates: list[dict[str, Any]] = []
    excluded: list[ExcludedSource] = []
    episode_numbers = {row["episode_id"]: row.get("episode_number") for row in kb.get_table("episodes")}

    for row in kb.get_table("schedule_history"):
        episode_number = row.get("episode_number")
        if episode_number is None:
            episode_number = episode_numbers.get(row.get("episode_id"))
        film_match = ctx.film_id is None or row.get("film_id") == ctx.film_id
        if ctx.episode_id and row.get("episode_id"):
            ep_match = row.get("episode_id") == ctx.episode_id
        elif ctx.episode_number is not None:
            ep_match = episode_number == ctx.episode_number
        else:
            ep_match = ctx.film_id is not None

        if not (film_match and ep_match):
            continue

        is_valid, reason, detail = check_temporal_validity(row, ctx.effective_query_time, ctx.as_of_time)
        if not is_valid:
            excluded.append(
                ExcludedSource(
                    source_id=row["source_id"],
                    source_table="schedule_history",
                    reason=reason or "INVALID",
                    detail=detail or "",
                    snapshot=row,
                )
            )
            continue

        enriched = dict(row)
        enriched["episode_number"] = episode_number
        enriched["_score"] = 10.0
        enriched["_summary"] = f"Tập {row.get('episode_number')} lúc {format_vn_datetime(row.get('air_time'))}"
        valid_candidates.append(enriched)

    # Keep only the latest effective version per episode_id / (film_id, episode_number)
    by_episode: dict[tuple[str | None, str | int | None], list[dict[str, Any]]] = {}
    for cand in valid_candidates:
        key = (cand.get("film_id"), cand.get("episode_id") or cand.get("episode_number"))
        by_episode.setdefault(key, []).append(cand)

    final_valid: list[dict[str, Any]] = []
    for group in by_episode.values():
        group.sort(
            key=lambda r: (
                parse_iso_datetime(r.get("announced_at") or r.get("effective_from")) or datetime.min.replace(tzinfo=ctx.as_of_time.tzinfo),
                r["source_id"],
            ),
            reverse=True,
        )
        final_valid.append(group[0])
        for older in group[1:]:
            excluded.append(
                ExcludedSource(
                    source_id=older["source_id"],
                    source_table="schedule_history",
                    reason="SUPERSEDED",
                    detail=f"Bị thay thế bởi phiên bản mới hơn ({group[0]['source_id']})",
                    snapshot=older,
                )
            )

    final_valid.sort(key=lambda r: (r.get("episode_number") or 0, r["source_id"]))
    return final_valid, excluded


def retrieve(ctx: ResolvedContext, kb: KnowledgeBase) -> RetrievalResult:
    """Execute time-aware retrieval over all 6 LumaPlay tables (M1)."""
    policies: list[dict[str, Any]] = []
    excluded: list[ExcludedSource] = []

    for pol in kb.get_table("brand_policy"):
        ok, reason, detail = check_temporal_validity(pol, ctx.as_of_time, ctx.as_of_time)
        if ok:
            policies.append(pol)
        else:
            excluded.append(
                ExcludedSource(
                    source_id=pol["source_id"],
                    source_table="brand_policy",
                    reason=reason or "INVALID",
                    detail=detail or "",
                    snapshot=pol,
                )
            )

    if ctx.needs_clarification or ctx.intent == "refund_complaint":
        return RetrievalResult(valid_sources=[], excluded_sources=excluded, policies=policies)

    valid_sources: list[dict[str, Any]] = []

    # 1. Structured Schedule Lookup when schedule intent or film+episode resolved
    if ctx.intent == "schedule" or (ctx.film_id is not None and ctx.episode_number is not None):
        sched_valid, sched_excluded = _retrieve_schedules(ctx, kb)
        valid_sources.extend(sched_valid)
        excluded.extend(sched_excluded)

    # 2. Hybrid BM25 + Temporal Filter on Knowledge & QA when not purely answered by schedule
    if (not valid_sources and ctx.intent != "schedule") or ctx.intent in {"pricing", "promo", "qa", "general"}:
        text_pool = kb.get_table("knowledge") + kb.get_table("qa")
        ranked = _bm25_rank(ctx.rewritten_query, text_pool, ctx.intent)
        for score, row in ranked:
            ok, reason, detail = check_temporal_validity(row, ctx.effective_query_time, ctx.as_of_time)
            if not ok:
                excluded.append(
                    ExcludedSource(
                        source_id=row["source_id"],
                        source_table=row["source_table"],
                        reason=reason or "INVALID",
                        detail=detail or "",
                        snapshot=row,
                    )
                )
                continue
            row["_summary"] = row.get("title") or row.get("question") or ""
            valid_sources.append(row)

    return RetrievalResult(
        valid_sources=valid_sources[:5],
        excluded_sources=excluded,
        policies=policies,
    )
