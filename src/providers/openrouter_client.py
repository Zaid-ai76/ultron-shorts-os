"""OpenRouter free-model provider adapter."""

from src.providers.llm_router import _openai_compatible
import os


def generate(prompt: str) -> str:
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not configured")
    return _openai_compatible(prompt, "https://openrouter.ai/api/v1", key, os.getenv("OPENROUTER_MODEL", "openrouter/free"))

