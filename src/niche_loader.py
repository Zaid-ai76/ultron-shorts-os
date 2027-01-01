"""Load and validate a niche profile without adding a YAML dependency."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
NICHES_DIR = ROOT_DIR / "niches"


def load_niche(name: str = "default") -> dict[str, Any]:
    path = NICHES_DIR / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Missing niche profile: {path}")
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("Niche profiles must use JSON-compatible YAML syntax") from exc
    if not isinstance(profile, dict):
        raise ValueError("Niche profile must be an object")
    required = {"name", "sources", "banned_words", "hook_weights", "voice_profile", "font_profile", "duration_min", "duration_max"}
    missing = sorted(required - set(profile))
    if missing:
        raise ValueError(f"Niche profile missing fields: {', '.join(missing)}")
    if int(profile["duration_max"]) > 60 or int(profile["duration_min"]) < 1:
        raise ValueError("Niche duration must be between 1 and 60 seconds")
    return profile

