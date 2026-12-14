"""Decide whether a public film comment needs a response."""

from typing import Any, Literal

from .context import _detect_intent


def community_response_route(
    text: str,
    analysis: dict[str, Any],
    *,
    is_spoiler: bool = False,
    moderation_status: str = "visible",
) -> Literal["skip", "handoff", "lookup", "review"]:
    if is_spoiler or moderation_status != "visible":
        return "skip"
    safety_intent = _detect_intent(text, has_film=True, has_episode=False)
    if safety_intent in {"spam", "spoiler"}:
        return "skip"
    if safety_intent in {"security", "refund_complaint", "legal"}:
        return "handoff"
    if analysis.get("status") != "labeled":
        return "review"
    if {"question", "schedule_question"}.intersection(analysis.get("intents", ())):
        return "lookup"
    return "skip"
