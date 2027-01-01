"""Supabase Storage & Postgres sync helper for Ultron Shorts OS.

Uploads generated MP4 takes and cached cartoon frames to the public `ultron-media`
bucket and upserts `runs` and `quota_snapshots` via PostgREST when `SUPABASE_URL`
and `SUPABASE_SERVICE_ROLE_KEY` are configured. Safely no-ops locally otherwise.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

import requests

from agents.config import (
    ANALYTICS_SNAPSHOT_PATH,
    CACHE_DIR,
    DEFAULT_CHANNEL_ID,
    LESSONS_LEARNED_PATH,
    OUTPUT_DIR,
    SERIES_BIBLE_PATH,
    STORY_ARCS_PATH,
    get_supabase_config,
    load_quota_log,
    today_utc,
    utc_now_iso,
)
from agents.telemetry import emit_event
from agents.storage import write_json

DEFAULT_BUCKET = os.getenv("SUPABASE_MEDIA_BUCKET", "ultron-media").strip() or "ultron-media"
VIDEO_FILES = ("take_1.mp4", "take_2.mp4", "take_3.mp4", "best_take.mp4")
MEDIA_MANIFEST = ".media_sync_manifest.json"
STUDIO_STATE_FILES: dict[str, Path] = {
    "story_arcs": STORY_ARCS_PATH,
    "series_bible": SERIES_BIBLE_PATH,
    "lessons_learned": LESSONS_LEARNED_PATH,
}

# Versions observed at the start of this process's run. Missing entries mean
# the remote state could not be read, so writes must not proceed.
_state_versions: dict[str, str | None] = {}
_state_hashes: dict[str, str] = {}
STATE_CONFLICT_FILE = OUTPUT_DIR / "studio_sync_conflict.json"


def _state_hash(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def studio_reconciliation_action(local_hash: str | None, remote_hash: str,
                                 baseline_hash: str | None) -> str:
    """Classify a pair without choosing an authority for divergent histories."""
    if local_hash == remote_hash:
        return "match"
    if local_hash is None:
        return "pull"
    if baseline_hash == local_hash:
        return "pull"
    if baseline_hash == remote_hash:
        return "keep_local"
    return "conflict"


def _record_state_conflict(state_key: str) -> None:
    write_json(STATE_CONFLICT_FILE, {
        "key": state_key, "observed_updated_at": _state_versions.get(state_key),
        "recorded_at": utc_now_iso(),
    })


def _local_sync_hashes(local_path: Path) -> dict[str, str]:
    manifest = local_path.parent / "studio_sync_versions.json"
    return json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}


def _remember_state(state_key: str, local_path: Path, digest: str) -> None:
    hashes = _local_sync_hashes(local_path)
    hashes[state_key] = digest
    write_json(local_path.parent / "studio_sync_versions.json", hashes)


def _headers(service_key: str, content_type: str = "application/json", prefer: str | None = None) -> dict[str, str]:
    h = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": content_type,
    }
    if prefer:
        h["Prefer"] = prefer
    return h


def _public_storage_url(supabase_url: str, bucket: str, object_path: str) -> str:
    return f"{supabase_url}/storage/v1/object/public/{bucket}/{object_path}"


def _upload_file_to_storage(
    supabase_url: str,
    service_key: str,
    bucket: str,
    object_path: str,
    local_path: Path,
    content_type: str,
) -> str | None:
    if not local_path.exists() or local_path.stat().st_size == 0:
        return None
    endpoint = f"{supabase_url}/storage/v1/object/{bucket}/{object_path}"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": content_type,
        "x-upsert": "true",
    }
    try:
        with local_path.open("rb") as fh:
            resp = requests.post(endpoint, headers=headers, data=fh, timeout=180)
        if not resp.ok:
            print(f"[supabase] Storage upload failed for {object_path} ({resp.status_code}): {resp.text[:200]}")
            return None
        return _public_storage_url(supabase_url, bucket, object_path)
    except Exception as exc:
        print(f"[supabase] Storage upload error for {object_path}: {exc}")
        return None


def file_digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_media_manifest(run_dir: Path) -> dict[str, dict]:
    try:
        value = json.loads((run_dir / MEDIA_MANIFEST).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def upload_run_media(run_dir: Path, max_cache_images: int = 12) -> dict[str, str]:
    """Upload run MP4s (and recent cached PNGs) to `ultron-media` and return public URLs."""
    cfg = get_supabase_config()
    if not cfg:
        return {}
    supabase_url, service_key = cfg
    run_id = run_dir.name
    uploaded: dict[str, str] = {}
    manifest = load_media_manifest(run_dir)

    for filename in VIDEO_FILES:
        local_file = run_dir / filename
        previous = manifest.get(filename, {})
        if not local_file.exists() and previous.get("sha256") and previous.get("size") and previous.get("url"):
            uploaded[filename] = previous["url"]
            continue
        if local_file.exists():
            size = local_file.stat().st_size
            if not size:
                continue
            digest = file_digest(local_file)
            if previous.get("sha256") == digest and previous.get("size") == size and previous.get("url"):
                uploaded[filename] = previous["url"]
                continue
            if filename in manifest:
                manifest.pop(filename)
                write_json(run_dir / MEDIA_MANIFEST, manifest)
            obj_path = f"runs/{run_id}/{filename}"
            url = _upload_file_to_storage(
                supabase_url, service_key, DEFAULT_BUCKET, obj_path, local_file, "video/mp4"
            )
            if url:
                uploaded[filename] = url
                manifest[filename] = {"sha256": digest, "size": size, "url": url}
                write_json(run_dir / MEDIA_MANIFEST, manifest)

    # Upload recently updated cached cartoon frames so frames persist across ephemeral runners.
    if CACHE_DIR.exists():
        pngs = sorted(CACHE_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:max_cache_images]
        for png in pngs:
            _upload_file_to_storage(
                supabase_url, service_key, DEFAULT_BUCKET, f"cache/{png.name}", png, "image/png"
            )

    if uploaded:
        print(f"[supabase] Uploaded {len(uploaded)} video(s) for {run_id} to bucket '{DEFAULT_BUCKET}'.")
    return uploaded


def _post_with_schema_drift_retry(
    endpoint: str,
    headers: dict[str, str],
    row: dict[str, Any],
    optional_cols: tuple[str, ...] = ("angle", "analytics"),
    timeout: int = 15,
) -> requests.Response:
    """POST row to Supabase PostgREST, gracefully dropping missing optional columns on PGRST204."""
    payload = dict(row)
    resp = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
    if resp.ok:
        return resp

    dropped: list[str] = []
    for _ in range(len(optional_cols)):
        if resp.status_code != 400 or "PGRST204" not in resp.text:
            break
        removed_any = False
        for col in optional_cols:
            if col in payload and f"'{col}'" in resp.text:
                payload.pop(col, None)
                dropped.append(col)
                removed_any = True
        if not removed_any:
            break
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
        if resp.ok:
            print(f"[supabase] Synced after skipping missing optional column(s): {', '.join(dropped)}")
            return resp
    return resp


def fetch_run_from_supabase(run_id: str) -> dict[str, Any] | None:
    """Fetch a single run row from Supabase `runs` by `run_id`."""
    cfg = get_supabase_config()
    if not cfg or not run_id:
        return None
    supabase_url, service_key = cfg
    endpoint = f"{supabase_url}/rest/v1/runs"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }
    try:
        resp = requests.get(
            endpoint,
            headers=headers,
            params={"run_id": f"eq.{run_id}", "select": "*", "limit": "1"},
            timeout=15,
        )
        if not resp.ok:
            print(f"[supabase] Warning: fetch run {run_id} failed ({resp.status_code}): {resp.text[:200]}")
            return None
        rows = resp.json()
        return rows[0] if isinstance(rows, list) and rows else None
    except Exception as exc:
        print(f"[supabase] Warning: fetch run {run_id} unreachable ({exc})")
        return None


def download_storage_file(
    object_path: str,
    local_path: Path,
    public_url: str | None = None,
    *,
    expected_sha256: str | None = None,
    expected_size: int | None = None,
) -> bool:
    """Download a media artifact from Supabase Storage to `local_path`."""
    cfg = get_supabase_config()
    if not cfg:
        return False
    supabase_url, service_key = cfg
    candidates: list[tuple[str, dict[str, str]]] = []
    if public_url:
        candidates.append((public_url, {}))
    candidates.append(
        (
            f"{supabase_url}/storage/v1/object/{DEFAULT_BUCKET}/{object_path}",
            {"apikey": service_key, "Authorization": f"Bearer {service_key}"},
        )
    )

    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = local_path.with_suffix(local_path.suffix + ".part")
    for url, headers in candidates:
        try:
            with requests.get(url, headers=headers, stream=True, timeout=180) as resp:
                if not resp.ok:
                    print(f"[supabase] Storage download failed ({resp.status_code}) for {object_path}")
                    continue
                bytes_written = 0
                with tmp_path.open("wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            fh.write(chunk)
                            bytes_written += len(chunk)
                if bytes_written == 0:
                    tmp_path.unlink(missing_ok=True)
                    continue
                if (expected_size is not None and bytes_written != expected_size) or (
                    expected_sha256 is not None and file_digest(tmp_path) != expected_sha256
                ):
                    tmp_path.unlink(missing_ok=True)
                    continue
                tmp_path.replace(local_path)
                print(f"[supabase] Downloaded {object_path} ({bytes_written / (1024 * 1024):.2f} MB) -> {local_path}")
                return True
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            print(f"[supabase] Storage download error for {object_path}: {exc}")
    return False


def hydrate_run_from_supabase(run_id: str, download_video: bool = True) -> dict[str, Any] | None:
    """Restore a run's JSON metadata (and optionally best_take.mp4) onto an ephemeral runner."""
    row = fetch_run_from_supabase(run_id)
    if not row:
        return None
    target_dir = OUTPUT_DIR / run_id
    target_dir.mkdir(parents=True, exist_ok=True)

    for json_field, filename in (
        ("meta", "run_meta.json"),
        ("decision", "decision.json"),
        ("publish_result", "publish_result.json"),
    ):
        data = row.get(json_field)
        fp = target_dir / filename
        if isinstance(data, dict) and not fp.exists():
            if json_field == "meta":
                manifest = data.get("_media_manifest") or {}
                if manifest and not (target_dir / MEDIA_MANIFEST).exists():
                    write_json(target_dir / MEDIA_MANIFEST, manifest)
                data = {k: v for k, v in data.items() if k not in {
                    "_media_manifest", "_studio_checkpoint", "_expected_media"
                }}
            write_json(fp, data)

    if download_video:
        best_path = target_dir / "best_take.mp4"
        if not best_path.exists() or best_path.stat().st_size == 0:
            video_urls = row.get("video_urls") if isinstance(row.get("video_urls"), dict) else {}
            entry = ((row.get("meta") or {}).get("_media_manifest") or {}).get("best_take.mp4") or {}
            download_storage_file(
                object_path=f"runs/{run_id}/best_take.mp4",
                local_path=best_path,
                public_url=video_urls.get("best_take.mp4"),
                expected_sha256=entry.get("sha256"),
                expected_size=entry.get("size"),
            )
    return row


