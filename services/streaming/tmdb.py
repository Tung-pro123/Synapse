"""Fetch a snapshot of movie reviews through TMDB's read API."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .classification import classify_review_with_absa


def movie_reviews(movie_id, language, max_pages, token):
    if not token:
        raise ValueError("Set TMDB_READ_ACCESS_TOKEN in .env")
    messages = {}
    for page in range(1, max_pages + 1):
        query = urlencode({"language": language, "page": page})
        request = Request(
            f"https://api.themoviedb.org/3/movie/{movie_id}/reviews?{query}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with urlopen(request, timeout=20) as response:
            data = json.load(response)
        for review in data["results"]:
            text = review["content"]
            if not text or not text.strip():
                continue
            key = f"tmdb:review:{review['id']}"
            messages[key] = {
                "message_id": key,
                "conversation_id": key,
                "channel": "tmdb",
                "text": text,
                "timestamp": review["created_at"],
                "metadata": {
                    "film_id": f"tmdb:movie:{movie_id}",
                    "source_url": review.get("url"),
                    "updated_at": review.get("updated_at") or review["created_at"],
                    "language": language,
                    "classification": classify_review_with_absa(text, language=language),
                },
            }
        if page >= data["total_pages"]:
            break
    return list(messages.values())
