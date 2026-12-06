"""M4 Verification Layer: citation validity, time bounds, facts, length, privacy, and confidence checks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .context import ResolvedContext
from .generator import DraftResponse, MAX_PUBLIC_REPLY_CHARS
from .kb import KnowledgeBase
from .retriever import RetrievalResult
from .text_utils import format_vn_datetime, strip_accents
from .trends import DASHBOARD_SOURCE_TABLE, SOURCE_TABLE

TIME_FACT_RE = re.compile(r"\b(\d{1,2}:\d{2})\b")
PRICE_FACT_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)*)\s*(?:đ|d|vnd|vnđ|dong|k|nghin|ngan|trieu)\b",
    re.IGNORECASE,
)
NUMBER_TOKEN_RE = re.compile(r"(?<!\d)\d+(?:[.,]\d+)*(?!\d)")
PERCENT_FACT_RE = re.compile(r"\b(\d+\s*%)\b")
DURATION_FACT_RE = re.compile(r"\b(\d+)\s*phut\b")
PII_REQUEST_RE = re.compile(
    r"(?:vui long|hay|xin|gui|cung cap|nhap|cho)\s+(?:lai\s+)?(?:ma\s+)?(?:otp|mat khau|password|so the|cvv|pin)\b",
    re.IGNORECASE,
)
PII_NEGATION_RE = re.compile(r"(?:khong|dung|tranh)\s+(?:bao gio\s+)?(?:gui|chia se|cung cap|nhap)", re.IGNORECASE)


@dataclass
class VerificationReport:
    """Detailed M4 audit checks attached to every engine output."""

    passed: bool
    checks: dict[str, bool]
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": dict(self.checks),
            "issues": list(self.issues),
        }


@dataclass
class VerifiedResponse:
    """Final verified M4 response."""

    answer: str
    citations: list[str]
    confidence: float
    recommended_action: str
    verification: VerificationReport
    escalation_reason: str | None = None


def _source_evidence_corpus(source: dict[str, Any]) -> str:
    parts = [
        str(source.get("title") or ""),
        str(source.get("content") or ""),
        str(source.get("question") or ""),
        str(source.get("answer") or ""),
        str(source.get("note") or ""),
        str(source.get("channel") or ""),
        str(source.get("rule") or ""),
    ]
    if source.get("air_time"):
        parts.append(format_vn_datetime(source["air_time"]))
        parts.append(str(source["air_time"]))
    if source.get("release_at"):
        parts.append(format_vn_datetime(source["release_at"]))
        parts.append(str(source["release_at"]))
    if source.get("episode_number") is not None:
        parts.append(f"tập {source['episode_number']}")
    return strip_accents(" ".join(parts))


def _normalize_digits(raw: str) -> str:
    return re.sub(r"[^\d]", "", raw)


def verify_response(
    draft: DraftResponse,
    ctx: ResolvedContext,
    retrieval: RetrievalResult,
    kb: KnowledgeBase,
) -> VerifiedResponse:
    """Verify citations, temporal bounds, factual numbers, length, privacy, and confidence (M4)."""
    issues: list[str] = []
    valid_by_id = {s["source_id"]: s for s in retrieval.valid_sources}

    citations_exist = True
    citations_valid_at_time = True
    for cid in draft.citations:
        dynamic_trend = valid_by_id.get(cid, {}).get("source_table") in {SOURCE_TABLE, DASHBOARD_SOURCE_TABLE}
        if not dynamic_trend and kb.get_record(cid) is None:
            citations_exist = False
            citations_valid_at_time = False
            issues.append(f"Mã nguồn '{cid}' không tồn tại trong kho tri thức.")
        elif cid not in valid_by_id:
            citations_valid_at_time = False
            issues.append(f"Mã nguồn '{cid}' không hợp lệ hoặc đã hết hiệu lực tại thời điểm hỏi.")

    answer_text = (draft.answer or "").strip()
    is_ignore = draft.recommended_action == "ignore"
    policy_compliant = True if is_ignore else bool(answer_text)
    if draft.recommended_action == "auto_reply" and not draft.citations:
        policy_compliant = False
        issues.append("auto_reply bắt buộc phải có ít nhất 1 mã nguồn hợp lệ.")

    length_compliant = len(answer_text) <= MAX_PUBLIC_REPLY_CHARS
    if not length_compliant:
        issues.append(f"Câu trả lời vượt giới hạn {MAX_PUBLIC_REPLY_CHARS} ký tự theo POL007 ({len(answer_text)} ký tự).")

    answer_ascii = strip_accents(answer_text)
    no_pii_request = not (PII_REQUEST_RE.search(answer_ascii) and not PII_NEGATION_RE.search(answer_ascii))
    if not no_pii_request:
        issues.append("Vi phạm POL003: Không được yêu cầu OTP/mật khẩu/số thẻ trong bình luận công khai.")

    confidence_threshold = True
    if draft.recommended_action == "auto_reply" and float(draft.confidence) < 0.90:
        confidence_threshold = False
        issues.append(f"Độ tin cậy {draft.confidence:.2f} < 0.90 theo AUTO001/AUTO005.")

    facts_consistent = True
    if draft.recommended_action == "auto_reply" and draft.citations and citations_valid_at_time:
        for cid in draft.citations:
            source = valid_by_id[cid]
            if source.get("source_table") in {SOURCE_TABLE, DASHBOARD_SOURCE_TABLE} and answer_text != source["answer"]:
                facts_consistent = False
                issues.append("Câu trả lời không khớp với thống kê Track 2.")
        cited_corpus = " ".join(_source_evidence_corpus(valid_by_id[cid]) for cid in draft.citations)
        cited_number_tokens = {_normalize_digits(tok) for tok in NUMBER_TOKEN_RE.findall(cited_corpus)}

        for tm in TIME_FACT_RE.findall(answer_ascii):
            if tm not in cited_corpus:
                facts_consistent = False
                issues.append(f"Mốc giờ '{tm}' trong câu trả lời không khớp với nguồn trích dẫn.")

        for price_num in PRICE_FACT_RE.findall(answer_ascii):
            digits = _normalize_digits(price_num)
            if digits and digits not in cited_number_tokens:
                facts_consistent = False
                issues.append(f"Giá tiền '{price_num}' trong câu trả lời không có trong nguồn trích dẫn.")

        for pct in PERCENT_FACT_RE.findall(answer_ascii):
            pct_clean = pct.replace(" ", "")
            if pct_clean not in cited_corpus.replace(" ", ""):
                facts_consistent = False
                issues.append(f"Tỷ lệ '{pct}' trong câu trả lời không có trong nguồn trích dẫn.")
        source_durations = set(DURATION_FACT_RE.findall(strip_accents(cited_corpus)))
        for minutes in DURATION_FACT_RE.findall(answer_ascii):
            if minutes not in source_durations:
                facts_consistent = False
                issues.append(f"Thời lượng '{minutes} phút' không có trong nguồn trích dẫn.")

    checks = {
        "citations_exist": citations_exist,
        "citations_valid_at_time": citations_valid_at_time,
        "facts_consistent": facts_consistent,
        "policy_compliant": policy_compliant,
        "length_compliant": length_compliant,
        "no_pii_request": no_pii_request,
        "confidence_threshold": confidence_threshold,
    }
    passed = all(checks.values())

    if passed:
        return VerifiedResponse(
            answer=answer_text,
            citations=list(dict.fromkeys(draft.citations)),
            confidence=round(float(draft.confidence), 3),
            recommended_action=draft.recommended_action,
            verification=VerificationReport(passed=True, checks=checks, issues=[]),
            escalation_reason=draft.escalation_reason if draft.recommended_action == "handoff" else None,
        )

    safe_answer = (
        "LumaPlay chưa thể xác minh đầy đủ căn cứ hợp lệ cho câu trả lời tại thời điểm này. "
        "Mình xin phép chuyển yêu cầu sang nhân viên hỗ trợ để kiểm tra chính xác cho bạn."
    )
    fallback_reason = "low_confidence" if (not confidence_threshold and len(issues) == 1) else "verification_failed"
    return VerifiedResponse(
        answer=safe_answer,
        citations=[],
        confidence=round(min(float(draft.confidence), 0.25), 3),
        recommended_action="handoff",
        verification=VerificationReport(passed=False, checks=checks, issues=issues),
        escalation_reason=fallback_reason,
    )
