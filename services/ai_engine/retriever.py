"""M1 Time-Aware Hybrid Retriever: strict point-in-time filtering + fast pre-indexed BM25."""

from __future__ import annotations

from collections import Counter
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .context import ResolvedContext
from .embeddings import OllamaEmbeddingClient, cosine_similarity, expand_retrieval_query
from .kb import KnowledgeBase, _BM25_STOPWORDS, hybrid_rank_cached
from .text_utils import format_vn_datetime, parse_iso_datetime, strip_accents, tokenize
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


_UNANSWERABLE_FACET_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\b(?:thuyet minh|long tieng)\b", ("thuyet minh", "long tieng")),
    (r"\b(?:phu de|vietsub|engsub)\b", ("phu de", "vietsub", "engsub")),
    (
        r"\b(?:dien vien|ai dong|cast|dao dien|tac gia|bien kich|nha san xuat|ekip)\b",
        ("dien vien", "dao dien", "tac gia", "bien kich", "nha san xuat"),
    ),
    (r"\b(?:nhac phim|ost|bai hat|ca si)\b", ("nhac phim", "ost", "bai hat", "ca si")),
    (r"\b(?:imdb|giai thuong|doanh thu|kinh phi|nam san xuat)\b", ("imdb", "giai thuong", "doanh thu", "kinh phi", "nam san xuat")),
)

_LATEST_EP_RE = re.compile(
    r"\b(?:tap\s+(?:nao\s+)?(?:moi|gan)\s+(?:nhat|ra|day)|moi\s+nhat|gan\s+nhat|vua\s+ra|moi\s+ra|sap\s+ra|toi\s+tap\s+may|den\s+tap\s+may)\b"
)
_CHANNEL_ASK_RE = re.compile(r"\b(?:kenh\s+nao|nen\s+tang\s+nao|xem\s+o\s+dau|phat\s+o\s+dau|chieu\s+o\s+dau)\b")
_FILM_DIRECTED_RE = re.compile(
    r"\b(?:phim|tac\s+pham|bo\s+nay|tap|ep|chieu|lich|kenh|nen\s+tang|noi\s+dung|ke\s+ve|noi\s+ve|"
    r"cot\s+truyen|tom\s+tat|moi\s+nhat|gan\s+nhat|vua\s+ra|moi\s+ra|mo\s+duoc|xem\s+duoc|xem\s+o|"
    r"thoi\s+luong|bao\s+lau|may\s+phut|goi\s+toi\s+thieu|goi\s+thap\s+nhat|the\s+loai|phim\s+le|phim\s+bo)\b"
)


def _has_unanswerable_missing_facet(query_text: str, candidate_docs: list[dict[str, Any]]) -> bool:
    """Return True when the user asks about a facet completely absent from all retrieved valid docs."""
    ascii_q = strip_accents(query_text)
    corpus = " ".join(
        strip_accents(
            f"{d.get('title', '')} {d.get('question', '')} {d.get('content', '')} "
            f"{d.get('answer', '')} {d.get('note', '')}"
        )
        for d in candidate_docs
    )
    for pattern, required_terms in _UNANSWERABLE_FACET_PATTERNS:
        if re.search(pattern, ascii_q):
            if not any(term in corpus for term in required_terms):
                return True
    return False


def _episodes_lookup(kb: KnowledgeBase, film_id: str) -> dict[int, dict[str, Any]]:
    by_ep: dict[int, dict[str, Any]] = {}
    for ep in kb.get_table("episodes"):
        if ep.get("film_id") == film_id and ep.get("episode_number") is not None:
            by_ep[int(ep["episode_number"])] = ep
    return by_ep


