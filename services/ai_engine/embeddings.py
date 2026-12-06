"""Lightweight pure-Python Ollama Embedding client with disk cache and domain synonym expansion (M1 Hybrid Search)."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from .text_utils import strip_accents

DEFAULT_EMBED_MODEL = os.getenv("SYNAPSE_EMBED_MODEL", "nomic-embed-text:latest")
DEFAULT_OLLAMA_BASE = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
DEFAULT_CACHE_PATH = Path(__file__).resolve().parents[2] / "tmp" / "kb_embeddings_cache.json"

# Lightweight LumaPlay domain synonym expansions for Vietnamese paraphrase recall
_SYNONYM_EXPANSIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("len may bay", "mat mang", "khong mang", "khong co mang", "khong wifi", "khong co wifi", "khong ket noi mang", "xem khong can mang"),
        "tải ngoại tuyến offline gói PLUS",
    ),
    (
        ("goi cao nhat", "goi dat nhat", "goi mac nhat", "goi tot nhat", "goi xin nhat"),
        "gói PREMIUM 4K 4 thiết bị đồng thời",
    ),
    (
        ("may man hinh", "bao nhieu man hinh", "xem chung", "cung luc", "may nguoi xem"),
        "thiết bị đồng thời",
    ),
    (
        ("goi re nhat", "khong mat phi", "mien phi"),
        "gói FREE 0đ",
    ),
    (
        ("ke ve", "noi ve", "cot truyen", "noi dung sao", "tom tat", "tac pham"),
        "nội dung tóm tắt phim thể loại",
    ),
    (
        ("moi nhat", "gan nhat", "vua ra", "moi ra", "toi tap may", "den tap may"),
        "tập mới nhất lịch phát sóng phát hành",
    ),
    (
        ("kenh nao", "nen tang nao", "xem o dau", "phat o dau", "chieu o dau", "kenh chieu"),
        "kênh phát sóng official_app LumaPlay",
    ),
    (
        ("mo duoc", "xem duoc", "goi nao", "can goi", "goi thap nhat", "goi toi thieu"),
        "gói tối thiểu quyền xem",
    ),
)


def expand_retrieval_query(query: str) -> str:
    """Append concise LumaPlay domain terms for common Vietnamese paraphrases without altering explicit terms."""
    cleaned = str(query or "").strip()
    if not cleaned:
        return ""
    ascii_q = strip_accents(cleaned)
    extras: list[str] = []
    for triggers, expansion in _SYNONYM_EXPANSIONS:
        if any(trig in ascii_q for trig in triggers):
            extras.append(expansion)
    if not extras:
        return cleaned
    return f"{cleaned} ({' ; '.join(extras)})"


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        return vec
    return [v / norm for v in vec]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(a * a for a in vec_a))
    nb = math.sqrt(sum(b * b for b in vec_b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (na * nb)


class OllamaEmbeddingClient:
    """Pure-Python Ollama embedding client (/api/embed with /api/embeddings fallback) and JSON disk cache."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        cache_path: Path | str | None = DEFAULT_CACHE_PATH,
        enabled: bool = True,
        timeout: float = 15.0,
        failure_cooldown_s: float = 30.0,
    ) -> None:
        raw_base = (base_url or DEFAULT_OLLAMA_BASE).strip().rstrip("/")
        if raw_base.endswith("/v1"):
            raw_base = raw_base[:-3].rstrip("/")
        self.base_url = raw_base
        self.model = (model or DEFAULT_EMBED_MODEL).strip()
        self.cache_path = Path(cache_path) if cache_path is not None else None
        env_flag = os.getenv("SYNAPSE_EMBED_ENABLED", "1").strip().lower()
        self._enabled = bool(enabled) and env_flag not in {"0", "false", "off", "no"}
        self.timeout = float(timeout)
        self.failure_cooldown_s = float(failure_cooldown_s)
        self._cooldown_until = 0.0
        self._lock = threading.RLock()
        self._cache: dict[str, list[float]] = {}
        self._cache_loaded = False

    @property
    def is_enabled(self) -> bool:
        if not self._enabled:
            return False
        return time.monotonic() >= self._cooldown_until

    def _cache_key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model}::{text}".encode("utf-8")).hexdigest()

    def _format_text(self, text: str, kind: str) -> str:
        if "nomic-embed" in self.model.lower():
            prefix = "search_query: " if kind == "query" else "search_document: "
            if not text.startswith(prefix):
                return f"{prefix}{text}"
        return text

    def _load_cache_locked(self) -> None:
        if self._cache_loaded:
            return
        self._cache_loaded = True
        if self.cache_path is None or not self.cache_path.is_file():
            return
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("model") == self.model and isinstance(data.get("vectors"), dict):
                self._cache = {
                    str(k): [float(x) for x in v]
                    for k, v in data["vectors"].items()
                    if isinstance(v, list) and v
                }
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            self._cache = {}

    def _save_cache_locked(self) -> None:
        if self.cache_path is None:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.cache_path.with_suffix(".tmp")
            payload = {
                "model": self.model,
                "count": len(self._cache),
                "vectors": self._cache,
            }
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, self.cache_path)
        except OSError:
            pass

    def _call_ollama_embed(self, texts: list[str]) -> list[list[float]] | None:
        """Call Ollama /api/embed (batch), falling back to /api/embeddings if 404."""
        if not texts:
            return []
        url = f"{self.base_url}/api/embed"
        req = urllib.request.Request(
            url,
            data=json.dumps({"model": self.model, "input": texts}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            embs = data.get("embeddings")
            if isinstance(embs, list) and len(embs) == len(texts):
                return [_l2_normalize([float(x) for x in vec]) for vec in embs]
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                self._cooldown_until = time.monotonic() + self.failure_cooldown_s
                return None
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
            self._cooldown_until = time.monotonic() + self.failure_cooldown_s
            return None

        # Legacy Ollama fallback: /api/embeddings (single prompt per call)
        legacy_vectors: list[list[float]] = []
        legacy_url = f"{self.base_url}/api/embeddings"
        for text in texts:
            lreq = urllib.request.Request(
                legacy_url,
                data=json.dumps({"model": self.model, "prompt": text}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(lreq, timeout=self.timeout) as resp:
                    ldata = json.loads(resp.read().decode("utf-8"))
                vec = ldata.get("embedding")
                if not isinstance(vec, list) or not vec:
                    self._cooldown_until = time.monotonic() + self.failure_cooldown_s
                    return None
                legacy_vectors.append(_l2_normalize([float(x) for x in vec]))
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
                self._cooldown_until = time.monotonic() + self.failure_cooldown_s
                return None
        return legacy_vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        """Return normalized embeddings for KB documents using persistent hash cache."""
        if not self.is_enabled or not texts:
            return None
        formatted = [self._format_text(t, kind="document") for t in texts]
        keys = [self._cache_key(t) for t in formatted]

        with self._lock:
            self._load_cache_locked()
            missing_indices: list[int] = []
            missing_texts: list[str] = []
            for idx, (k, txt) in enumerate(zip(keys, formatted)):
                if k not in self._cache:
                    missing_indices.append(idx)
                    missing_texts.append(txt)

        if missing_texts:
            fetched = self._call_ollama_embed(missing_texts)
            if fetched is None or len(fetched) != len(missing_texts):
                return None
            with self._lock:
                for idx, vec in zip(missing_indices, fetched):
                    self._cache[keys[idx]] = vec
                self._save_cache_locked()

        with self._lock:
            return [self._cache[k] for k in keys]

    def embed_query(self, query: str) -> list[float] | None:
        """Return normalized embedding for a single user query."""
        if not self.is_enabled or not str(query or "").strip():
            return None
        formatted = self._format_text(str(query).strip(), kind="query")
        fetched = self._call_ollama_embed([formatted])
        if not fetched or len(fetched) != 1:
            return None
        return fetched[0]
