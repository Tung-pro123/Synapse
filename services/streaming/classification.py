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
