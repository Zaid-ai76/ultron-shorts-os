"""Normalized topic and script hash utilities."""

from src.state_store import stable_hash


def topic_hash(topic: str) -> str:
    return stable_hash(" ".join((topic or "").lower().split()))


def script_hash(script: str) -> str:
    return stable_hash(" ".join((script or "").lower().split()))