def push_studio_state(state_key: str, local_path: Path) -> bool:
    """Write only if the remote version still matches the one read at startup."""
    cfg = get_supabase_config()
    if not cfg or not local_path.exists() or state_key not in _state_versions:
        return False
    try:
        value = json.loads(local_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[supabase] Warning: failed to read {local_path.name} for state sync ({exc})")
        return False

    if _state_hashes.get(state_key) == _state_hash(value):
        return True
    supabase_url, service_key = cfg
    endpoint = f"{supabase_url}/rest/v1/studio_state"
    version = _state_versions[state_key]
    next_time = datetime.now(timezone.utc)
    if version is not None:
        previous = datetime.fromisoformat(version.replace("Z", "+00:00"))
        if previous.tzinfo is None:
            previous = previous.replace(tzinfo=timezone.utc)
        next_time = max(next_time, previous + timedelta(microseconds=1))
    next_version = next_time.isoformat()
    payload = {
        "key": state_key,
        "value": value,
        "updated_at": next_version,
    }
    try:
        headers = _headers(service_key, prefer="return=representation")
        if version is None:
            # A concurrent insert returns a conflict instead of overwriting it.
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=15)
        else:
            resp = requests.patch(endpoint, headers=headers, json=payload, timeout=15,
                                  params={"key": f"eq.{state_key}", "updated_at": f"eq.{version}"})
        if not resp.ok:
            print(f"[supabase] Warning: studio_state write '{state_key}' failed ({resp.status_code}).")
            _record_state_conflict(state_key)
            return False
        rows = resp.json()
        if not isinstance(rows, list) or len(rows) != 1:
            print(f"[supabase] Conflict: '{state_key}' changed in another process; local state retained.")
            _record_state_conflict(state_key)
            return False
        _state_versions[state_key] = rows[0]["updated_at"]
        _state_hashes[state_key] = _state_hash(value)
        _remember_state(state_key, local_path, _state_hashes[state_key])
        return True
    except Exception as exc:
        _record_state_conflict(state_key)
        print(f"[supabase] Warning: studio_state upsert '{state_key}' unreachable ({exc})")
        return False


