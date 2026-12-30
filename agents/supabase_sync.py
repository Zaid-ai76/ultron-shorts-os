"""Supabase Storage & Postgres sync helper for Ultron Shorts OS.

Uploads generated MP4 takes and cached cartoon frames to the public `ultron-media`
bucket and upserts `runs` and `quota_snapshots` via PostgREST when `SUPABASE_URL`
and `SUPABASE_SERVICE_ROLE_KEY` are configured. Safely no-ops locally otherwise.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import requests

from agents.config import (
    ANALYTICS_SNAPSHOT_PATH,
    CACHE_DIR,
    OUTPUT_DIR,
    get_supabase_config,
    load_quota_log,
    today_utc,
    utc_now_iso,
)
from agents.telemetry import emit_event

DEFAULT_BUCKET = os.getenv("SUPABASE_MEDIA_BUCKET", "ultron-media").strip() or "ultron-media"
VIDEO_FILES = ("take_1.mp4", "take_2.mp4", "take_3.mp4", "best_take.mp4")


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


def upload_run_media(run_dir: Path, max_cache_images: int = 12) -> dict[str, str]:
    """Upload run MP4s (and recent cached PNGs) to `ultron-media` and return public URLs."""
    cfg = get_supabase_config()
    if not cfg:
        return {}
    supabase_url, service_key = cfg
    run_id = run_dir.name
    uploaded: dict[str, str] = {}

    for filename in VIDEO_FILES:
        local_file = run_dir / filename
        if local_file.exists():
            obj_path = f"runs/{run_id}/{filename}"
            url = _upload_file_to_storage(
                supabase_url, service_key, DEFAULT_BUCKET, obj_path, local_file, "video/mp4"
            )
            if url:
                uploaded[filename] = url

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


def sync_run_to_supabase(run_dir: Path | str, upload_media: bool = True) -> bool:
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
    if upload_media:
        video_urls = upload_run_media(target_dir)
    else:
        for filename in VIDEO_FILES:
            if (target_dir / filename).exists():
                video_urls[filename] = _public_storage_url(
                    supabase_url, DEFAULT_BUCKET, f"runs/{run_id}/{filename}"
                )

    status = (
        f"published_{publish_result['privacy_status']}"
        if publish_result and publish_result.get("privacy_status")
        else ("judged" if decision else meta.get("status", "unknown"))
    )

    row = {
        "run_id": run_id,
        "channel_id": meta.get("channel_id", "UCn2_fCacaM4v8gK5wHChBQQ"),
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
            optional_cols=("angle", "visual_mode", "format_mode", "pillar", "arc_id", "episode_number", "meta"),
            timeout=15,
        )
        if not resp.ok:
            print(f"[supabase] Warning: runs upsert failed ({resp.status_code}): {resp.text[:250]}")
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
