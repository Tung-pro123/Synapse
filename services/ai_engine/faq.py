"""Offline FAQ handler. Set SYNAPSE_FAQ_FILE to a UTF-8 JSONL, JSON or CSV file."""

import math
import os
import re
import unicodedata
from collections import Counter
from functools import lru_cache

from services.streaming.data_io import read_rows


def tokens(text):
    return re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold())


class FAQ:
    def __init__(self, rows):
        if not rows:
            raise ValueError("Empty FAQ")
        self.entries = []
        self.exact = {}
        self.document_frequency = Counter()
        ids = set()
        for row in rows:
            for field in ("id", "question", "answer"):
                if not isinstance(row.get(field), str) or not row[field].strip():
                    raise ValueError(f"Expected a non-empty FAQ {field}")
            terms = tokens(row["question"])
            key = tuple(terms)
            if not terms or key in self.exact or row["id"] in ids:
                raise ValueError("Empty question or duplicate FAQ question/ID")
            ids.add(row["id"])
            counts = Counter(terms)
            self.entries.append((row, counts, len(terms)))
            self.exact[key] = row
            self.document_frequency.update(counts.keys())
        self.average_length = sum(length for _, _, length in self.entries) / len(rows)

    def search(self, text, limit=3):
        query = set(tokens(text))
        hits = []
        for row, counts, length in self.entries:
            score = 0.0
            for term in sorted(query.intersection(counts)):
                df = self.document_frequency[term]
                weight = math.log1p((len(self.entries) - df + 0.5) / (df + 0.5))
                tf = counts[term]
                score += weight * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / self.average_length))
            if score:
                hits.append((score, row))
        hits.sort(key=lambda hit: (-hit[0], hit[1]["id"]))
        return [row for _, row in hits[:limit]]


@lru_cache(maxsize=1)
def load_faq(path):
    return FAQ(read_rows(path))


def respond(message):
    faq = load_faq(os.environ["SYNAPSE_FAQ_FILE"])
    text = message["text"]
    exact = faq.exact.get(tuple(tokens(text)))
    if exact:
        return {"action": "reply", "reply_text": exact["answer"], "rag_sources": [exact["id"]]}
    candidates = faq.search(text)
    return {"action": "escalate", "candidate_sources": [row["id"] for row in candidates]}
