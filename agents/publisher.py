"""Publisher Agent v2.0: Auto-SEO metadata, pinned comment draft & copyright safety gate."""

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
from agents.supabase_sync import hydrate_run_from_supabase
from agents.telemetry import emit_event
from agents.storage import write_json
from agents.coordination import run_studio_task

DEFAULT_SEO_TAGS = [
    "Shorts", "HindiStories", "StoryTime", "ClipsOfStory", "HinglishStory",
    "AnimatedStory", "2DAnimation", "IndianComedy", "ChaiCorner", "MoralTwist",
    "FunnyStory", "PlotTwist", "YouTubeShorts", "StoryMasterZaid", "DesiHumor",
]


def _resolve_run_dir(run_dir: Path | str | None, hydrate_missing: bool = False) -> Path:
    if run_dir is None:
        resolved = get_latest_run_dir()
        if not resolved:
            raise FileNotFoundError(f"No run directories found in {OUTPUT_DIR}.")
        return resolved
    p = Path(run_dir)
    target = p if p.is_absolute() or p.exists() else (OUTPUT_DIR / run_dir)
    if not target.exists() and hydrate_missing and not p.is_absolute():
        hydrate_run_from_supabase(str(run_dir), download_video=False)
    if not target.exists():
        raise FileNotFoundError(f"Run directory not found: {target}")
    return target


def _verify_channel(youtube: Any, expected_channel_id: str, run_id: str) -> None:
    resp = youtube.channels().list(part="id,snippet", mine=True).execute()
    record_quota_usage("channels.list", units=1, uploads=0, run_id=run_id)
    items = resp.get("items", [])
    if not items:
        raise RuntimeError("Authenticated YouTube OAuth token returned no channels.")
    actual_id = items[0].get("id")
    actual_title = items[0].get("snippet", {}).get("title", "Unknown")
    if actual_id != expected_channel_id:
        raise RuntimeError(
            f"Channel mismatch! Expected {expected_channel_id}, got {actual_id} ({actual_title})."
        )


def _build_pinned_comment(meta: dict[str, Any], cfg: ChannelConfig) -> str:
    cast_chars = meta.get("cast_characters") or []
    lead_names: list[str] = []
    for char in cast_chars:
        if not isinstance(char, dict):
            continue
        name = str(char.get("name", "")).strip()
        role_low = str(char.get("role", "")).lower()
        if not name or "narrator" in name.lower() or "narrator" in role_low:
            continue
        lead_names.append(name)

    if len(lead_names) >= 2:
        return (
            f"Aap hote toh {lead_names[0]} ya {lead_names[1]} kiski side lete? "
            f"👇 Next story topic comment karo! — {cfg.channel_handle}"
        )
    if len(lead_names) == 1:
        return (
            f"Aapko {lead_names[0]} ka decision kaisa laga? "
            f"👇 Next story topic comment karo! — {cfg.channel_handle}"
        )
    return (
        f"Aapko is kahani ka kaunsa twist sabse best laga? "
        f"👇 Next story topic comment karo! — {cfg.channel_handle}"
    )


