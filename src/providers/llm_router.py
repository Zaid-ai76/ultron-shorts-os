"""Bounded JSON-first LLM routing with Gemini, Groq, and OpenRouter fallbacks."""

from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any, Callable

from agents.config import (
    call_with_retry,
    gemini_generate_content,
    get_gemini_model,
    get_provider_timeout_seconds,
    is_retryable_gemini_error,
    redact_secrets,
)
from src.cost_tracker import record_provider_event


def _json_payload(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0]
    value = json.loads(cleaned)
    if not isinstance(value, dict):
        raise ValueError("LLM response must be a JSON object")
    return value


def _openai_compatible(prompt: str, base_url: str, api_key: str, model: str) -> str:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.7}).encode()
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=get_provider_timeout_seconds()) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload["choices"][0]["message"]["content"]


def generate_json(
    prompt: str,
    required_keys: tuple[str, ...] = (),
    gemini_call: Callable[..., str] | None = None,
) -> tuple[dict[str, Any], str]:
    gemini_fn = gemini_call or gemini_generate_content
    providers: list[tuple[str, Any]] = [("gemini", lambda: gemini_fn(prompt, model=get_gemini_model()))]
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key:
        providers.append(("groq", lambda: _openai_compatible(prompt, "https://api.groq.com/openai/v1", groq_key, os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"))))
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if openrouter_key:
        providers.append(("openrouter", lambda: _openai_compatible(prompt, "https://openrouter.ai/api/v1", openrouter_key, os.getenv("OPENROUTER_MODEL", "openrouter/free"))))
    failures: list[str] = []
    for name, call in providers:
        started = time.monotonic()
        model = get_gemini_model() if name == "gemini" else (
            os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile") if name == "groq" else os.getenv("OPENROUTER_MODEL", "openrouter/free")
        )
        try:
            raw = call_with_retry(call, label=name, max_attempts=2, base_delay=1.0, retryable=is_retryable_gemini_error)
            value = _json_payload(raw)
            missing = [key for key in required_keys if key not in value]
            if missing:
                raise ValueError(f"Missing required JSON keys: {', '.join(missing)}")
            record_provider_event(name, model, True, started)
            return value, name
        except Exception as exc:
            record_provider_event(name, model, False, started)
            failures.append(f"{name}: {redact_secrets(exc)}")
    raise RuntimeError(redact_secrets("All LLM providers failed: " + " | ".join(failures)))


def generate_json_text(
    prompt: str,
    required_keys: tuple[str, ...] = (),
    gemini_call: Callable[..., str] | None = None,
) -> str:
    """Return validated structured output as JSON text for legacy prompt consumers."""
    value, _provider = generate_json(prompt, required_keys=required_keys, gemini_call=gemini_call)
    return json.dumps(value, ensure_ascii=False)

