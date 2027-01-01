"""Gemini provider adapter."""

from agents.config import gemini_generate_content, get_gemini_model


def generate(prompt: str) -> str:
    return gemini_generate_content(prompt, model=get_gemini_model())