def _build_seo_metadata(run_dir: Path, cfg: ChannelConfig) -> dict[str, Any]:
    meta_path = run_dir / "run_meta.json"
    decision_path = run_dir / "decision.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    decision = json.loads(decision_path.read_text(encoding="utf-8")) if decision_path.exists() else {}

    winner_file = decision.get("winner") or meta.get("winner")
    winner_take = next((t for t in meta.get("takes", []) if t.get("file") == winner_file), None)
    if not winner_take and meta.get("takes"):
        winner_take = meta["takes"][0]

    raw_title = (winner_take or {}).get("title") or meta.get("topic") or cfg.channel_name
    clean_title = raw_title.replace("#Shorts", "").replace("#shorts", "").strip()
    ep_num = meta.get("episode_number") or decision.get("episode_number")
    total_eps = meta.get("total_episodes") or decision.get("total_episodes") or 10
    part_tag = f"Part {ep_num}/{total_eps}" if ep_num else ""
    if part_tag and f"part {ep_num}" not in clean_title.lower():
        suffix = f" ({part_tag}) #Shorts"
    else:
        suffix = " #Shorts"
    max_base = max(16, 70 - len(suffix))
    if len(clean_title) > max_base:
        clean_title = clean_title[: max_base - 1].rstrip(" ,.-!?") + "…"
    title = f"{clean_title}{suffix}"[:70]

    hook_line = (winner_take or {}).get("hook") or meta.get("topic") or "Wait for the twist!"
    recap_line = str(meta.get("recap_summary") or "").strip()
    twist_line = (winner_take or {}).get("twist_payoff") or "Aapne kya socha tha end mein kya hoga?"
    recap_block = f"Quick Recap ({part_tag}): {recap_line}\n" if (ep_num and int(ep_num) > 1 and recap_line) else ""
    description = (
        f"{hook_line}\n"
        f"{recap_block}"
        f"{twist_line}\n\n"
        f"Subscribe to {cfg.channel_name} ({cfg.channel_handle}) for daily family-safe 2D stories!\n"
        f"Credit: 100% original script, voiceover, and 2D animation by {cfg.channel_name}.\n\n"
        f"#Shorts #HindiStories #StoryTime #ClipsOfStory"
    )

    merged_tags: list[str] = []
    for t in [*(winner_take or {}).get("tags", []), *DEFAULT_SEO_TAGS]:
        clean = str(t).strip().lstrip("#")
        if clean and clean.lower() not in {m.lower() for m in merged_tags}:
            merged_tags.append(clean)
        if len(merged_tags) >= 15:
            break

    pinned_comment = _build_pinned_comment(meta, cfg)

    return {
        "title": title,
        "description": description,
        "tags": merged_tags,
        "pinned_comment": pinned_comment,
        "decision": decision,
        "meta": meta,
    }


def _persist_seo_to_decision(run_dir: Path, resolved: dict[str, Any]) -> None:
    decision_path = run_dir / "decision.json"
    if not decision_path.exists():
        return
    decision = resolved["decision"]
    decision["seo_title"] = resolved["title"]
    decision["seo_tags"] = resolved["tags"]
    decision["pinned_comment"] = resolved["pinned_comment"]
    write_json(decision_path, decision)