def pull_studio_state(state_key: str, local_path: Path) -> bool:
    """Download a JSON state object from Supabase `studio_state` when missing or stale."""
    _state_versions.pop(state_key, None)
    _state_hashes.pop(state_key, None)
    cfg = get_supabase_config()
    if not cfg:
        return False
    supabase_url, service_key = cfg
    endpoint = f"{supabase_url}/rest/v1/studio_state"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }
    try:
        resp = requests.get(
            endpoint,
            headers=headers,
            params={"key": f"eq.{state_key}", "select": "value,updated_at", "limit": "1"},
            timeout=15,
        )
        if not resp.ok:
            print(f"[supabase] Warning: studio_state fetch '{state_key}' failed ({resp.status_code}): {resp.text[:200]}")
            return False
        rows = resp.json()
        if not isinstance(rows, list):
            return False
        if not rows:
            if state_key in _local_sync_hashes(local_path):
                _record_state_conflict(state_key)
                return False
            _state_versions[state_key] = None
            return False
        value = rows[0].get("value")
        updated_at = rows[0].get("updated_at")
        if value is None or not isinstance(updated_at, str):
            return False
        # Parse before accepting the version, including when no local file exists.
        remote_time = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        if remote_time.tzinfo is None:
            remote_time = remote_time.replace(tzinfo=timezone.utc)
        remote_hash = _state_hash(value)
        local_hash = (_state_hash(json.loads(local_path.read_text(encoding="utf-8")))
                      if local_path.exists() else None)
        previous_hash = _local_sync_hashes(local_path).get(state_key)
        action = studio_reconciliation_action(local_hash, remote_hash, previous_hash)
        if action == "conflict":
            _record_state_conflict(state_key)
            return False
        if action in ("match", "keep_local"):
            _state_versions[state_key] = updated_at
            _state_hashes[state_key] = remote_hash
            _remember_state(state_key, local_path, remote_hash)
            return False
        local_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(local_path, value)
        _remember_state(state_key, local_path, remote_hash)
        _state_versions[state_key] = updated_at
        _state_hashes[state_key] = remote_hash
        print(f"[supabase] Pulled studio_state '{state_key}' -> {local_path.name}")
        return True
    except Exception as exc:
        _state_versions.pop(state_key, None)
        _state_hashes.pop(state_key, None)
        print(f"[supabase] Warning: studio_state fetch '{state_key}' unreachable ({exc})")
        return False


