"""Publisher Agent: uploads best_take.mp4 to YouTube Data API v3 with quota tracking."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agents.config import (
    OUTPUT_DIR,
    ChannelConfig,
    build_youtube_service,
    get_latest_run_dir,
    load_channel_config,
    record_quota_usage,
    utc_now_iso,
)
from agents.telemetry import emit_event


def _resolve_run_dir(run_dir: Path | str | None) -> Path:
    if run_dir is None:
        resolved = get_latest_run_dir()
        if not resolved:
            raise FileNotFoundError(f"No run directories found in {OUTPUT_DIR}.")
        return resolved
    p = Path(run_dir)
    target = p if p.is_absolute() or p.exists() else (OUTPUT_DIR / run_dir)
    if not target.exists():
        raise FileNotFoundError(f"Run directory not found: {target}")
    return target


def _verify_channel(youtube: Any, expected_channel_id: str, run_id: str) -> None:
    resp = youtube.channels().list(part="id,snippet", mine=True).execute()
    record_quota_usage("channels.list", units=1, uploads=0, run_id=run_id)
    items = resp.get("items", [])
    if not items:
        raise RuntimeError(
            "Authenticated YouTube OAuth token returned no channels. "
            "Verify YOUTUBE_REFRESH_TOKEN belongs to the channel owner."
        )
    actual_id = items[0].get("id")
    actual_title = items[0].get("snippet", {}).get("title", "Unknown")
    if actual_id != expected_channel_id:
        raise RuntimeError(
            f"Channel mismatch! Refusing to upload. Expected {expected_channel_id}, "
            f"but OAuth token belongs to {actual_id} ({actual_title})."
        )


def _resolve_metadata(run_dir: Path, cfg: ChannelConfig) -> dict[str, Any]:
    meta_path = run_dir / "run_meta.json"
    decision_path = run_dir / "decision.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    decision = json.loads(decision_path.read_text(encoding="utf-8")) if decision_path.exists() else {}

    winner_file = decision.get("winner") or meta.get("winner")
    winner_take = None
    for take in meta.get("takes", []):
        if take.get("file") == winner_file:
            winner_take = take
            break
    if not winner_take and meta.get("takes"):
        winner_take = meta["takes"][0]

    title = (winner_take or {}).get("title") or f"{meta.get('topic', cfg.channel_name)} #Shorts"
    if "#shorts" not in title.lower():
        title = f"{title.strip()} #Shorts"
    title = title[:100]

    description = (winner_take or {}).get("description") or (
        f"{meta.get('topic', cfg.channel_name)}\n\n#Shorts #Storytelling"
    )
    if "#shorts" not in description.lower():
        description = f"{description.strip()}\n\n#Shorts"

    tags = (winner_take or {}).get("tags") or ["shorts", "storytelling", "clips"]
    return {"title": title, "description": description, "tags": tags, "meta": meta}


def publish_run(
    run_dir: Path | str | None = None,
    publish_live: bool = False,
    cfg: ChannelConfig | None = None,
) -> dict[str, Any]:
    """Upload best_take.mp4 (or promote an existing private upload to public if publish_live=True)."""
    cfg = cfg or load_channel_config()
    target_dir = _resolve_run_dir(run_dir)
    run_id = target_dir.name
    video_path = target_dir / "best_take.mp4"

    if not video_path.exists() or video_path.stat().st_size == 0:
        raise FileNotFoundError(
            f"Missing best_take.mp4 in {target_dir}. Run judge.py first to select the winning take."
        )

    env_live = os.getenv("PUBLISH_LIVE", "false").strip().lower() in {"1", "true", "yes"}
    effective_privacy = "public" if (publish_live or env_live) else cfg.default_privacy
    if effective_privacy not in {"private", "unlisted", "public"}:
        effective_privacy = "private"

    youtube = build_youtube_service()
    _verify_channel(youtube, cfg.channel_id, run_id)

    result_path = target_dir / "publish_result.json"
    existing_result = (
        json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else None
    )

    # If already uploaded as private and now approved for public, update status instead of re-uploading.
    if (
        existing_result
        and existing_result.get("video_id")
        and effective_privacy == "public"
        and existing_result.get("privacy_status") != "public"
    ):
        video_id = existing_result["video_id"]
        print(f"[publisher] Promoting existing private Short {video_id} to PUBLIC...")
        youtube.videos().update(
            part="status",
            body={
                "id": video_id,
                "status": {
                    "privacyStatus": "public",
                    "selfDeclaredMadeForKids": False,
                },
            },
        ).execute()
        record_quota_usage("videos.update.publish_live", units=50, uploads=0, run_id=run_id)

        existing_result["privacy_status"] = "public"
        existing_result["published_live_at"] = utc_now_iso()
        result_path.write_text(json.dumps(existing_result, indent=2), encoding="utf-8")

        meta_path = target_dir / "run_meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["status"] = "published_public"
            meta["youtube_video_id"] = video_id
            meta["privacy_status"] = "public"
            meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

        print(f"[publisher] Live! https://youtube.com/shorts/{video_id}")
        emit_event(
            "publisher",
            "completed",
            f"Promoted {video_id} to public",
            run_id=run_id,
            meta={"video_id": video_id, "privacy_status": "public"},
        )
        return existing_result

    resolved = _resolve_metadata(target_dir, cfg)
    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {
            "title": resolved["title"],
            "description": resolved["description"],
            "tags": resolved["tags"],
            "categoryId": "24",  # Entertainment
        },
        "status": {
            "privacyStatus": effective_privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    print(
        f"[publisher] Uploading {video_path.name} ({video_path.stat().st_size / (1024*1024):.2f} MB) "
        f"as '{effective_privacy}' to {cfg.channel_id}..."
    )
    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        chunksize=4 * 1024 * 1024,
        resumable=True,
    )
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"[publisher] Upload progress: {int(status.progress() * 100)}%")

    video_id = response.get("id")
    if not video_id:
        raise RuntimeError(f"YouTube upload completed without returning a video ID: {response}")

    record_quota_usage("videos.insert", units=1600, uploads=1, run_id=run_id)

    publish_result = {
        "run_id": run_id,
        "channel_id": cfg.channel_id,
        "video_id": video_id,
        "shorts_url": f"https://youtube.com/shorts/{video_id}",
        "studio_url": f"https://studio.youtube.com/video/{video_id}/edit",
        "title": resolved["title"],
        "privacy_status": effective_privacy,
        "uploaded_at": utc_now_iso(),
        "published_live_at": utc_now_iso() if effective_privacy == "public" else None,
    }
    result_path.write_text(json.dumps(publish_result, indent=2), encoding="utf-8")

    meta_path = target_dir / "run_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["status"] = f"published_{effective_privacy}"
        meta["youtube_video_id"] = video_id
        meta["privacy_status"] = effective_privacy
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"[publisher] Uploaded ({effective_privacy}): {publish_result['shorts_url']}")
    emit_event(
        "publisher",
        "completed",
        f"Uploaded {video_id} ({effective_privacy})",
        run_id=run_id,
        meta={"video_id": video_id, "privacy_status": effective_privacy},
    )
    return publish_result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Upload best_take.mp4 to YouTube Shorts.")
    parser.add_argument("--run-id", type=str, default=None, help="Run ID or path under output/.")
    parser.add_argument("--publish-live", action="store_true", help="Publish as public instead of private.")
    args = parser.parse_args()
    publish_run(run_dir=args.run_id, publish_live=args.publish_live)
