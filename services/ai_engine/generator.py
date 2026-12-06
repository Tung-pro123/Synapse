"""M2 Grounded Generator & M3 Abstention / Clarification Router."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .context import ResolvedContext
from .kb import KnowledgeBase
from .llm_client import RotatingLLMClient
from .retriever import RetrievalResult
from .text_utils import format_vn_datetime, strip_accents


@dataclass
class DraftResponse:
    """Draft response before M4 verification."""

    answer: str
    citations: list[str] = field(default_factory=list)
    confidence: float = 0.0
    recommended_action: str = "handoff"
    generation_mode: str = "deterministic"


def _select_used_sources(ctx: ResolvedContext, valid_sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select only the minimal sources genuinely needed to answer, avoiding top-k citation bloat."""
    if not valid_sources:
        return []
    sched_sources = [s for s in valid_sources if s["source_table"] == "schedule_history"]
    if sched_sources:
        return sched_sources[:2] if ctx.episode_number is None else sched_sources[:1]

    ascii_query = strip_accents(ctx.rewritten_query)
    if ctx.intent == "pricing" and any(kw in ascii_query for kw in ("cac goi", "bang gia", "re nhat", "tat ca", "nhung goi")):
        pricing_sources = [s for s in valid_sources if s.get("topic") == "pricing"]
        if pricing_sources:
            return pricing_sources[:2]

    return valid_sources[:1]


def _render_deterministic_answer(ctx: ResolvedContext, used_sources: list[dict[str, Any]], kb: KnowledgeBase) -> str:
    first = used_sources[0]
    table = first["source_table"]

    if table == "schedule_history":
        if len(used_sources) == 1:
            film = kb.find_film(film_id=first.get("film_id"))
            film_name = (film or {}).get("title") or ctx.film_title or first.get("film_id") or "phim"
            ep_no = first.get("episode_number")
            air_str = format_vn_datetime(first.get("air_time"))
            channel = first.get("channel") or "LumaPlay"
            note = first.get("note")
            base = f"Tập {ep_no} phim {film_name} có lịch phát sóng lúc {air_str} trên {channel}."
            if note and "ban đầu" not in note.lower() and "đã phát" not in note.lower():
                base += f" ({note}.)"
            return base
        parts = []
        for s in used_sources:
            parts.append(f"Tập {s.get('episode_number')} lúc {format_vn_datetime(s.get('air_time'))}")
        film_name = ctx.film_title or first.get("film_id") or "phim"
        return f"Lịch phát sóng phim {film_name} trên LumaPlay: " + "; ".join(parts) + "."

    if table == "knowledge":
        if len(used_sources) == 1:
            return first.get("content", "").strip()
        return " ".join(s.get("content", "").strip() for s in used_sources)

    if table == "qa":
        return first.get("answer", "").strip()

    return str(first.get("rule") or first.get("content") or "").strip()


def _build_llm_prompts(
    ctx: ResolvedContext,
    used_sources: list[dict[str, Any]],
    policies: list[dict[str, Any]],
) -> tuple[str, str]:
    system_prompt = (
        "Bạn là trợ lý CSKH chính thức của nền tảng phim LumaPlay.\n"
        "QUY TẮC BẮT BUỘC:\n"
        "1. Chỉ trả lời dựa trên các bản ghi BẰNG CHỨNG HỢP LỆ được cung cấp, KHÔNG tự suy diễn hoặc bịa số liệu.\n"
        "2. Trả lời ngắn gọn (1-3 câu), lịch sự, tuân thủ Brand_Policy.\n"
        "3. Chỉ liệt kê vào mảng 'citations' đúng source_id của bản ghi bạn thực sự dùng trong câu trả lời.\n"
        "4. Trả về JSON đúng schema: "
        '{"answer": string, "citations": [string], "confidence": number, "recommended_action": "auto_reply"|"clarify"|"handoff"}.'
    )
    user_payload = {
        "question": ctx.rewritten_query,
        "as_of_time": ctx.effective_query_time.isoformat(),
        "brand_policies": [{"source_id": p["source_id"], "rule": p.get("rule")} for p in policies],
        "valid_evidence": [
            {
                "source_id": s["source_id"],
                "source_table": s["source_table"],
                "air_time_vn": format_vn_datetime(s.get("air_time")) if s.get("air_time") else None,
                "episode_number": s.get("episode_number"),
                "channel": s.get("channel"),
                "note": s.get("note"),
                "title": s.get("title"),
                "content": s.get("content") or s.get("answer"),
            }
            for s in used_sources
        ],
    }
    return system_prompt, json.dumps(user_payload, ensure_ascii=False)


