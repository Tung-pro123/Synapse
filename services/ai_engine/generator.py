"""M2 Grounded Generator & M3 Policy-Compliant Abstention / Escalation / Clarification Router."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .context import ResolvedContext
from .kb import KnowledgeBase
from .llm_client import RotatingLLMClient
from .retriever import RetrievalResult
from .text_utils import format_vn_datetime, mask_pii, parse_iso_datetime, strip_accents

MAX_PUBLIC_REPLY_CHARS = 350


@dataclass
class DraftResponse:
    """Draft response before M4 verification."""

    answer: str
    citations: list[str] = field(default_factory=list)
    confidence: float = 0.0
    recommended_action: str = "handoff"
    generation_mode: str = "deterministic"
    escalation_reason: str | None = None


def _clip_reply(text: str, limit: int = MAX_PUBLIC_REPLY_CHARS) -> str:
    cleaned = " ".join(text.split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[: limit - 1]
    last_dot = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if last_dot > limit // 2:
        return cut[: last_dot + 1].strip()
    last_space = cut.rfind(" ")
    if last_space > limit // 2:
        return cut[:last_space].strip() + "…"
    return cut.strip() + "…"


_LATEST_EP_RE = re.compile(
    r"\b(?:tap\s+(?:nao\s+)?(?:moi|gan)\s+(?:nhat|ra|day)|moi\s+nhat|gan\s+nhat|vua\s+ra|moi\s+ra|sap\s+ra|toi\s+tap\s+may|den\s+tap\s+may)\b"
)
_CHANNEL_ASK_RE = re.compile(r"\b(?:kenh\s+nao|nen\s+tang\s+nao|xem\s+o\s+dau|phat\s+o\s+dau|chieu\s+o\s+dau)\b")


def _is_latest_episode_ask(ctx: ResolvedContext) -> bool:
    return bool(_LATEST_EP_RE.search(strip_accents(ctx.rewritten_query)))


def _asks_channel(ctx: ResolvedContext) -> bool:
    return bool(_CHANNEL_ASK_RE.search(strip_accents(ctx.rewritten_query)))


def _asks_schedule_or_latest_or_channel(ctx: ResolvedContext) -> bool:
    ascii_q = strip_accents(ctx.rewritten_query)
    return bool(
        ctx.intent == "schedule"
        or _LATEST_EP_RE.search(ascii_q)
        or _CHANNEL_ASK_RE.search(ascii_q)
        or re.search(r"\b(?:lich\s+chieu|phat\s+song|may\s+gio|khi\s+nao)\b", ascii_q)
    )


def _select_used_sources(ctx: ResolvedContext, valid_sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select only the minimal sources genuinely needed to answer, avoiding top-k citation bloat."""
    if not valid_sources:
        return []
    if _is_episode_count_query(ctx):
        film_info = [s for s in valid_sources if s.get("topic") == "film_information"]
        if film_info:
            return film_info[:1]

    sched_sources = [s for s in valid_sources if s["source_table"] == "schedule_history"]
    wants_sched = bool(
        sched_sources
        and (
            valid_sources[0]["source_table"] == "schedule_history"
            or ctx.intent == "schedule"
            or _is_latest_episode_ask(ctx)
            or _asks_channel(ctx)
        )
    )
    if wants_sched:
        if ctx.episode_number is not None:
            return sched_sources[:1]
        if _is_latest_episode_ask(ctx):
            released = []
            upcoming = []
            for s in sched_sources:
                air_dt = parse_iso_datetime(s.get("air_time"))
                if air_dt is not None and air_dt <= ctx.effective_query_time:
                    released.append((air_dt, int(s.get("episode_number") or 0), s))
                else:
                    upcoming.append((air_dt or ctx.effective_query_time, int(s.get("episode_number") or 0), s))
            if released:
                released.sort(key=lambda item: (item[0], item[1], item[2]["source_id"]), reverse=True)
                chosen = [released[0][2]]
                if upcoming:
                    upcoming.sort(key=lambda item: (item[0], item[1], item[2]["source_id"]))
                    chosen.append(upcoming[0][2])
                return chosen
            upcoming.sort(key=lambda item: (item[0], item[1], item[2]["source_id"]))
            return [upcoming[0][2]]
        if _asks_channel(ctx):
            by_channel: list[dict[str, Any]] = []
            seen_ch: set[str] = set()
            for s in sorted(sched_sources, key=lambda r: (r.get("episode_number") or 0, r["source_id"]), reverse=True):
                ch = str(s.get("channel") or "LumaPlay")
                if ch not in seen_ch:
                    seen_ch.add(ch)
                    by_channel.append(s)
                if len(by_channel) >= 2:
                    break
            return by_channel
        return sorted(sched_sources, key=lambda r: (r.get("episode_number") or 0, r["source_id"]))[:2]

    if ctx.intent == "film_runtime" and valid_sources[0].get("topic") == "release_schedule":
        rel_scheds = [s for s in valid_sources if s.get("topic") == "release_schedule"]
        if len(rel_scheds) > 2:
            return [rel_scheds[0], rel_scheds[-1]]
        return rel_scheds[:2]

    ascii_query = strip_accents(ctx.rewritten_query)
    if ctx.intent == "pricing" and any(kw in ascii_query for kw in ("cac goi", "bang gia", "re nhat", "tat ca", "nhung goi", "nang ", "len ", "chuyen goi")):
        pricing_sources = [s for s in valid_sources if s.get("topic") in {"pricing", "subscription"}]
        if pricing_sources:
            return pricing_sources[:2]

    return valid_sources[:1]


