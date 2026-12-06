"""M4 Verification Layer: independent checks for citation validity, time bounds, and fact consistency."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .context import ResolvedContext
from .generator import DraftResponse
from .kb import KnowledgeBase
from .retriever import RetrievalResult
from .text_utils import format_vn_datetime, strip_accents

TIME_FACT_RE = re.compile(r"\b(\d{1,2}:\d{2})\b")
PRICE_FACT_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)*)\s*(?:đ|d|vnd|vnđ|dong|k|nghin|ngan|trieu)\b",
    re.IGNORECASE,
)
NUMBER_TOKEN_RE = re.compile(r"(?<!\d)\d+(?:[.,]\d+)*(?!\d)")
PERCENT_FACT_RE = re.compile(r"\b(\d+\s*%)\b")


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
    """Verify citations exist, are temporally valid, and match factual numbers/times (M4)."""
    issues: list[str] = []
    valid_by_id = {s["source_id"]: s for s in retrieval.valid_sources}

    citations_exist = True
    citations_valid_at_time = True
    for cid in draft.citations:
        if kb.get_record(cid) is None:
            citations_exist = False
            citations_valid_at_time = False
            issues.append(f"Mã nguồn '{cid}' không tồn tại trong kho tri thức.")
        elif cid not in valid_by_id:
            citations_valid_at_time = False
            issues.append(f"Mã nguồn '{cid}' không hợp lệ hoặc đã hết hiệu lực tại thời điểm hỏi.")

    policy_compliant = bool(draft.answer and draft.answer.strip())
    if draft.recommended_action == "auto_reply" and not draft.citations:
        policy_compliant = False
        issues.append("auto_reply bắt buộc phải có ít nhất 1 mã nguồn hợp lệ.")

    facts_consistent = True
    if draft.recommended_action == "auto_reply" and draft.citations and citations_valid_at_time:
        cited_corpus = " ".join(_source_evidence_corpus(valid_by_id[cid]) for cid in draft.citations)
        cited_number_tokens = {_normalize_digits(tok) for tok in NUMBER_TOKEN_RE.findall(cited_corpus)}
        answer_ascii = strip_accents(draft.answer)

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

    checks = {
        "citations_exist": citations_exist,
        "citations_valid_at_time": citations_valid_at_time,
        "facts_consistent": facts_consistent,
        "policy_compliant": policy_compliant,
    }
    passed = all(checks.values())

    if passed:
        return VerifiedResponse(
            answer=draft.answer.strip(),
            citations=list(dict.fromkeys(draft.citations)),
            confidence=round(float(draft.confidence), 3),
            recommended_action=draft.recommended_action,
            verification=VerificationReport(passed=True, checks=checks, issues=[]),
        )

    safe_answer = (
        "LumaPlay chưa thể xác minh đầy đủ căn cứ hợp lệ cho câu trả lời tại thời điểm này. "
        "Mình xin phép chuyển yêu cầu sang nhân viên hỗ trợ để kiểm tra chính xác cho bạn."
    )
    return VerifiedResponse(
        answer=safe_answer,
        citations=[],
        confidence=round(min(float(draft.confidence), 0.25), 3),
        recommended_action="handoff",
        verification=VerificationReport(passed=False, checks=checks, issues=issues),
    )