def generate_draft(
    ctx: ResolvedContext,
    retrieval: RetrievalResult,
    kb: KnowledgeBase,
    llm_client: RotatingLLMClient | None = None,
) -> DraftResponse:
    """Generate grounded response or abstain cleanly when context/evidence is insufficient (M2 & M3)."""
    # 1. Explicit complaint / refund -> immediate handoff
    if ctx.intent == "refund_complaint":
        return DraftResponse(
            answer=(
                "LumaPlay rất tiếc về sự cố bạn gặp phải. Yêu cầu kiểm tra giao dịch và hỗ trợ hoàn tiền "
                "đang được chuyển tới nhân viên CSKH để xử lý trực tiếp cho bạn."
            ),
            citations=[],
            confidence=0.35,
            recommended_action="handoff",
            generation_mode="policy_handoff",
        )

    # 2. Missing/ambiguous entity reference -> clarify
    if ctx.needs_clarification:
        if ctx.ambiguity_reason == "ambiguous_film_for_episode" and ctx.candidate_films:
            film_names = ", ".join(f"'{f['title']}'" for f in ctx.candidate_films[:3])
            msg = (
                f"Hiện tại có nhiều phim có Tập {ctx.episode_number} ({film_names}). "
                "Bạn vui lòng cho LumaPlay biết tên phim bạn đang quan tâm để mình tra đúng lịch phát sóng nhé."
            )
        elif ctx.ambiguity_reason == "missing_episode_reference":
            msg = (
                "Bạn vui lòng cho LumaPlay biết rõ tên phim và số tập bạn muốn hỏi để mình kiểm tra "
                "lịch phát sóng chính xác nhé."
            )
        else:
            msg = (
                "Bạn vui lòng cung cấp thêm tên phim hoặc số tập cụ thể để LumaPlay hỗ trợ tra cứu "
                "thông tin chính xác nhất ạ."
            )
        return DraftResponse(
            answer=msg,
            citations=[],
            confidence=0.35,
            recommended_action="clarify",
            generation_mode="clarify_rule",
        )

    # 3. No valid source at query time -> anti-hallucination abstention
    if not retrieval.valid_sources:
        has_expired = any(e.reason == "EXPIRED" for e in retrieval.excluded_sources)
        has_future = any(e.reason == "FUTURE_LEAK" for e in retrieval.excluded_sources)
        if has_expired and not has_future:
            msg = (
                "Hiện tại thông tin/chương trình bạn hỏi đã hết hiệu lực hoặc tạm hoãn và LumaPlay chưa có "
                "nguồn cập nhật mới còn hiệu lực tại thời điểm này. Mình xin phép chuyển nhân viên hỗ trợ kiểm tra cho bạn."
            )
        elif has_future:
            msg = (
                "Tại thời điểm bạn hỏi, LumaPlay chưa có thông tin công bố chính thức cho nội dung này. "
                "Mình xin phép chuyển nhân viên hỗ trợ phản hồi thêm cho bạn nhé."
            )
        else:
            msg = (
                "LumaPlay chưa tìm thấy nguồn thông tin chính thức còn hiệu lực để trả lời câu hỏi này. "
                "Mình xin phép chuyển yêu cầu sang nhân viên hỗ trợ để kiểm tra và phản hồi bạn."
            )
        return DraftResponse(
            answer=msg,
            citations=[],
            confidence=0.25,
            recommended_action="handoff",
            generation_mode="abstain_no_valid_source",
        )

    # 4. Valid evidence available -> select minimal used sources and generate grounded answer
    used_sources = _select_used_sources(ctx, retrieval.valid_sources)
    valid_ids = [s["source_id"] for s in used_sources]

    if llm_client is not None and llm_client.is_enabled:
        sys_prompt, usr_prompt = _build_llm_prompts(ctx, used_sources, retrieval.policies)
        llm_out = llm_client.generate_json(sys_prompt, usr_prompt)
        if isinstance(llm_out, dict) and isinstance(llm_out.get("answer"), str) and llm_out["answer"].strip():
            raw_citations = llm_out.get("citations")
            citations = [str(c).strip() for c in raw_citations] if isinstance(raw_citations, list) else valid_ids
            action = str(llm_out.get("recommended_action") or "auto_reply").strip()
            if action not in {"auto_reply", "clarify", "handoff"}:
                action = "auto_reply"
            try:
                conf = float(llm_out.get("confidence", 0.9))
            except (TypeError, ValueError):
                conf = 0.9
            conf = max(0.0, min(1.0, conf))
            return DraftResponse(
                answer=llm_out["answer"].strip(),
                citations=citations,
                confidence=conf,
                recommended_action=action,
                generation_mode=f"llm:{llm_client.provider}",
            )

    # Deterministic grounded synthesis (fast, 0-latency, 100% factual)
    answer = _render_deterministic_answer(ctx, used_sources, kb)
    confidence = 0.95 if not ctx.used_history else 0.91
    return DraftResponse(
        answer=answer,
        citations=valid_ids,
        confidence=confidence,
        recommended_action="auto_reply",
        generation_mode="deterministic_grounded",
    )