def sync_studio_state_down() -> dict[str, bool]:
    """Restore story_arcs, series_bible, and lessons_learned from Supabase on ephemeral runners."""
    results: dict[str, bool] = {}
    _state_versions.clear()
    _state_hashes.clear()
    if STATE_CONFLICT_FILE.exists():
        raise RuntimeError(f"Unresolved studio sync conflict. Review local and cloud state before removing {STATE_CONFLICT_FILE.name}.")
    if not get_supabase_config():
        return results
    for key, fp in STUDIO_STATE_FILES.items():
        results[key] = pull_studio_state(key, fp)
        if STATE_CONFLICT_FILE.exists():
            raise RuntimeError(f"Unresolved studio sync conflict. Review local and cloud state before removing {STATE_CONFLICT_FILE.name}.")
    missing = set(STUDIO_STATE_FILES) - set(_state_versions)
    if missing:
        raise RuntimeError(f"Cannot read shared studio state: {', '.join(sorted(missing))}. No run was started.")
    return results


def sync_studio_state_up() -> dict[str, bool]:
    """Persist story_arcs, series_bible, and lessons_learned to Supabase."""
    results: dict[str, bool] = {}
    if not get_supabase_config():
        return results
    for key, fp in STUDIO_STATE_FILES.items():
        if fp.exists():
            results[key] = push_studio_state(key, fp)
            if not results[key]:
                break
    return results


