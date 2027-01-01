"""Deterministic pre-render hook and duration linting."""

from __future__ import annotations

import re
from typing import Any


def lint_script(script: str, minimum_seconds: int = 55, maximum_seconds: int = 60, banned_words: list[str] | None = None) -> dict[str, Any]:
    text = " ".join((script or "").split())
    words = len(text.split())
    estimated_seconds = words / 2.5 if words else 0.0
    first_three_seconds = " ".join(text.split()[:13])
    banned = [word for word in (banned_words or []) if re.search(rf"\b{re.escape(word)}\b", text, re.I)]
    issues: list[str] = []
    if not first_three_seconds or len(first_three_seconds.split()) < 5:
        issues.append("weak_or_missing_first_three_second_hook")
    if estimated_seconds < minimum_seconds:
        issues.append("script_below_duration_window")
    if estimated_seconds > maximum_seconds:
        issues.append("script_exceeds_60_seconds")
    if banned:
        issues.append("banned_words:" + ",".join(banned))
    if not any(marker in text.lower() for marker in ("but", "until", "then", "finally", "what would you", "and that is why")):
        issues.append("missing_payoff_or_turn")
    return {"passed": not issues, "issues": issues, "word_count": words, "estimated_seconds": round(estimated_seconds, 2), "hook": first_three_seconds}

