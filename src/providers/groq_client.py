"""Groq provider adapter placeholder used by the shared OpenAI-compatible router."""

from src.providers.llm_router import _openai_compatible
import os


def generate(prompt: str) -> str:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY is not configured")
    return _openai_compatible(prompt, "https://api.groq.com/openai/v1", key, os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"))