def sync_run_to_supabase(run_dir: Path | str, upload_media: bool = True,
                         checkpoint: dict | None = None) -> bool:
    """Upsert a run directory's metadata, judge decision, publish result, and media URLs to Supabase."""
    cfg = get_supabase_config()
    if not cfg:
        return False
    supabase_url, service_key = cfg

    p = Path(run_dir)
    target_dir = p if p.is_absolute() or p.exists() else (OUTPUT_DIR / str(run_dir))
    if not target_dir.exists():
        return False

    def _read(name: str) -> dict[str, Any] | None:
        fp = target_dir / name
        if not fp.exists():
            return None
        try:
            return json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            return None

    meta = _read("run_meta.json") or {}
    decision = _read("decision.json")
    publish_result = _read("publish_result.json")
    run_id = meta.get("run_id") or target_dir.name

    video_urls: dict[str, str] = {}
    existing_row = None
    if upload_media:
        video_urls = upload_run_media(target_dir)
    else:
        existing_row = fetch_run_from_supabase(run_id)
        if not existing_row:
            print("[supabase] Existing run unavailable; preserving cloud media references.")
            return False
        if existing_row and isinstance(existing_row.get("video_urls"), dict):
            video_urls = existing_row["video_urls"]

    previous_meta = (existing_row or {}).get("meta") or {}
    manifest = load_media_manifest(target_dir) or previous_meta.get("_media_manifest", {})
    meta = {**meta, "_media_manifest": manifest}
    if checkpoint is not None:
        meta["_studio_checkpoint"] = {"version": 1, "record": checkpoint}
    elif "_studio_checkpoint" in previous_meta:
        meta["_studio_checkpoint"] = previous_meta["_studio_checkpoint"]
    expected = {name for name in VIDEO_FILES if (target_dir / name).exists()}
    expected.update(take["file"] for take in (meta.get("takes") or [])
                    if isinstance(take, dict) and take.get("file") in VIDEO_FILES)
    expected.update(name for name in manifest if name in VIDEO_FILES)
    if decision:
        expected.add("best_take.mp4")
    if upload_media:
        meta["_expected_media"] = sorted(expected)
    elif "_expected_media" in previous_meta:
        meta["_expected_media"] = previous_meta["_expected_media"]
    missing_media = expected - set(video_urls) if upload_media else set()

    status = (
        f"published_{publish_result['privacy_status']}"
        if publish_result and publish_result.get("privacy_status")
        else ("judged" if decision else meta.get("status", "unknown"))
    )

    row = {
        "run_id": run_id,
        "channel_id": meta.get("channel_id", DEFAULT_CHANNEL_ID),
        "topic": meta.get("topic") or (decision or {}).get("topic") or run_id,
        "angle": meta.get("angle"),
        "visual_mode": meta.get("visual_mode", "animated_story"),
        "format_mode": meta.get("format_mode") or meta.get("content_pillar"),
        "pillar": meta.get("content_pillar") or meta.get("pillar") or meta.get("format_mode"),
        "arc_id": meta.get("arc_id") or (decision or {}).get("arc_id"),
        "episode_number": meta.get("episode_number") or (decision or {}).get("episode_number"),
        "status": status,
        "winner": (decision or {}).get("winner") or meta.get("winner"),
        "winner_score": (decision or {}).get("winner_score"),
        "meta": meta,
        "decision": decision,
        "publish_result": publish_result,
        "video_urls": video_urls,
        "created_at": meta.get("created_at") or utc_now_iso(),
        "updated_at": utc_now_iso(),
    }

    endpoint = f"{supabase_url}/rest/v1/runs?on_conflict=run_id"
    try:
        resp = _post_with_schema_drift_retry(
            endpoint,
            headers=_headers(service_key, prefer="resolution=merge-duplicates,return=minimal"),
            row=row,
            optional_cols=("angle", "visual_mode", "format_mode", "pillar", "arc_id", "episode_number"),
            timeout=15,
        )
        if not resp.ok:
            print(f"[supabase] Warning: runs upsert failed ({resp.status_code}): {resp.text[:250]}")
            return False
        if missing_media:
            print("[supabase] Run metadata saved; media still pending:", ", ".join(sorted(missing_media)))
            return False
        emit_event("supabase", "completed", f"Synced run {run_id} ({status})", run_id=run_id)
        return True
    except Exception as exc:
        print(f"[supabase] Warning: runs upsert unreachable ({exc})")
        return False


