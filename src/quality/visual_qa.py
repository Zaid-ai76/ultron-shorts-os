"""Measurable visual/scene artifact checks; no perceptual quality claims."""

from __future__ import annotations

from pathlib import Path
from hashlib import sha256
from typing import Any


def check_scene_outputs(scene_paths: list[Path], *, minimum_bytes: int = 1000) -> dict[str, Any]:
    issues: list[str] = []
    seen_hashes: dict[str, int] = {}
    for index, path in enumerate(scene_paths, start=1):
        if not path.exists() or path.stat().st_size < minimum_bytes:
            issues.append(f"scene_{index}:missing_or_tiny")
            continue
        digest = sha256(path.read_bytes()).hexdigest()
        seen_hashes[digest] = seen_hashes.get(digest, 0) + 1
    repeated = [digest for digest, count in seen_hashes.items() if count >= 2]
    if repeated:
        issues.append("many_scene_outputs_same_size")
    return {"passed": not issues, "issues": issues, "scene_count": len(scene_paths), "repeated_sizes": repeated}
