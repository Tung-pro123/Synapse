"""Conservative bilingual baseline for film-review ingestion."""

import re

from services.ai_engine.feedback import film_review_sentiment
from services.ai_engine.text_utils import strip_accents


def classify_review(text):
    intents = set()
    opinions = set()
    for clause in re.split(r"[,;.!?\n]+|\b(?:but|nhưng)\b", text, flags=re.I):
        phrase = strip_accents(clause).strip()
        if not phrase:
            continue
        if re.search(r"^(?:is|are|does|do|when|where|why|how|what|will|can)\b|"
                     r"\b(?:khi nao|bao gio|may tap|co .+ (?:khong|ko|chua)|ten gi)\b", phrase):
            intents.add("question")
            continue
        sentiment = film_review_sentiment(clause, has_film=True)
        if not sentiment:
            if re.search(r"\b(?:not (?:very )?(?:good|great|worth watching)|bad movie|terrible|boring|hated it)\b", phrase):
                sentiment = "negative"
            elif re.search(r"\b(?:great film|great movie|excellent|loved it|masterpiece|worth watching)\b", phrase):
                sentiment = "positive"
        if sentiment:
            opinions.add(sentiment)
            intents.add("film_feedback")
    if "?" in text:
        intents.add("question")
    sentiment = "mixed" if len(opinions) > 1 else next(iter(opinions), "unknown")
    return {"intents": sorted(intents) or ["other"], "sentiment": sentiment, "classifier": "review_rules_v1"}


_VI_DIACRITICS_RE = re.compile(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", re.IGNORECASE)
_VI_COMMON_RE = re.compile(r"\b(?:phim|tap|khong|qua|rat|hay|nhac|dien|xem|app|loi|dep)\b", re.IGNORECASE)


def _looks_vietnamese(text: str, hint_language: str = "auto") -> bool:
    lang = str(hint_language or "auto").strip().lower()
    if lang.startswith("vi"):
        return True
    if _VI_DIACRITICS_RE.search(text):
        return True
    if lang in ("", "auto") and len(_VI_COMMON_RE.findall(text.casefold())) >= 2:
        return True
    return False


def classify_review_with_absa(
    text: str,
    *,
    language: str = "auto",
    parent_text: str = "",
    allow_llm: bool = False,
) -> dict:
    """Classify a review with ABSA v2 for Vietnamese while retaining baseline rule metrics."""
    baseline = classify_review(text)
    if not _looks_vietnamese(text, language):
        return {
            **baseline,
            "language_scope": "non_vi",
            "classifier": baseline["classifier"],
            "rule_baseline": baseline,
            "absa": None,
        }

    from .sentiment_runtime import analyze_comment_absa

    absa = analyze_comment_absa(text, parent_text=parent_text, source="tmdb", allow_llm=allow_llm)
    compat = absa.get("compat_sentiment") or baseline["sentiment"]
    if absa.get("status") == "uncertain":
        compat = "unknown"
    return {
        "intents": absa["intents"] or baseline["intents"],
        "sentiment": compat,
        "classifier": absa["model_version"],
        "language_scope": "vi",
        "rule_baseline": baseline,
        "absa": {
            "schema_version": absa["schema_version"],
            "status": absa["status"],
            "routing": absa["routing"],
            "intents": absa["intents"],
            "opinions": absa["opinions"],
            "has_film_praise": absa["has_film_praise"],
            "has_overall_praise": absa["has_overall_praise"],
            "has_playback_issue": absa["has_playback_issue"],
            "confidence": absa["confidence"],
        },
    }
