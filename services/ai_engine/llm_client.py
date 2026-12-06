"""Lightweight LLM client with API-key pool rotation and zero-dependency HTTP transport."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any


class RotatingLLMClient:
    """Calls Gemini, OpenAI-compatible, or Local Ollama endpoints with automatic key rotation."""

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        api_keys: list[str] | None = None,
        base_url: str | None = None,
        dashboard_db: Path | str | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.provider = (provider or os.getenv("LLM_PROVIDER") or "auto").strip().lower()
        self.model = model or os.getenv("LLM_MODEL") or ""
        self.base_url = (base_url or os.getenv("LLM_BASE_URL") or "").rstrip("/")
        self.api_keys = list(api_keys) if api_keys is not None else self._discover_keys(dashboard_db)
        self._key_index = 0

        if self.provider == "auto":
            if self.api_keys and self.api_keys[0].startswith("AIza"):
                self.provider = "gemini"
            elif self.api_keys:
                self.provider = "openai"
            else:
                self.provider = "none"

        if not self.model:
            if self.provider == "gemini":
                self.model = "gemini-2.5-flash"
            elif self.provider == "local":
                self.model = "llama3.1"
            else:
                self.model = "gpt-4o-mini"

    def _discover_keys(self, dashboard_db: Path | str | None) -> list[str]:
        keys: list[str] = []
        for env_name in ("LLM_API_KEYS", "GEMINI_API_KEYS", "LLM_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
            raw = os.getenv(env_name, "").strip()
            if not raw or raw == "your_api_key_here":
                continue
            for item in raw.split(","):
                cleaned = item.strip()
                if cleaned and cleaned not in keys:
                    keys.append(cleaned)

        db_candidate = Path(dashboard_db) if dashboard_db else (
            Path(os.environ["SYNAPSE_DASHBOARD_DB"]) if os.environ.get("SYNAPSE_DASHBOARD_DB") else None
        )
        if not keys and db_candidate and db_candidate.is_file():
            try:
                with closing(sqlite3.connect(db_candidate, timeout=2)) as db:
                    row = db.execute(
                        "SELECT provider, model_name, api_keys_json, active_key_index, local_endpoint "
                        "FROM ai_configs ORDER BY updated_at DESC LIMIT 1"
                    ).fetchone()
                if row:
                    db_provider, db_model, keys_json, active_idx, local_ep = row
                    parsed = json.loads(keys_json or "[]")
                    if isinstance(parsed, list) and parsed:
                        keys = [str(k).strip() for k in parsed if str(k).strip()]
                        if self.provider == "auto" and db_provider:
                            self.provider = str(db_provider).lower()
                        if not self.model and db_model:
                            self.model = str(db_model)
                        if not self.base_url and local_ep:
                            self.base_url = str(local_ep).rstrip("/")
                        if keys and isinstance(active_idx, int):
                            self._key_index = active_idx % len(keys)
            except (sqlite3.Error, ValueError):
                pass
        return keys

    @property
    def is_enabled(self) -> bool:
        if self.provider == "none":
            return False
        if self.provider == "local":
            return bool(self.base_url)
        return bool(self.api_keys)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.is_enabled,
                "provider": self.provider,
                "model": self.model,
                "key_count": len(self.api_keys),
                "active_key_index": self._key_index if self.api_keys else 0,
            }

    def _current_key(self) -> str | None:
        with self._lock:
            if not self.api_keys:
                return None
            return self.api_keys[self._key_index % len(self.api_keys)]

    def _rotate_key(self) -> None:
        with self._lock:
            if len(self.api_keys) > 1:
                self._key_index = (self._key_index + 1) % len(self.api_keys)

    def generate_json(self, system_prompt: str, user_prompt: str, timeout: float = 10.0) -> dict[str, Any] | None:
        """Invoke configured LLM provider expecting a JSON object response; returns None on fallback."""
        if not self.is_enabled:
            return None

        attempts = max(len(self.api_keys), 1)
        for _ in range(attempts):
            api_key = self._current_key()
            try:
                raw_text = self._call_provider(system_prompt, user_prompt, api_key, timeout)
                if not raw_text:
                    return None
                return _extract_json_object(raw_text)
            except urllib.error.HTTPError as err:
                if err.code in (401, 403, 429) and len(self.api_keys) > 1:
                    self._rotate_key()
                    continue
                return None
            except Exception:
                return None
        return None

    def _call_provider(self, system_prompt: str, user_prompt: str, api_key: str | None, timeout: float) -> str | None:
        if self.provider == "gemini":
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}"
                f":generateContent?key={api_key}"
            )
            body = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                },
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.load(resp)
            candidates = data.get("candidates") or []
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts") or []
            return parts[0].get("text") if parts else None

        endpoint = self.base_url or "https://api.openai.com/v1"
        if not endpoint.endswith("/v1") and self.provider != "local":
            endpoint = f"{endpoint}/v1"
        url = f"{endpoint}/chat/completions" if self.provider != "local" else f"{endpoint}/v1/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        choices = data.get("choices") or []
        return choices[0]["message"]["content"] if choices else None


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = raw_text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except ValueError:
                return None
    return None
