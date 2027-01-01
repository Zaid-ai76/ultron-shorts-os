"""Explicit restoration of a cloud checkpoint into a local workspace."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from agents.storage import write_json
from agents.supabase_sync import (
    MEDIA_MANIFEST, VIDEO_FILES, download_storage_file, fetch_run_from_supabase, file_digest,
)
from src.state_store import StateStore


def restore_run(run_id: str, output_dir: Path, store: StateStore) -> dict:
    if not re.fullmatch(r"run_[A-Za-z0-9_-]+", run_id):
        raise ValueError("Invalid run ID.")
    row = fetch_run_from_supabase(run_id)
    if not row:
        raise RuntimeError("Cloud run unavailable or not found.")
    meta = row.get("meta") or {}
    checkpoint = meta.get("_studio_checkpoint") or {}
    record = checkpoint.get("record") or {}
    if checkpoint.get("version") != 1 or record.get("run_id") != run_id:
        raise RuntimeError("Cloud run has no supported supervisor checkpoint. Recover its workflow artifact manually.")
    existing = next((r for r in store.load()["runs"] if r.get("run_id") == run_id), None)
    if existing and existing.get("youtube_video_id") and record.get("youtube_video_id") and (
        existing["youtube_video_id"] != record["youtube_video_id"]
    ):
        raise RuntimeError("Local and cloud upload IDs differ. Reconcile before restoring.")

    target = output_dir / run_id
    manifest = meta.get("_media_manifest") or {}
    expected = meta.get("_expected_media") or []
    if any(name not in VIDEO_FILES for name in expected) or any(name not in VIDEO_FILES for name in manifest):
        raise RuntimeError("Unsupported media entries in cloud checkpoint.")
    output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="restore-", dir=output_dir) as temporary:
        staging = Path(temporary)
        for name in expected:
            local = target / name
            entry = manifest.get(name) or {}
            if local.exists() and local.stat().st_size:
                if entry.get("sha256") and file_digest(local) != entry["sha256"]:
                    raise RuntimeError(f"Local media differs from cloud: {name}")
                continue
            if not entry.get("sha256") or not entry.get("size") or not entry.get("url"):
                raise RuntimeError(f"Cloud media incomplete: {name}. Recover it from the original workflow artifact.")
            if not download_storage_file(
                f"runs/{run_id}/{name}", staging / name, entry["url"],
                expected_sha256=entry["sha256"], expected_size=entry["size"],
            ):
                raise RuntimeError(f"Could not restore verified media: {name}")

        clean_meta = {k: v for k, v in meta.items() if k not in {
            "_studio_checkpoint", "_media_manifest", "_expected_media"
        }}
        documents = {
            "run_meta.json": clean_meta,
            "decision.json": row.get("decision"),
            "publish_result.json": row.get("publish_result"),
        }
        for name, value in documents.items():
            path = target / name
            if value is not None and path.exists() and json.loads(path.read_text(encoding="utf-8")) != value:
                raise RuntimeError(f"Local document differs from cloud: {name}")
        target.mkdir(parents=True, exist_ok=True)
        for name in expected:
            if (staging / name).exists():
                (staging / name).replace(target / name)
        for name, value in documents.items():
            if value is not None and not (target / name).exists():
                write_json(target / name, value)
        if manifest:
            local_manifest = {}
            if (target / MEDIA_MANIFEST).exists():
                local_manifest = json.loads((target / MEDIA_MANIFEST).read_text(encoding="utf-8"))
            write_json(target / MEDIA_MANIFEST, {**local_manifest, **manifest})
    if existing and record.get("youtube_video_id") and not existing.get("youtube_video_id"):
        # A cloud checkpoint can be newer than the local supervisor record.
        # Preserve the upload evidence so a resumed run cannot upload twice.
        restored = {**existing, "youtube_video_id": record["youtube_video_id"],
                    "sync_status": "pending"}
        if record.get("upload_status"):
            restored["upload_status"] = record["upload_status"]
        store.record_run(restored)
        return restored
    if not existing:
        record = {**record, "sync_status": "pending"}
        store.record_run(record)
        return record
    return existing