def sync_quota_snapshot() -> bool:
    """Upsert today's quota usage and latest analytics snapshot into Supabase `quota_snapshots`."""
    cfg = get_supabase_config()
    if not cfg:
        return False
    supabase_url, service_key = cfg

    quota = load_quota_log()
    day_key = today_utc()
    day_entry = quota.get("days", {}).get(day_key, {"units_used": 0, "uploads": 0, "events": []})

    analytics: dict[str, Any] | None = None
    if ANALYTICS_SNAPSHOT_PATH.exists():
        try:
            analytics = json.loads(ANALYTICS_SNAPSHOT_PATH.read_text(encoding="utf-8"))
        except Exception:
            analytics = None

    row = {
        "day_key": day_key,
        "daily_limit": int(quota.get("daily_limit", 10_000)),
        "units_used": int(day_entry.get("units_used", 0)),
        "uploads": int(day_entry.get("uploads", 0)),
        "events": day_entry.get("events", [])[-25:],
        "analytics": analytics,
        "updated_at": utc_now_iso(),
    }

    endpoint = f"{supabase_url}/rest/v1/quota_snapshots?on_conflict=day_key"
    try:
        resp = _post_with_schema_drift_retry(
            endpoint,
            headers=_headers(service_key, prefer="resolution=merge-duplicates,return=minimal"),
            row=row,
            optional_cols=("analytics", "events"),
            timeout=12,
        )
        if not resp.ok:
            print(f"[supabase] Warning: quota_snapshots upsert failed ({resp.status_code}): {resp.text[:250]}")
            return False
        return True
    except Exception as exc:
        print(f"[supabase] Warning: quota_snapshots unreachable ({exc})")
        return False