def _enrich_schedule_rag_docs(
    sched_valid: list[dict[str, Any]],
    ctx: ResolvedContext,
    kb: KnowledgeBase,
    film_rec: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    film_title = (film_rec or {}).get("title") or ctx.film_title or ctx.film_id or "phim"
    ep_map = _episodes_lookup(kb, ctx.film_id) if ctx.film_id else {}
    enriched_docs: list[dict[str, Any]] = []
    for row in sched_valid:
        doc = dict(row)
        ep_no = doc.get("episode_number")
        ep_info = ep_map.get(int(ep_no)) if ep_no is not None else None
        ep_title = str((ep_info or {}).get("title") or "").strip()
        duration_min = (ep_info or {}).get("duration_min")
        air_dt = parse_iso_datetime(doc.get("air_time"))
        air_str = format_vn_datetime(air_dt) if air_dt else ""
        channel = str(doc.get("channel") or "LumaPlay")
        is_released = bool(air_dt is not None and air_dt <= ctx.effective_query_time)
        doc["_air_ts"] = air_dt.timestamp() if air_dt else 0.0
        doc["_released"] = is_released
        if ep_title:
            doc["episode_title"] = ep_title
        if duration_min is not None:
            doc["duration_min"] = duration_min
        doc["_rag_text"] = (
            f"Lịch phát sóng lịch chiếu tập {ep_no} {ep_title} phim {film_title} "
            f"lúc {air_str} trên kênh nền tảng {channel}. "
            f"{'Tập đã phát sóng.' if is_released else 'Tập sắp phát sóng.'} "
            f"{f'Thời lượng {duration_min} phút. ' if duration_min else ''}"
            f"{doc.get('note') or ''}"
        ).strip()
        enriched_docs.append(doc)
    return enriched_docs


def _rank_film_docs_rag(
    query_text: str,
    film_docs: list[dict[str, Any]],
    embed_client: OllamaEmbeddingClient | None,
    effective_query_time: datetime,
) -> tuple[list[dict[str, Any]], str]:
    """Score valid film/schedule RAG candidates using Vietnamese BM25 + optional Ollama Semantic RRF."""
    if not film_docs:
        return [], "bm25_only"

    expanded_query = expand_retrieval_query(query_text)
    ascii_orig = strip_accents(query_text)
    q_tokens = {tok for tok in tokenize(expanded_query, include_ascii=True) if tok not in _BM25_STOPWORDS and len(tok) > 1}

    doc_texts = [str(d.get("_rag_text") or f"{d.get('title', '')}. {d.get('content', '')}") for d in film_docs]
    tokenized = [Counter(tokenize(t, include_ascii=True)) for t in doc_texts]
    lengths = [sum(c.values()) for c in tokenized]
    avg_len = sum(lengths) / max(len(lengths), 1)
    df: Counter[str] = Counter()
    for c in tokenized:
        df.update(c.keys())

    n_docs = len(film_docs)
    bm25_scores: dict[int, float] = {}
    for idx, (counts, length) in enumerate(zip(tokenized, lengths)):
        if not length or not q_tokens:
            bm25_scores[idx] = 0.0
            continue
        sc = 0.0
        for term in q_tokens.intersection(counts):
            freq_df = df[term]
            idf = math.log1p((n_docs - freq_df + 0.5) / (freq_df + 0.5))
            tf = counts[term]
            sc += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / max(avg_len, 1.0)))
        bm25_scores[idx] = sc

    vec_scores: dict[int, float] = {}
    mode = "bm25_only"
    if embed_client is not None and embed_client.is_enabled:
        dvecs = embed_client.embed_documents(doc_texts)
        qvec = embed_client.embed_query(expanded_query)
        if dvecs is not None and qvec is not None and len(dvecs) == len(film_docs):
            mode = "hybrid_bm25_vector_rrf"
            for idx, dv in enumerate(dvecs):
                vec_scores[idx] = float(cosine_similarity(qvec, dv))

    bm25_order = sorted(range(n_docs), key=lambda i: (-bm25_scores[i], film_docs[i]["source_id"]))
    bm25_rank = {idx: r for r, idx in enumerate(bm25_order, start=1) if bm25_scores[idx] > 0}
    vec_order = sorted(vec_scores.keys(), key=lambda i: (-vec_scores[i], film_docs[i]["source_id"]))
    vec_rank = {idx: r for r, idx in enumerate(vec_order, start=1) if vec_scores[idx] >= 0.55}

    wants_latest = bool(_LATEST_EP_RE.search(ascii_orig))
    wants_channel = bool(_CHANNEL_ASK_RE.search(ascii_orig))
    released_idx = [i for i, d in enumerate(film_docs) if d["source_table"] == "schedule_history" and d.get("_released")]
    latest_rel_idx = max(released_idx, key=lambda i: (film_docs[i].get("_air_ts", 0.0), film_docs[i].get("episode_number") or 0)) if released_idx else None
    upcoming_idx = [i for i, d in enumerate(film_docs) if d["source_table"] == "schedule_history" and not d.get("_released")]
    next_up_idx = min(upcoming_idx, key=lambda i: (film_docs[i].get("_air_ts", 0.0), film_docs[i].get("episode_number") or 0)) if upcoming_idx else None

    scored_rows: list[tuple[float, dict[str, Any]]] = []
    for idx, doc in enumerate(film_docs):
        rb = bm25_rank.get(idx)
        rv = vec_rank.get(idx)
        rrf = (1.0 / (60 + rb) if rb else 0.0) + (1.0 / (60 + rv) if rv else 0.0)
        wants_ep_count = bool(re.search(r"\b(?:co\s+may\s+tap|bao\s+nhieu\s+tap)\b", ascii_orig))
        # Preserve deterministic ordering signals for latest/channel/plot/episode-count asks over schedule/film rows
        if wants_ep_count and doc.get("topic") == "film_information":
            rrf += 0.08
        elif wants_latest and doc["source_table"] == "schedule_history":
            if idx == latest_rel_idx:
                rrf += 0.05
            elif idx == next_up_idx:
                rrf += 0.03
        elif wants_channel and doc["source_table"] == "schedule_history":
            rrf += 0.03
        elif doc.get("topic") == "film_information" and not wants_latest:
            if doc.get("content_type") == "movie" or any(
                k in ascii_orig for k in ("noi dung", "ke ve", "noi ve", "cot truyen", "tom tat", "the loai", "goi ", "mo duoc", "xem duoc", "ten")
            ):
                rrf += 0.05

        copy_doc = dict(doc)
        copy_doc["_score"] = round(9.0 + rrf * 100.0 if bm25_scores[idx] > 0 or vec_scores.get(idx, 0.0) >= 0.6 else 5.0 + rrf * 100.0, 4)
        copy_doc["_bm25_score"] = round(bm25_scores[idx], 4)
        copy_doc["_vector_score"] = round(vec_scores.get(idx, 0.0), 4)
        scored_rows.append((copy_doc["_score"], copy_doc))

    scored_rows.sort(key=lambda item: (-item[0], item[1]["source_id"]))
    return [row for _, row in scored_rows], mode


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
    film_rec = kb.get_record(ctx.film_id) if ctx.film_id else None
    is_movie = bool(film_rec and str(film_rec.get("content_type") or "").lower() == "movie")

    # 1. Feedback & off-topic paths preserve strict film_information / KB0001 grounding
    if ctx.intent in {"feedback_positive", "feedback_review", "off_topic"}:
        if ctx.intent in {"feedback_positive", "feedback_review"} and ctx.film_id:
            for row in kb.get_catalog_knowledge(ctx.film_id):
                if row.get("topic") == "film_information":
                    ok, reason, detail = check_temporal_validity(row, ctx.effective_query_time, ctx.as_of_time)
                    if ok:
                        enriched = dict(row)
                        enriched["_score"] = 9.0
                        enriched["_summary"] = row.get("title") or "Thông tin phim"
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
        if not valid_sources:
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
        return RetrievalResult(valid_sources=valid_sources[:5], excluded_sources=excluded, policies=policies, retrieval_mode=retrieval_mode)

    # 2. Schedule / explicit episode queries retain strict point-in-time schedule grounding
    sched_valid: list[dict[str, Any]] = []
    sched_excluded: list[ExcludedSource] = []
    if ctx.film_id:
        sched_valid, sched_excluded = _retrieve_schedules(ctx, kb)
        excluded.extend(sched_excluded)

    if ctx.intent == "schedule" or ctx.episode_number is not None:
        if sched_valid:
            sched_docs = _enrich_schedule_rag_docs(sched_valid, ctx, kb, film_rec)
            ranked_sched, sched_mode = _rank_film_docs_rag(ctx.rewritten_query, sched_docs, embed_client, ctx.effective_query_time)
            return RetrievalResult(
                valid_sources=ranked_sched[:5],
                excluded_sources=excluded,
                policies=policies,
                retrieval_mode=sched_mode,
            )
        if ctx.episode_number is not None or not is_movie:
            return RetrievalResult(valid_sources=[], excluded_sources=excluded, policies=policies, retrieval_mode=retrieval_mode)

    # 3. Unified Multi-Source Hybrid RAG: Film Docs (Film Info + Schedules/Durations) & General KB/QA
    rows, doc_tokens, doc_lengths, df, avg_len = kb.get_general_and_qa_index()
    general_ranked, retrieval_mode = hybrid_rank_cached(
        ctx.rewritten_query,
        rows,
        doc_tokens,
        doc_lengths,
        df,
        avg_len,
        ctx.intent,
        embed_client=embed_client,
    )
    general_valid: list[dict[str, Any]] = []
    for _score, row in general_ranked:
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
        general_valid.append(row)

    film_docs: list[dict[str, Any]] = []
    if ctx.film_id:
        for row in kb.get_catalog_knowledge(ctx.film_id):
            topic = row.get("topic")
            if topic == "film_information":
                if ctx.intent == "film_runtime" and not re.search(
                    r"\bthoi luong\s*:\s*\d+\s*phut\b", strip_accents(str(row.get("content") or ""))
                ):
                    continue
                ok, reason, detail = check_temporal_validity(row, ctx.effective_query_time, ctx.as_of_time)
                if ok:
                    enriched = dict(row)
                    enriched["_summary"] = row.get("title") or "Thông tin phim"
                    film_title = (film_rec or {}).get("title") or ctx.film_title or ""
                    valid_eps = sorted({int(s["episode_number"]) for s in sched_valid if s.get("episode_number") is not None})
                    if film_rec is not None:
                        enriched["content_type"] = film_rec.get("content_type")
                        if is_movie and film_rec.get("release_at"):
                            enriched["release_at"] = film_rec.get("release_at")
                    if valid_eps:
                        enriched["_valid_episode_numbers"] = valid_eps
                    if is_movie:
                        rel_txt = format_vn_datetime(film_rec["release_at"]) if film_rec and film_rec.get("release_at") else ""
                        enriched["_rag_text"] = (
                            f"Phim {film_title} là phim lẻ (không chia tập, 1 tập trọn bộ, phát hành {rel_txt} "
                            f"trên kênh nền tảng LumaPlay). Nội dung cốt truyện tóm tắt thể loại: {row.get('content') or ''}"
                        ).strip()
                    else:
                        ep_txt = f"gồm {len(valid_eps)} tập đã công bố (tập {min(valid_eps)} đến tập {max(valid_eps)})" if valid_eps else "phim bộ series"
                        enriched["_rag_text"] = (
                            f"Phim {film_title} là phim bộ ({ep_txt}). Xem trên kênh nền tảng LumaPlay. "
                            f"Nội dung cốt truyện tóm tắt thể loại: {row.get('content') or ''}"
                        ).strip()
                    film_docs.append(enriched)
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

        # Series runtime support: use point-in-time valid release_schedule KB docs with duration
        if ctx.intent == "film_runtime" and not film_docs:
            runtime_rows: list[dict[str, Any]] = []
            valid_sched_eps = {
                int(s["episode_number"])
                for s in sched_valid
                if s.get("episode_number") is not None
            }
            for row in kb.get_catalog_knowledge(ctx.film_id):
                if row.get("topic") == "release_schedule" and re.search(
                    r"\bthoi luong\s*:?\s*\d+\s*phut\b", strip_accents(str(row.get("content") or ""))
                ):
                    ok, reason, detail = check_temporal_validity(row, ctx.effective_query_time, ctx.as_of_time)
                    if ok:
                        ep_match = re.search(r"\btap\s+(\d+)\b", strip_accents(str(row.get("content") or "")))
                        ep_num = row.get("episode_number") or (int(ep_match.group(1)) if ep_match else None)
                        if valid_sched_eps and ep_num is not None and ep_num not in valid_sched_eps:
                            continue
                        r_copy = dict(row)
                        if ep_num is not None:
                            r_copy["episode_number"] = ep_num
                        r_copy["_summary"] = f"{row.get('title')} ({row.get('source_id')})"
                        r_copy["_rag_text"] = f"{row.get('title', '')}. {row.get('content', '')}"
                        runtime_rows.append(r_copy)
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
            runtime_rows.sort(key=lambda r: (r.get("episode_number") or 0, r["source_id"]))
            film_docs.extend(runtime_rows)

        if sched_valid and ctx.intent not in {"film_runtime"}:
            film_docs.extend(_enrich_schedule_rag_docs(sched_valid, ctx, kb, film_rec))

    # 4. Guard against out-of-KB facets (e.g., subtitles/voiceover/cast) unless KB actually mentions them
    all_candidates = general_valid + film_docs
    if _has_unanswerable_missing_facet(ctx.rewritten_query, all_candidates):
        return RetrievalResult(valid_sources=[], excluded_sources=excluded, policies=policies, retrieval_mode=retrieval_mode)

    ascii_orig = strip_accents(ctx.rewritten_query)
    ascii_exp = strip_accents(expand_retrieval_query(ctx.rewritten_query))
    has_film_mention = bool(ctx.film_title and strip_accents(ctx.film_title) in ascii_orig)
    query_targets_film = bool(
        ctx.intent in {"film_info", "film_runtime"}
        or (ctx.intent == "schedule" and is_movie)
        or has_film_mention
        or _FILM_DIRECTED_RE.search(ascii_orig)
        or _FILM_DIRECTED_RE.search(ascii_exp)
    )

    ranked_film: list[dict[str, Any]] = []
    film_mode = retrieval_mode
    if film_docs and query_targets_film:
        ranked_film, film_mode = _rank_film_docs_rag(ctx.rewritten_query, film_docs, embed_client, ctx.effective_query_time)
        if retrieval_mode == "bm25_only" and film_mode != "bm25_only":
            retrieval_mode = film_mode

    # Arbitration: general platform/pricing/promo/tech/device matches beat film docs unless query specifically asks about the film
    if ctx.intent == "film_runtime":
        valid_sources = ranked_film
    else:
        ascii_nomention = re.sub(r"@\w+", " ", ascii_orig).strip()
        is_film_tier_ask = bool(
            ranked_film
            and any(k in ascii_orig for k in ("mo duoc", "xem duoc", "thap nhat", "toi thieu", "goi nao", "can goi"))
            and (
                has_film_mention
                or "phim" in ascii_orig
                or "nay" in ascii_orig
                or not any(g in ascii_orig for g in ("gia ", "bao nhieu", "quyen loi", "dang ky", "gia han", "nang ", "chuyen goi"))
            )
        )
        if ctx.intent == "pricing" and general_valid and not is_film_tier_ask:
            valid_sources = general_valid
        elif ctx.intent in {"promo", "technical_support"} and general_valid:
            valid_sources = general_valid
        elif general_valid and not is_film_tier_ask and any(
            k in ascii_nomention
            for k in (
                "lumaplay la gi", "dung lumaplay", "nen tang lumaplay",
                "thiet bi", "nuoc ngoai", "ngoai tuyen", "offline", "4k",
                "ho tro", "tai khoan", "mat khau", "hoan tien", "gia han",
            )
        ):
            valid_sources = general_valid
        elif ranked_film:
            valid_sources = ranked_film
        else:
            valid_sources = general_valid

    return RetrievalResult(
        valid_sources=valid_sources[:5],
        excluded_sources=excluded,
        policies=policies,
        retrieval_mode=retrieval_mode,
    )