def _is_episode_count_query(ctx: ResolvedContext) -> bool:
    return bool(
        ctx.intent == "film_info"
        and re.search(r"\b(?:co\s+may\s+tap|bao\s+nhieu\s+tap)\b", strip_accents(ctx.raw_content))
    )


def _render_deterministic_answer(ctx: ResolvedContext, used_sources: list[dict[str, Any]], kb: KnowledgeBase) -> str:
    first = used_sources[0]
    table = first["source_table"]

    if ctx.intent == "feedback_positive":
        film_name = ctx.film_title or str(first.get("title") or "").removeprefix("Phim: ").strip()
        target_phrase = film_name if ctx.film_title else "phim trên LumaPlay"
        return _clip_reply(
            f"Cảm ơn bạn rất nhiều vì đã yêu thích {target_phrase}! "
            "LumaPlay luôn nỗ lực mang đến trải nghiệm xem phim tốt nhất cho bạn."
        )
    if ctx.intent == "feedback_review":
        name = f" về {ctx.film_title}" if ctx.film_title else ""
        return f"Cảm ơn bạn đã chia sẻ cảm nhận{name}. Điều gì ở bộ phim khiến bạn có cảm nhận đó?"
    if ctx.intent == "spoiler":
        return "Bạn yên tâm, LumaPlay sẽ tránh tiết lộ đoạn kết ở đây nhé. Chúc bạn xem phim vui!"
    if ctx.intent == "film_runtime":
        if first.get("topic") == "release_schedule":
            ep_parts: list[str] = []
            for s in used_sources:
                ascii_body = strip_accents(str(s.get("content") or ""))
                dur = re.search(r"\bthoi luong\s*:?\s*(\d+)\s*phut\b", ascii_body)
                ep_match = re.search(r"\btap\s+(\d+)\b", ascii_body)
                ep_num = s.get("episode_number") or (int(ep_match.group(1)) if ep_match else None)
                if dur and ep_num is not None:
                    ep_parts.append(f"Tập {ep_num}: {dur.group(1)} phút")
                elif dur:
                    ep_parts.append(f"{dur.group(1)} phút")
            film_name = ctx.film_title or str(first.get("title") or "phim").removeprefix("Phim: ").strip()
            if len(ep_parts) == 1:
                return _clip_reply(f"{ep_parts[0]} ({film_name}).")
            if ep_parts:
                return _clip_reply(f"Thời lượng các tập đã công bố của {film_name}: {'; '.join(ep_parts)}.")
        duration = re.search(
            r"\bthoi luong\s*:?\s*(\d+)\s*phut\b",
            strip_accents(str(first.get("content") or first.get("answer") or "")),
        )
        return f"Phim {ctx.film_title} dài {duration.group(1)} phút." if duration else ""
    if ctx.intent == "off_topic":
        return _clip_reply(
            "Nội dung này không liên quan đến phim hoặc dịch vụ xem phim của LumaPlay nên mình chưa thể hỗ trợ thông tin ngoài phạm vi này. "
            "Nếu bạn cần hỏi về phim, lịch chiếu hoặc gói cước LumaPlay, hãy nhắn cho mình nhé!"
        )

    if table == "schedule_history":
        film = kb.find_film(film_id=first.get("film_id"))
        film_name = (film or {}).get("title") or ctx.film_title or first.get("film_id") or "phim"
        if _is_latest_episode_ask(ctx):
            ep_no = first.get("episode_number")
            air_dt = parse_iso_datetime(first.get("air_time"))
            air_str = format_vn_datetime(air_dt) if air_dt else ""
            channel = first.get("channel") or "LumaPlay"
            ep_title = f" ({first['episode_title']})" if first.get("episode_title") else ""
            if air_dt is not None and air_dt <= ctx.effective_query_time:
                msg = f"Tập mới nhất hiện tại của {film_name} là Tập {ep_no}{ep_title}, đã phát sóng lúc {air_str} trên {channel}."
                if len(used_sources) > 1:
                    nxt = used_sources[1]
                    nxt_air = format_vn_datetime(nxt.get("air_time"))
                    msg += f" Tập tiếp theo (Tập {nxt.get('episode_number')}) dự kiến lúc {nxt_air} trên {nxt.get('channel') or 'LumaPlay'}."
                return _clip_reply(msg)
            return _clip_reply(
                f"Phim {film_name} chưa phát sóng tập nào tại thời điểm này; tập sắp tới là Tập {ep_no}{ep_title} lúc {air_str} trên {channel}."
            )
        if _asks_channel(ctx):
            channels = ", ".join(dict.fromkeys(str(s.get("channel") or "LumaPlay") for s in used_sources))
            ep_no = first.get("episode_number")
            air_str = format_vn_datetime(first.get("air_time"))
            return _clip_reply(
                f"Phim {film_name} phát sóng trên kênh {channels} của LumaPlay (ví dụ Tập {ep_no} lúc {air_str})."
            )
        if len(used_sources) == 1:
            ep_no = first.get("episode_number")
            air_str = format_vn_datetime(first.get("air_time"))
            channel = first.get("channel") or "LumaPlay"
            note = first.get("note")
            base = f"Tập {ep_no} phim {film_name} có lịch phát sóng lúc {air_str} trên {channel}."
            if note and "ban đầu" not in note.lower() and "đã phát" not in note.lower() and "cũ" not in note.lower():
                base += f" ({note.rstrip('.')}.)"
            return _clip_reply(base)
        parts = [f"Tập {s.get('episode_number')} lúc {format_vn_datetime(s.get('air_time'))}" for s in used_sources]
        return _clip_reply(f"Lịch phát sóng phim {film_name} trên LumaPlay: " + "; ".join(parts) + ".")

    if table == "knowledge":
        if first.get("content_type") == "movie" and _asks_schedule_or_latest_or_channel(ctx):
            rel = format_vn_datetime(first.get("release_at")) if first.get("release_at") else None
            film_name = ctx.film_title or str(first.get("title") or "Phim").removeprefix("Phim: ").strip()
            body = str(first.get("content") or "").strip()
            if rel:
                return _clip_reply(f"{film_name} là phim lẻ (không chia tập), phát hành từ {rel} trên LumaPlay. {body}")
            return _clip_reply(f"{film_name} là phim lẻ (không chia tập). {body}")
        rendered = []
        wants_ep_count = _is_episode_count_query(ctx)
        for s in used_sources:
            title = str(s.get("title") or "").strip()
            content = str(s.get("content") or "").strip()
            if wants_ep_count:
                film_name = ctx.film_title or title.removeprefix("Phim: ").strip() or "Phim"
                eps = s.get("_valid_episode_numbers") or []
                if str(s.get("content_type") or "").lower() == "movie" or "phim lẻ" in content.lower():
                    rendered.append(f"{film_name} là phim lẻ (không chia tập). {content}")
                elif eps:
                    rendered.append(
                        f"Phim {film_name} hiện có {len(eps)} tập đã công bố lịch phát sóng "
                        f"(Tập {min(eps)}–{max(eps)}) tính đến thời điểm này. {content}"
                    )
                else:
                    rendered.append(content)
            elif (
                s.get("topic") == "film_information"
                and ctx.film_title
                and ctx.film_title.lower() not in content.lower()
            ):
                rendered.append(f"Phim này là {ctx.film_title}. {content}")
            elif title and title.lower() not in content.lower() and s.get("topic") in {"subscription", "pricing", "technical_support"}:
                rendered.append(f"{title}: {content}")
            else:
                rendered.append(content)
        return _clip_reply(" ".join(rendered))

    if table == "qa":
        return _clip_reply(first.get("answer", "").strip())

    return _clip_reply(str(first.get("rule") or first.get("content") or "").strip())