def publish_run(
    run_dir: Path | str | None = None,
    publish_live: bool = False,
    cfg: ChannelConfig | None = None,
    force_private: bool = False,
) -> dict[str, Any]:
    """Upload best_take.mp4 (or promote private -> public), hydrating from Supabase on ephemeral runners."""
    cfg = cfg or load_channel_config()
    target_dir = _resolve_run_dir(run_dir, hydrate_missing=True)
    run_id = target_dir.name
    video_path = target_dir / "best_take.mp4"
    result_path = target_dir / "publish_result.json"

    # On ephemeral runners where the dir existed partially (or lacked publish_result.json), check Supabase metadata.
    if not result_path.exists() or not (target_dir / "run_meta.json").exists():
        hydrate_run_from_supabase(run_id, download_video=False)

    existing_result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else None

    env_live = os.getenv("PUBLISH_LIVE", "false").strip().lower() in {"1", "true", "yes"}
    effective_privacy = "private" if force_private else ("public" if (publish_live or env_live) else cfg.default_privacy)
    if effective_privacy not in {"private", "unlisted", "public"}:
        effective_privacy = "private"

    is_promoting_existing = bool(
        existing_result
        and existing_result.get("video_id")
        and effective_privacy == "public"
        and existing_result.get("privacy_status") != "public"
    )
    is_already_public = bool(
        existing_result
        and existing_result.get("video_id")
        and effective_privacy == "public"
        and existing_result.get("privacy_status") == "public"
    )

    if is_already_public:
        print(f"[publisher] Run {run_id} is already published publicly: {existing_result.get('shorts_url')}")
        return existing_result

    if existing_result and existing_result.get("video_id") and not is_promoting_existing:
        if existing_result.get("privacy_status") == effective_privacy:
            return existing_result
        raise RuntimeError(f"Run {run_id} already has a video with a different privacy status. Review before retrying.")

    resolved = _build_seo_metadata(target_dir, cfg)
    decision = resolved["decision"]

    # Strict copyright / originality safety block for live/public publishing
    if effective_privacy == "public":
        copyright_safe = decision.get("copyright_safe", True)
        orig_score = float(decision.get("originality_safety_score", 100))
        if not copyright_safe or orig_score < 60:
            reason = decision.get("safety_notes") or f"originality_safety={orig_score}"
            emit_event("publisher", "error", f"Blocked public publish of {run_id}: {reason}", run_id=run_id)
            raise RuntimeError(
                f"BLOCKED public publishing for {run_id}: failed copyright/originality check ({reason})."
            )

    # Only require/download best_take.mp4 when performing a fresh upload (not when promoting an existing video_id)
    if not is_promoting_existing and (not video_path.exists() or video_path.stat().st_size == 0):
        hydrate_run_from_supabase(run_id, download_video=True)
    if not is_promoting_existing and (not video_path.exists() or video_path.stat().st_size == 0):
        raise FileNotFoundError(
            f"Missing best_take.mp4 in {target_dir} (and unavailable in Supabase Storage). Run judge.py first."
        )

    youtube = build_youtube_service()
    _verify_channel(youtube, cfg.channel_id, run_id)

    if is_promoting_existing and existing_result:
        video_id = existing_result["video_id"]
        print(f"[publisher] Promoting existing private Short {video_id} to PUBLIC...")
        youtube.videos().update(
            part="status",
            body={
                "id": video_id,
                "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
            },
        ).execute()
        record_quota_usage("videos.update.publish_live", units=50, uploads=0, run_id=run_id)

        existing_result["privacy_status"] = "public"
        existing_result["published_live_at"] = utc_now_iso()
        existing_result["pinned_comment"] = resolved["pinned_comment"]
        write_json(result_path, existing_result)
        _persist_seo_to_decision(target_dir, resolved)

        meta_path = target_dir / "run_meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["status"] = "published_public"
            meta["youtube_video_id"] = video_id
            meta["privacy_status"] = "public"
            write_json(meta_path, meta)

        print(f"[publisher] Live! https://youtube.com/shorts/{video_id}")
        emit_event("publisher", "completed", f"Promoted {video_id} to public", run_id=run_id)
        return existing_result

    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {
            "title": resolved["title"],
            "description": resolved["description"],
            "tags": resolved["tags"],
            "categoryId": "24",
        },
        "status": {
            "privacyStatus": effective_privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    print(
        f"[publisher] Uploading {video_path.name} ({video_path.stat().st_size / (1024*1024):.2f} MB) "
        f"as '{effective_privacy}' | Title: {resolved['title']}"
    )
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=4 * 1024 * 1024, resumable=True)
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
        "tags": resolved["tags"],
        "pinned_comment": resolved["pinned_comment"],
        "privacy_status": effective_privacy,
        "uploaded_at": utc_now_iso(),
        "published_live_at": utc_now_iso() if effective_privacy == "public" else None,
    }
    write_json(result_path, publish_result)
    _persist_seo_to_decision(target_dir, resolved)

    meta_path = target_dir / "run_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["status"] = f"published_{effective_privacy}"
        meta["youtube_video_id"] = video_id
        meta["privacy_status"] = effective_privacy
        write_json(meta_path, meta)

    print(f"[publisher] Uploaded ({effective_privacy}): {publish_result['shorts_url']}")
    print(f"[publisher] Suggested pinned comment: {publish_result['pinned_comment']}")
    emit_event("publisher", "completed", f"Uploaded {video_id} ({effective_privacy})", run_id=run_id)
    return publish_result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Upload best_take.mp4 with Auto-SEO & safety check.")
    parser.add_argument("--run-id", type=str, default=None)
    parser.add_argument("--publish-live", action="store_true")
    args = parser.parse_args()
    run_studio_task(OUTPUT_DIR, publish_run, run_dir=args.run_id, publish_live=args.publish_live)
