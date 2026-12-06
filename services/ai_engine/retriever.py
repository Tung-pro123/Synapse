"""M1 Time-Aware Hybrid Retriever: strict point-in-time filtering + fast pre-indexed BM25."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime
import re
from typing import Any

from .context import ResolvedContext
from .embeddings import OllamaEmbeddingClient
from .kb import KnowledgeBase, hybrid_rank_cached
from .text_utils import format_vn_datetime, parse_iso_datetime, strip_accents
from .trends import build_trend_query, film_feedback_source, trend_source

INACTIVE_STATUSES = {"cancelled", "canceled", "expired", "inactive", "superseded", "archived", "deleted"}
SHORT_CIRCUIT_INTENTS = {
    "spam", "legal", "security", "refund_complaint", "ranking_views", "ranking_ratings", "complaint", "content_request",
}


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
    retrieval_mode: str = "bm25_only"

    def to_dict(self) -> dict[str, Any]:
        return {
            "retrieval_mode": self.retrieval_mode,
            "valid_sources": [
                {
                    "source_id": s["source_id"],
                    "source_table": s["source_table"],
                    "score": round(float(s.get("_score", 1.0)), 4),
                    "bm25_score": round(float(s.get("_bm25_score", 0.0)), 4),
                    "vector_score": round(float(s.get("_vector_score", 0.0)), 4),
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
    start_dt = parse_iso_datetime(row.get("announced_at") or row.get("effective_from"))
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


def _retrieve_schedules(ctx: ResolvedContext, kb: KnowledgeBase) -> tuple[list[dict[str, Any]], list[ExcludedSource]]:
    valid_candidates: list[dict[str, Any]] = []
    excluded: list[ExcludedSource] = []

    candidate_rows = kb.get_schedules(
        film_id=ctx.film_id,
        episode_number=ctx.episode_number,
        episode_id=ctx.episode_id,
    )
    for row in candidate_rows:
        if ctx.episode_id and row.get("episode_id") and row.get("episode_id") != ctx.episode_id:
            continue
        if ctx.episode_number is not None and row.get("episode_number") is not None:
            if row.get("episode_number") != ctx.episode_number:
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
        enriched["_score"] = 10.0
        enriched["_summary"] = f"Tập {row.get('episode_number')} lúc {format_vn_datetime(row.get('air_time'))}"
        valid_candidates.append(enriched)

    by_episode: dict[tuple[str | None, int | None], list[dict[str, Any]]] = {}
    for cand in valid_candidates:
        key = (cand.get("film_id"), cand.get("episode_number"))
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


def retrieve(
    ctx: ResolvedContext,
    kb: KnowledgeBase,
    embed_client: OllamaEmbeddingClient | None = None,
    trend_archive: Path | None = None,
    engagement_db: Path | None = None,
) -> RetrievalResult:
    """Execute time-aware retrieval over all LumaPlay tables (M1)."""
    policies: list[dict[str, Any]] = []
    excluded: list[ExcludedSource] = []
    retrieval_mode = "bm25_only"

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

    if ctx.intent in {"film_trends", "film_feedback_stats"} and not ctx.is_brand_account and not ctx.needs_clarification:
        query = build_trend_query(ctx.raw_content, ctx.as_of_time, ctx.effective_query_time)
        source = None
        if query:
            if ctx.intent == "film_feedback_stats" and ctx.film_id:
                source = film_feedback_source(trend_archive, engagement_db, kb, ctx.film_id, query)
            else:
                source = trend_source(trend_archive, kb, query)
        return RetrievalResult(
            valid_sources=[source] if source else [], excluded_sources=excluded, policies=policies,
            retrieval_mode="track2_trends" if query else "unsupported_trend_filter",
        )

    if ctx.is_brand_account or ctx.needs_clarification or ctx.intent in SHORT_CIRCUIT_INTENTS:
        return RetrievalResult(valid_sources=[], excluded_sources=excluded, policies=policies)

    if ctx.intent == "spoiler":
        return RetrievalResult(valid_sources=[p for p in policies if p["source_id"] == "POL005"],
                               excluded_sources=excluded, policies=policies)

    valid_sources: list[dict[str, Any]] = []

    # 1. Structured Schedule Lookup when schedule intent or film+episode resolved
    sched_valid: list[dict[str, Any]] = []
    sched_excluded: list[ExcludedSource] = []
    if ctx.intent == "schedule":
        sched_valid, sched_excluded = _retrieve_schedules(ctx, kb)
        valid_sources.extend(sched_valid)
        excluded.extend(sched_excluded)

    # 2. Film Information Lookup (also when single movie has no Schedule_History rows and was asked generally)
    film_rec = kb.get_record(ctx.film_id) if ctx.film_id else None
    is_movie_without_schedule = (
        ctx.intent == "schedule"
        and ctx.episode_number is None
        and bool(film_rec and str(film_rec.get("content_type") or "").lower() == "movie")
        and not sched_valid
        and not sched_excluded
    )
    if (ctx.intent in {"film_info", "film_runtime", "feedback_positive", "feedback_review"} or is_movie_without_schedule) and ctx.film_id:
        for row in kb.get_catalog_knowledge(ctx.film_id):
            if row.get("topic") == "film_information":
                if ctx.intent == "film_runtime" and not re.search(
                    r"\bthoi luong\s*:\s*\d+\s*phut\b", strip_accents(str(row.get("content") or ""))
                ):
                    continue
                ok, reason, detail = check_temporal_validity(row, ctx.effective_query_time, ctx.as_of_time)
                if ok:
                    enriched = dict(row)
                    enriched["_score"] = 9.0
                    enriched["_summary"] = row.get("title") or "Thông tin phim"
                    if is_movie_without_schedule and film_rec is not None:
                        enriched["content_type"] = film_rec.get("content_type")
                        enriched["release_at"] = film_rec.get("release_at")
                    valid_sources.append(enriched)
                else:
                    excluded.append(
                        ExcludedSource(
                            source_id=row["source_id"],
                            source_table=row["source_table"],
                            reason=reason or "INVALID",
                            detail=detail or "",
                            snapshot=row,
                        )
                    )

    # 2b. Positive feedback without a film KB record & off-topic scope notice ground on platform intro (KB0001)
    if ctx.intent in {"feedback_positive", "feedback_review", "off_topic"} and not valid_sources:
        knowledge_rows = kb.get_table("knowledge")
        platform_row = next(
            (r for r in knowledge_rows if r.get("source_id") == "KB0001"),
            next((r for r in knowledge_rows if r.get("topic") == "platform_information"), None),
        )
        if platform_row is not None:
            ok, reason, detail = check_temporal_validity(platform_row, ctx.effective_query_time, ctx.as_of_time)
            if ok:
                enriched = dict(platform_row)
                enriched["_score"] = 5.0
                enriched["_summary"] = platform_row.get("title") or "Giới thiệu LumaPlay"
                valid_sources.append(enriched)
            else:
                excluded.append(
                    ExcludedSource(
                        source_id=platform_row["source_id"],
                        source_table=platform_row["source_table"],
                        reason=reason or "INVALID",
                        detail=detail or "",
                        snapshot=platform_row,
                    )
                )

    # 3. Fast Pre-Indexed Hybrid BM25 + Temporal Filter on General Knowledge & QA
    if (not valid_sources and ctx.intent not in {"schedule", "film_info", "film_runtime", "feedback_positive", "feedback_review", "off_topic"}) or ctx.intent in {
        "pricing", "promo", "technical_support", "qa", "general",
    }:
        rows, doc_tokens, doc_lengths, df, avg_len = kb.get_general_and_qa_index()
        ranked, retrieval_mode = hybrid_rank_cached(
            ctx.rewritten_query,
            rows,
            doc_tokens,
            doc_lengths,
            df,
            avg_len,
            ctx.intent,
            embed_client=embed_client,
        )
        for _score, row in ranked:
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
        retrieval_mode=retrieval_mode,
    )
