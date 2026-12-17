"""Deterministic audit sampling and optional irony routing."""
import hashlib
import json
import math


def sampled(source, comment_id, revision, *, rate=0.0, seed=42):
    if not 0 <= rate <= 1:
        raise ValueError("Audit rate must be between zero and one")
    key = json.dumps([seed, source, comment_id, revision], separators=(",", ":")).encode()
    return int.from_bytes(hashlib.sha256(key).digest(), "big") < rate * (1 << 256)


def irony_requires_review(probability, threshold):
    return (threshold is not None and probability is not None and math.isfinite(probability)
            and 0 <= probability <= 1 and 0 <= threshold <= 1 and probability >= threshold)