def _build_llm_prompts(
    ctx: ResolvedContext,
    used_sources: list[dict[str, Any]],
    policies: list[dict[str, Any]],
) -> tuple[str, str]:
    system_prompt = (
        "Bạn là trợ lý CSKH chính thức của nền tảng phim LumaPlay.\n"
        "QUY TẮC BẮT BUỘC:\n"
        "1. Chỉ trả lời dựa trên các bản ghi BẰNG CHỨNG HỢP LỆ trong 'valid_evidence', KHÔNG tự suy diễn hoặc bịa số liệu.\n"
        "2. Trả lời ngắn gọn (1-3 câu, TỐI ĐA 350 ký tự), lịch sự, tuân thủ 'brand_policies'.\n"
        "3. Tuyệt đối KHÔNG yêu cầu người dùng cung cấp OTP, mật khẩu hay số thẻ trong bình luận công khai.\n"
        "4. Chỉ liệt kê vào mảng 'citations' đúng 'source_id' lấy từ 'valid_evidence' mà bạn thực sự dùng (TUYỆT ĐỐI KHÔNG đưa mã POL... hay mã ngoài valid_evidence vào citations).\n"
        "5. Nếu content_type là phim lẻ ('movie'), phải nêu rõ đây là phim lẻ không chia tập / không có tập mới hằng tuần; so sánh air_time_vn/release_at_vn với as_of_time để dùng đúng thì quá khứ ('đã phát hành') hay tương lai ('dự kiến chiếu'), tuyệt đối không biến ngày tháng thành số tập hay thứ trong tuần. Nếu người hỏi hỏi tập mới nhất của series, nêu tập đã phát sóng/công bố mới nhất có trong valid_evidence.\n"
        "6. Nếu 'valid_evidence' đủ căn cứ trả lời trực tiếp câu hỏi, đặt recommended_action='auto_reply' và confidence từ 0.92 đến 0.98 (>= 0.90 theo AUTO001). "
        "Nếu câu hỏi hỏi về thông tin KHÔNG CÓ trong valid_evidence (ví dụ diễn viên, đạo diễn, phụ đề, thuyết minh, nội dung ngoài KB) hoặc thiếu căn cứ, đặt recommended_action='handoff', citations=[] và confidence <= 0.45.\n"
        "7. Trả về JSON đúng schema: "
        '{"answer": string, "citations": [string], "confidence": number, "recommended_action": "auto_reply"|"clarify"|"handoff"}.'
    )
    user_payload = {
        "question": mask_pii(ctx.rewritten_query),
        "as_of_time": format_vn_datetime(ctx.effective_query_time),
        "brand_policies": [{"rule": p.get("rule")} for p in policies],
        "valid_evidence": [
            {
                "source_id": s["source_id"],
                "source_table": s["source_table"],
                "air_time_vn": format_vn_datetime(s.get("air_time")) if s.get("air_time") else None,
                "release_at_vn": format_vn_datetime(s.get("release_at")) if s.get("release_at") else None,
                "content_type": (
                    "movie (phim lẻ, không chia tập)" if s.get("content_type") == "movie" else s.get("content_type")
                ),
                "episode_number": s.get("episode_number"),
                "episode_title": s.get("episode_title"),
                "channel": s.get("channel"),
                "released": s.get("_released"),
                "note": (
                    f"Phim lẻ đã/sẽ phát hành trọn bộ từ {format_vn_datetime(s['release_at'])}, không có lịch tập mới."
                    if s.get("content_type") == "movie" and s.get("release_at") and not s.get("note")
                    else s.get("note")
                ),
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
    """Generate grounded response or abstain cleanly when context/evidence/policy requires (M2 & M3)."""
    # 1. Spam / brand account -> IGNORE (POL011 / AUTO004)
    if ctx.is_brand_account or ctx.intent == "spam":
        return DraftResponse(
            answer="",
            citations=[],
            confidence=0.95,
            recommended_action="ignore",
            generation_mode="policy_ignore",
        )

    # 2. Legal / Copyright -> ESCALATE (POL006 / AUTO003)
    if ctx.intent == "legal":
        return DraftResponse(
            answer=(
                "Cảm ơn bạn đã phản hồi. Vấn đề liên quan đến bản quyền và pháp lý đã được LumaPlay "
                "chuyển tới bộ phận chuyên trách để kiểm tra và phản hồi chính thức."
            ),
            citations=[],
            confidence=0.35,
            recommended_action="handoff",
            generation_mode="policy_legal_escalate",
            escalation_reason="legal_or_copyright_policy",
        )

    # 3. Security / Public Privacy -> ESCALATE without asking OTP/card (POL003 / POL009 / AUTO003)
    if ctx.intent == "security":
        return DraftResponse(
            answer=(
                "Để bảo vệ tài khoản, bạn vui lòng không gửi mật khẩu, mã OTP hay thông tin thẻ ở bình luận công khai. "
                "LumaPlay đã chuyển yêu cầu sang đội hỗ trợ bảo mật qua mục Trợ giúp."
            ),
            citations=[],
            confidence=0.35,
            recommended_action="handoff",
            generation_mode="policy_security_escalate",
            escalation_reason="security_or_privacy_policy",
        )

    # 4. Refund / Payment Complaint -> HUMAN_REVIEW / ESCALATE (POL004 / AUTO002)
    if ctx.intent == "refund_complaint":
        return DraftResponse(
            answer=(
                "LumaPlay rất tiếc về sự cố giao dịch bạn gặp phải. Yêu cầu kiểm tra thanh toán và hỗ trợ hoàn tiền "
                "đã được chuyển tới nhân viên CSKH tra soát trực tiếp cho bạn."
            ),
            citations=[],
            confidence=0.35,
            recommended_action="handoff",
            generation_mode="policy_refund_handoff",
            escalation_reason="payment_or_refund_review",
        )

    if ctx.intent in {"film_trends", "film_feedback_stats"} and retrieval.valid_sources:
        source = retrieval.valid_sources[0]
        return DraftResponse(
            answer=source["answer"],
            citations=[source["source_id"]],
            confidence=0.95,
            recommended_action="auto_reply",
            generation_mode="track2_trends",
        )
    if ctx.intent in {"film_trends", "film_feedback_stats"} and retrieval.retrieval_mode == "unsupported_trend_filter":
        return DraftResponse(
            answer="Bạn muốn xem phim được khen nhiều nhất hay được nhắc đến nhiều nhất? "
                   "Mình có thể lọc theo Facebook, YouTube hoặc TikTok và các mốc hôm nay, hôm qua, tuần này hoặc tháng này.",
            citations=[],
            confidence=0.70,
            recommended_action="clarify",
            generation_mode="clarify_trend_filter",
        )
    if ctx.intent in {"film_trends", "film_feedback_stats", "ranking_views", "ranking_ratings"} and not ctx.needs_clarification:
        missing = {
            "film_trends": "Chưa có đủ bình luận Track 2 để xếp hạng phim trong phạm vi bạn hỏi.",
            "film_feedback_stats": "Hiện mình chưa truy xuất được thống kê bình luận của phim này.",
            "ranking_views": "Hiện mình chưa có thống kê lượt xem phim. Bạn có thể hỏi phim nào được nhắc đến nhiều nhất.",
            "ranking_ratings": "Hiện mình chưa có bảng xếp hạng theo sao, điểm hoặc lượt thích. Bạn có thể hỏi phim nào được khen nhiều nhất.",
        }
        return DraftResponse(
            answer=missing[ctx.intent],
            citations=[],
            confidence=0.25,
            recommended_action="handoff",
            generation_mode="abstain_out_of_scope",
            escalation_reason="no_valid_source",
        )

    # 4c. General Complaint -> HUMAN_REVIEW / ESCALATE (AUTO002)
    if ctx.intent == "complaint":
        return DraftResponse(
            answer=(
                "LumaPlay rất xin lỗi vì trải nghiệm chưa trọn vẹn của bạn. "
                "Phản ánh của bạn đã được chuyển tới nhân viên CSKH kiểm tra và phản hồi trực tiếp cho bạn."
            ),
            citations=[],
            confidence=0.35,
            recommended_action="handoff",
            generation_mode="policy_complaint_handoff",
            escalation_reason="complaint_human_review",
        )

    # 4d. Subtitle / Season 2 / Content Request not in KB -> abstain cleanly instead of guessing schedules or legal KB
    if ctx.intent == "content_request":
        return DraftResponse(
            answer=(
                "Hiện LumaPlay chưa có thông tin chính thức trong kho tri thức về việc bổ sung phụ đề, "
                "phần tiếp theo hoặc nội dung bạn đề xuất. Mình xin phép ghi nhận góp ý và chuyển nhân viên hỗ trợ kiểm tra thêm cho bạn."
            ),
            citations=[],
            confidence=0.35,
            recommended_action="handoff",
            generation_mode="abstain_content_request",
            escalation_reason="no_valid_source",
        )

    # 5. Missing/ambiguous entity reference -> CLARIFY (POL010)
    if ctx.needs_clarification:
        if ctx.ambiguity_reason == "ambiguous_film_for_episode" and ctx.candidate_films:
            film_names = ", ".join(f"'{f['title']}'" for f in ctx.candidate_films[:3])
            msg = _clip_reply(
                f"Hiện có nhiều phim có Tập {ctx.episode_number} ({film_names}). "
                "Bạn đang hỏi lịch chiếu của phim nào ạ?"
            )
        elif ctx.ambiguity_reason == "missing_episode_reference":
            msg = "Bạn vui lòng cho LumaPlay biết rõ tên phim và số tập muốn tra lịch chiếu nhé."
        elif ctx.ambiguity_reason == "missing_referent":
            msg = "Bạn đang hỏi tiếp về nội dung nào ạ? Bạn nhắc lại giúp mình để LumaPlay kiểm tra đúng thông tin nhé."
        elif ctx.intent == "film_feedback_stats":
            msg = "Bạn muốn xem đánh giá của phim nào? Cho mình tên phim hoặc mã phim nhé."
        else:
            msg = "Bạn vui lòng cho LumaPlay biết tên phim hoặc số tập cụ thể để mình kiểm tra giúp bạn nhé."
        return DraftResponse(
            answer=msg,
            citations=[],
            confidence=0.35,
            recommended_action="clarify",
            generation_mode="clarify_rule",
        )

    # 5b. Positive viewer feedback & off-topic notice -> grounded polite reply (or abstain if KB0001 invalid)
    if ctx.intent in {"feedback_positive", "feedback_review", "off_topic", "spoiler", "film_runtime"} or _is_episode_count_query(ctx):
        if retrieval.valid_sources:
            used_sources = _select_used_sources(ctx, retrieval.valid_sources)
            return DraftResponse(
                answer=_render_deterministic_answer(ctx, used_sources, kb),
                citations=[s["source_id"] for s in used_sources],
                confidence=0.95,
                recommended_action="auto_reply",
                generation_mode="deterministic_grounded",
            )
        if ctx.intent == "off_topic":
            return DraftResponse(
                answer=(
                    "Nội dung này không liên quan đến phim hoặc dịch vụ xem phim của LumaPlay nên mình chưa thể hỗ trợ thông tin ngoài phạm vi này. "
                    "Nếu bạn cần hỏi về phim, lịch chiếu hoặc gói cước LumaPlay, hãy nhắn cho mình nhé!"
                ),
                citations=[],
                confidence=0.35,
                recommended_action="handoff",
                generation_mode="abstain_off_topic",
                escalation_reason="off_topic",
            )

    # 6. No valid source at query time -> Anti-hallucination abstention (POL002 / POL012 / AUTO005)
    if not retrieval.valid_sources:
        has_expired = any(e.reason == "EXPIRED" for e in retrieval.excluded_sources)
        has_future = any(e.reason == "FUTURE_LEAK" for e in retrieval.excluded_sources)
        if has_expired and not has_future:
            msg = (
                "Thông tin bạn hỏi hiện đã hết hiệu lực hoặc tạm hoãn và LumaPlay chưa có nguồn cập nhật mới. "
                "Mình xin phép chuyển nhân viên hỗ trợ kiểm tra cho bạn."
            )
        elif has_future:
            msg = (
                "Tại thời điểm bạn hỏi, LumaPlay chưa có thông tin công bố chính thức cho nội dung này. "
                "Mình xin phép chuyển nhân viên hỗ trợ phản hồi thêm cho bạn nhé."
            )
        elif ctx.intent == "schedule" and ctx.film_title:
            msg = (
                f"Hiện phim {ctx.film_title} chưa có lịch phát sóng chính thức tại thời điểm này. "
                "Mình xin phép chuyển yêu cầu sang nhân viên hỗ trợ kiểm tra thêm cho bạn."
            )
        else:
            msg = (
                "LumaPlay chưa tìm thấy nguồn thông tin chính thức còn hiệu lực để trả lời câu hỏi này. "
                "Mình xin phép chuyển yêu cầu sang nhân viên hỗ trợ kiểm tra cho bạn."
            )
        return DraftResponse(
            answer=msg,
            citations=[],
            confidence=0.25,
            recommended_action="handoff",
            generation_mode="abstain_no_valid_source",
            escalation_reason="no_valid_source",
        )

    # 7. Valid evidence available -> select minimal used sources and generate grounded answer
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
                conf = float(llm_out.get("confidence", 0.92))
            except (TypeError, ValueError):
                conf = 0.92
            conf = max(0.0, min(1.0, conf))
            active_provider = getattr(llm_client, "last_provider", None) or llm_client.provider
            return DraftResponse(
                answer=llm_out["answer"].strip(),
                citations=citations,
                confidence=conf,
                recommended_action=action,
                generation_mode=f"llm:{active_provider}",
                escalation_reason="llm_handoff" if action == "handoff" else None,
            )

    answer = _render_deterministic_answer(ctx, used_sources, kb)
    confidence = 0.95 if not ctx.used_history else 0.91
    return DraftResponse(
        answer=answer,
        citations=valid_ids,
        confidence=confidence,
        recommended_action="auto_reply",
        generation_mode="deterministic_grounded",
    )
