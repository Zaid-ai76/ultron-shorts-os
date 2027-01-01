"""Atomic scene-level checkpoints for resumable local production."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

from agents.storage import write_json


CHECKPOINT_NAME = "scene_checkpoint.json"


def scene_fingerprint(scene: dict[str, Any], character: dict[str, Any]) -> str:
    payload = {"scene": scene, "character": character}
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_checkpoint(run_dir: Path) -> dict[str, Any]:
    path = run_dir / CHECKPOINT_NAME
    if not path.exists():
        return {"version": 1, "scenes": {}}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) and isinstance(value.get("scenes"), dict) else {"version": 1, "scenes": {}}
    except (OSError, ValueError):
        return {"version": 1, "scenes": {}}


def prepare_checkpoint(
    run_dir: Path,
    take_number: int,
    scenes: list[dict[str, Any]],
    cast_map: dict[str, dict[str, Any]],
    retry_limit: int = 2,
) -> dict[str, Any]:
    run_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = load_checkpoint(run_dir)
    checkpoint.setdefault("version", 1)
    entries = checkpoint.setdefault("scenes", {})
    for scene in scenes:
        number = str(scene.get("scene_number"))
        character = cast_map.get(str(scene.get("character_id")), {})
        fingerprint = scene_fingerprint(scene, character)
        key = f"take_{take_number}_scene_{number}"
        previous = entries.get(key, {})
        if previous.get("fingerprint") != fingerprint:
            entries[key] = {
                "take_number": take_number,
                "scene_number": int(scene.get("scene_number") or 0),
                "fingerprint": fingerprint,
                "status": "pending",
                "attempts": 0,
                "retry_limit": retry_limit,
                "artifacts": {},
            }
        else:
            previous["retry_limit"] = retry_limit
    write_json(run_dir / CHECKPOINT_NAME, checkpoint)
    return checkpoint


def scene_entry(run_dir: Path, take_number: int, scene_number: int) -> dict[str, Any]:
    return load_checkpoint(run_dir).get("scenes", {}).get(f"take_{take_number}_scene_{scene_number}", {})


def can_reuse_scene(run_dir: Path, take_number: int, scene_number: int, fingerprint: str, artifacts: list[Path]) -> bool:
    entry = scene_entry(run_dir, take_number, scene_number)
    return (
        entry.get("status") == "approved"
        and entry.get("fingerprint") == fingerprint
        and all(path.exists() and path.stat().st_size > 0 for path in artifacts)
    )


def mark_scene(
    run_dir: Path,
    take_number: int,
    scene_number: int,
    status: str,
    *,
    artifacts: dict[str, str] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    checkpoint = load_checkpoint(run_dir)
    key = f"take_{take_number}_scene_{scene_number}"
    entry = checkpoint.setdefault("scenes", {}).setdefault(key, {"attempts": 0, "retry_limit": 2})
    if status in {"voice_generating", "rendering"}:
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        if entry["attempts"] > int(entry.get("retry_limit", 2)):
            raise RuntimeError(f"Scene retry limit exceeded: {key}")
    entry["status"] = status
    if artifacts:
        entry.setdefault("artifacts", {}).update(artifacts)
    if error:
        entry["error"] = error[:500]
    write_json(run_dir / CHECKPOINT_NAME, checkpoint)
    return entry


def failed_scene_numbers(run_dir: Path, take_number: int) -> list[int]:
    checkpoint = load_checkpoint(run_dir)
    return sorted(
        int(entry.get("scene_number"))
        for entry in checkpoint.get("scenes", {}).values()
        if entry.get("take_number") == take_number and entry.get("status") == "failed"
    )
