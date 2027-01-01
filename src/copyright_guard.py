"""Hard publishing gate for duration, aspect, license, and dedup policy."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def validate_artifact(*, duration_seconds: float, width: int, height: int, license_records: list[dict], script_hash: str, used_script_hashes: list[str], music_path: Path | None, music_root: Path) -> dict[str, Any]:
    issues: list[str] = []
    if duration_seconds > 60:
        issues.append("duration_over_60_seconds")
    if (width, height) != (1080, 1920):
        issues.append("not_1080x1920")
    if not license_records or any(not item.get("license") for item in license_records):
        issues.append("missing_license_metadata")
    if script_hash in used_script_hashes:
        issues.append("repeated_script_hash")
    if music_path is not None:
        try:
            music_path.resolve().relative_to(music_root.resolve())
        except ValueError:
            issues.append("music_outside_approved_vault")
    return {"passed": not issues, "issues": issues}

