"""Lightweight LLM client with API-key pool rotation and zero-dependency HTTP transport."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any

_THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_GEMINI_KEY_PREFIXES = ("AIza", "AQ.")
_ROTATABLE_HTTP_CODES = {400, 401, 403, 404, 429, 500, 502, 503}


def load_local_env(path: Path | str = ".env") -> bool:
    """Populate os.environ from a local dotenv file without overriding already-set variables."""
    env_path = Path(path)
    if not env_path.is_file():
        return False
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        key, separator, value = line.partition("=")
        key = key.strip()
        if separator and not key.startswith("#") and key.isidentifier():
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            os.environ.setdefault(key, value)
    return True


class RotatingLLMClient:
    """Calls Gemini, OpenAI-compatible, or Local Ollama endpoints with automatic key rotation."""

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        api_keys: list[str] | None = None,
        base_url: str | None = None,
        dashboard_db: Path | str | None = None,
        timeout: float | None = None,
        fallback_base_url: str | None = None,
        fallback_model: str | None = None,
        max_attempts: int = 4,
    ) -> None:
        self._lock = threading.Lock()
        self.provider = (provider or os.getenv("LLM_PROVIDER") or "auto").strip().lower()
        if self.provider == "ollama_local":
            self.provider = "ollama"
        self.model = (model or os.getenv("LLM_MODEL") or "").strip()
        self.base_url = (base_url or os.getenv("LLM_BASE_URL") or "").strip().rstrip("/")
        raw_fb_url = (fallback_base_url if fallback_base_url is not None else os.getenv("LLM_LOCAL_FALLBACK_URL", "")).strip().rstrip("/")
        if raw_fb_url.endswith("/v1"):
            raw_fb_url = raw_fb_url[:-3].rstrip("/")
        self.fallback_base_url = raw_fb_url
        self.fallback_model = (fallback_model or os.getenv("LLM_LOCAL_FALLBACK_MODEL") or "qwen2.5:7b").strip()
        self.max_attempts = max(1, max_attempts)
        self.last_retry_after = 0.0
        self._key_index = 0
        self._cooldown_until: dict[str, float] = {}
        self.last_error: str | None = None
        self.last_provider: str | None = None
        self.last_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0}
        self.api_keys = list(api_keys) if api_keys is not None else self._discover_keys(dashboard_db)

        if self.provider == "auto":
            if self.api_keys and self.api_keys[0].startswith(_GEMINI_KEY_PREFIXES):
                self.provider = "gemini"
            elif self.api_keys:
                self.provider = "openai"
            elif self.base_url:
                self.provider = "ollama"
            else:
                self.provider = "none"

        if self.provider in {"local", "ollama"}:
            if not self.base_url:
                self.base_url = "http://localhost:11434"
            if self.base_url.endswith("/v1"):
                self.base_url = self.base_url[:-3].rstrip("/")
            if not self.model:
                self.model = self._detect_ollama_model()

        if not self.model:
            if self.provider == "gemini":
                self.model = "gemini-3.5-flash-lite"
            elif self.provider in {"local", "ollama"}:
                self.model = "qwen3:8b"
            else:
                self.model = "gpt-4o-mini"

        default_timeout = 45.0 if self.provider in {"local", "ollama"} else 15.0
        env_timeout = os.getenv("LLM_TIMEOUT", "").strip()
        self.timeout = float(timeout if timeout is not None else (env_timeout or default_timeout))

    def _detect_ollama_model(self) -> str:
        """Pick the first non-embedding chat model from Ollama /api/tags, falling back to qwen3:8b."""
        try:
            req = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                data = json.load(resp)
            models = [str(m.get("name", "")).strip() for m in data.get("models") or [] if m.get("name")]
            chat_models = [m for m in models if "embed" not in m.lower()]
            if chat_models:
                return chat_models[0]
            if models:
                return models[0]
        except Exception:
            pass
        return "qwen3:8b"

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
                    db_prov_norm = str(db_provider or "").strip().lower()
                    if db_prov_norm == "ollama_local":
                        db_prov_norm = "ollama"
                    if isinstance(parsed, list) and parsed:
                        keys = [str(k).strip() for k in parsed if str(k).strip()]
                    if keys or db_prov_norm in {"local", "ollama"}:
                        if self.provider == "auto" and db_prov_norm:
                            self.provider = db_prov_norm
                        if not self.model and db_model:
                            self.model = str(db_model).strip()
                        if not self.base_url and local_ep:
                            self.base_url = str(local_ep).strip().rstrip("/")
                        if keys and isinstance(active_idx, int):
                            self._key_index = active_idx % len(keys)
            except (sqlite3.Error, ValueError):
                pass
        return keys

    @property
    def is_enabled(self) -> bool:
        if self.provider == "none":
            return False
        if self.provider in {"local", "ollama"}:
            return bool(self.base_url)
        return bool(self.api_keys)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.is_enabled,
                "provider": self.provider,
                "last_provider": self.last_provider,
                "model": self.model,
                "base_url": self.base_url or None,
                "fallback_base_url": self.fallback_base_url or None,
                "timeout": self.timeout,
                "key_count": len(self.api_keys),
                "active_key_index": self._key_index if self.api_keys else 0,
                "last_error": self.last_error,
            }

    def _acquire_ready_key(self) -> tuple[str | None, bool]:
        """Return (key, has_key_slot) using round-robin while skipping keys in temporary cooldown."""
        with self._lock:
            if not self.api_keys:
                return None, True
            now = time.monotonic()
            total = len(self.api_keys)
            for offset in range(total):
                idx = (self._key_index + offset) % total
                candidate = self.api_keys[idx]
                if self._cooldown_until.get(candidate, 0.0) <= now:
                    self._key_index = (idx + 1) % total
                    return candidate, True
            return None, False

    def _mark_cooldown(self, api_key: str | None, seconds: float) -> None:
        if not api_key:
            return
        with self._lock:
            self._cooldown_until[api_key] = time.monotonic() + seconds

    def _call_ollama_native(
        self,
        base_url: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        timeout: float,
        temperature: float = 0.2,
        num_predict: int = 240,
    ) -> str | None:
        native_url = f"{base_url}/api/chat"
        native_body = {
            "model": model,
            "stream": False,
            "think": False,
            "format": "json",
            "options": {"temperature": float(temperature), "repeat_penalty": 1.15, "num_predict": int(num_predict)},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(
            native_url,
            data=json.dumps(native_body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        self.last_usage = {
            "prompt_tokens": int(data.get("prompt_eval_count") or 0),
            "completion_tokens": int(data.get("eval_count") or 0),
        }
        msg = data.get("message")
        return msg.get("content") if isinstance(msg, dict) else None

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        timeout: float | None = None,
        *,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any] | None:
        """Invoke configured LLM provider expecting a JSON object response, with key rotation and local fallback."""
        if not self.is_enabled:
            return None

        effective_timeout = float(timeout if timeout is not None else self.timeout)
        max_attempts = min(len(self.api_keys), self.max_attempts) if self.api_keys else 1
        self.last_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        self.last_retry_after = 0.0
        for _ in range(max_attempts):
            api_key, ready = self._acquire_ready_key()
            if not ready:
                break
            try:
                raw_text = self._call_provider(
                    system_prompt,
                    user_prompt,
                    api_key,
                    effective_timeout,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                )
                if not raw_text:
                    self.last_error = "LLM returned empty response"
                    break
                parsed = _extract_json_object(raw_text)
                if parsed is None:
                    self.last_error = "LLM output is not valid JSON"
                    break
                self.last_error = None
                self.last_provider = self.provider
                return parsed
            except urllib.error.HTTPError as err:
                self.last_error = f"HTTP {err.code}"
                if err.code in (400, 401, 403, 404):
                    cooldown = 300.0
                elif err.code in (500, 502, 503):
                    cooldown = 3.0
                else:
                    cooldown = 10.0
                if err.headers:
                    try:
                        cooldown = max(cooldown, float(err.headers.get("Retry-After", 0)))
                    except (TypeError, ValueError):
                        pass
                self.last_retry_after = cooldown
                self._mark_cooldown(api_key, cooldown)
                if err.code in _ROTATABLE_HTTP_CODES and len(self.api_keys) > 1:
                    continue
                break
            except Exception as err:
                self.last_error = f"{type(err).__name__}: {err}"[:160]
                self._mark_cooldown(api_key, 10.0)
                if len(self.api_keys) > 1:
                    continue
                break

        if self.fallback_base_url and self.provider not in {"none", "local", "ollama"}:
            fb_timeout = float(os.getenv("LLM_LOCAL_FALLBACK_TIMEOUT", "45.0"))
            try:
                fb_raw = self._call_ollama_native(
                    self.fallback_base_url,
                    self.fallback_model,
                    system_prompt,
                    user_prompt,
                    fb_timeout,
                    temperature=temperature if temperature is not None else 0.2,
                    num_predict=max_output_tokens or 240,
                )
                if fb_raw:
                    parsed = _extract_json_object(fb_raw)
                    if parsed is not None:
                        self.last_error = None
                        self.last_provider = "ollama"
                        return parsed
            except Exception as err:
                self.last_error = f"fallback {type(err).__name__}: {err}"[:160]
        return None

    def _call_provider(
        self,
        system_prompt: str,
        user_prompt: str,
        api_key: str | None,
        timeout: float,
        *,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> str | None:
        if self.provider == "gemini":
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}"
                f":generateContent?key={api_key}"
            )
            gen_cfg: dict[str, Any] = {
                "temperature": 0.1 if temperature is None else float(temperature),
                "responseMimeType": "application/json",
            }
            if max_output_tokens is not None:
                gen_cfg["maxOutputTokens"] = int(max_output_tokens)
            body = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.load(resp)
            usage = data.get("usageMetadata") or {}
            self.last_usage = {
                "prompt_tokens": int(usage.get("promptTokenCount") or 0),
                "completion_tokens": int(usage.get("candidatesTokenCount") or 0),
            }
            candidates = data.get("candidates") or []
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts") or []
            return parts[0].get("text") if parts else None

        if self.provider in {"local", "ollama"}:
            try:
                return self._call_ollama_native(
                    self.base_url,
                    self.model,
                    system_prompt,
                    user_prompt,
                    timeout,
                    temperature=0.2 if temperature is None else float(temperature),
                    num_predict=max_output_tokens or 240,
                )
            except urllib.error.HTTPError as err:
                if err.code not in (404, 405):
                    raise

        endpoint = self.base_url or "https://api.openai.com/v1"
        if not endpoint.endswith("/v1"):
            endpoint = f"{endpoint}/v1"
        url = f"{endpoint}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": self.model,
            "temperature": 0.1 if temperature is None else float(temperature),
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if max_output_tokens is not None:
            body["max_tokens"] = int(max_output_tokens)
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        usage = data.get("usage") or {}
        self.last_usage = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
        }
        choices = data.get("choices") or []
        return choices[0]["message"]["content"] if choices else None


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = _THINK_TAG_RE.sub("", raw_text).strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    def _unwrap(parsed: Any) -> dict[str, Any] | None:
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list) and len(parsed) == 1 and isinstance(parsed[0], dict):
            return parsed[0]
        return None
    try:
        unwrapped = _unwrap(json.loads(text))
        if unwrapped is not None:
            return unwrapped
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return _unwrap(json.loads(text[start : end + 1]))
        except ValueError:
            return None
    return None
