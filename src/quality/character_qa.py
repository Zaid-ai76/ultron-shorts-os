"""Deterministic character identity checks for storyboard scenes."""

from __future__ import annotations

from typing import Any


def check_character_consistency(scenes: list[dict[str, Any]], characters: list[dict[str, Any]]) -> dict[str, Any]:
    known = {str(item.get("id")): item for item in characters if item.get("id")}
    issues: list[str] = []
    seen: dict[str, set[str]] = {}
    for scene in scenes:
        character_id = str(scene.get("character_id") or "")
        if character_id not in known:
            issues.append(f"scene_{scene.get('scene_number', '?')}:unknown_character:{character_id}")
            continue
        seen.setdefault(character_id, set()).add(str(scene.get("character_name") or ""))
    for character_id, names in seen.items():
        expected = str(known[character_id].get("name") or "")
        if names != {expected}:
            issues.append(f"character_name_mismatch:{character_id}")
    return {"passed": not issues, "issues": issues, "characters_seen": sorted(seen)}
