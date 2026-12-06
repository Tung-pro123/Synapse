"""LumaPlay Track 2 Time-Aware & Context-Aware Grounded AI Response Engine."""

from __future__ import annotations

import threading
from typing import Any

from .embeddings import OllamaEmbeddingClient
from .pipeline import LumaResponseEngine

_ENGINE_LOCK = threading.Lock()
_DEFAULT_ENGINE: LumaResponseEngine | None = None


def get_default_engine() -> LumaResponseEngine:
    """Return process-wide singleton LumaResponseEngine instance."""
    global _DEFAULT_ENGINE
    with _ENGINE_LOCK:
        if _DEFAULT_ENGINE is None:
            _DEFAULT_ENGINE = LumaResponseEngine()
        return _DEFAULT_ENGINE


def respond(message: dict[str, Any]) -> dict[str, Any]:
    """Synapse streaming handler entrypoint (`--handler services.ai_engine:respond`)."""
    return get_default_engine().process_envelope(message)


__all__ = ["LumaResponseEngine", "OllamaEmbeddingClient", "get_default_engine", "respond"]
