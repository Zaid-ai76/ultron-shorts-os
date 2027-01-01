"""Compatibility entry point for the blueprint's LLM router."""

from src.providers.llm_router import generate_json, generate_json_text

__all__ = ["generate_json", "generate_json_text"]

