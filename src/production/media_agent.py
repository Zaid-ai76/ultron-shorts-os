"""Media manifest worker; local media is always preferred."""

from pathlib import Path


def local_media_manifest(media_dir: Path) -> list[dict]:
    if not media_dir.exists():
        return []
    return [{"path": str(path), "source": "local", "license": "owned_or_locally_verified"} for path in sorted(media_dir.iterdir()) if path.is_file()]

