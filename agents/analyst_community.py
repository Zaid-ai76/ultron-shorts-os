"""Analyst & Community Agent: fetches Shorts stats/comments and drafts replies for manual approval."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agents.brain import load_lessons_learned, save_lessons_learned
from agents.config import (
    ANALYTICS_SNAPSHOT_PATH,
    OUTPUT_DIR,
    ChannelConfig,
    build_youtube_service,
    gemini_generate_content,
    get_gemini_model,
    load_channel_config,
    record_quota_usage,
    strip_json_fences,
    utc_now_iso,
)
from agents.telemetry import emit_event
from agents.storage import write_json
from agents.coordination import run_studio_task


def _draft_replies_with_gemini(
    cfg: ChannelConfig,
    comments: list[dict[str, Any]],
) -> dict[str, str]:
    """Draft in bounded batches so comments beyond the first 15 are included."""
    drafts: dict[str, str] = {}
    for start in range(0, len(comments), 15):
        drafts.update(_draft_reply_batch(cfg, comments[start:start + 15]))
    return drafts


def _draft_reply_batch(
    cfg: ChannelConfig,
    comments: list[dict[str, Any]],
) -> dict[str, str]:
    """Generate concise, human-friendly reply drafts for manual approval (never auto-posted)."""
    if not comments:
        return {}
    alternate_configured = bool(os.getenv("FREELLMAPI_BASE_URL", "").strip() and os.getenv("FREELLMAPI_API_KEY", "").strip())
    if not os.getenv("GEMINI_API_KEY", "").strip() and not alternate_configured:
        return {
            c["comment_id"]: "Thanks for watching! More stories coming soon."
            for c in comments
        }

    model = get_gemini_model()

    compact = [
        {"comment_id": c["comment_id"], "video_title": c["video_title"], "text": c["text"]}
        for c in comments[:15]
    ]
    prompt = f"""You manage YouTube Shorts community replies for "{cfg.channel_name}" ({cfg.channel_handle}).
Write a concise, warm, authentic reply (1 sentence, max 140 chars, no hashtags, no spam) for each comment.
Skip nothing. If a comment looks negative/spammy, write a calm neutral response or "[SKIP - review manually]".

Comments:
{json.dumps(compact, indent=2)}

Return ONLY a JSON object mapping `comment_id` to `draft_reply`:
{{
  "COMMENT_ID": "Draft reply text"
}}"""

    try:
        raw = gemini_generate_content(prompt, model=model)
        drafts = json.loads(strip_json_fences(raw))
        if isinstance(drafts, dict):
            return {str(k): str(v) for k, v in drafts.items()}
    except Exception as exc:
        print(f"[analyst] Warning: Gemini reply drafting failed ({exc}). Leaving drafts blank.")
    return {}


def _sync_viewer_performance_to_lessons(snapshot: dict[str, Any]) -> None:
    """Link real YouTube video stats back into output/lessons_learned.json so Brain learns from viewers."""
    shorts = snapshot.get("recent_shorts", [])
    if not shorts:
        return
    lessons = load_lessons_learned()
    ranked = sorted(shorts, key=lambda s: int(s.get("views", 0)), reverse=True)
    avg_views = round(sum(int(s.get("views", 0)) for s in shorts) / max(1, len(shorts)), 1)
    avg_likes = round(sum(int(s.get("likes", 0)) for s in shorts) / max(1, len(shorts)), 1)
    lessons["viewer_performance"] = {
        "updated_at": utc_now_iso(),
        "videos_tracked": len(shorts),
        "avg_views": avg_views,
        "avg_likes": avg_likes,
        "top_shorts": [
            {
                "video_id": s.get("video_id"),
                "title": s.get("title"),
                "views": int(s.get("views", 0)),
                "likes": int(s.get("likes", 0)),
                "comments": int(s.get("comments", 0)),
            }
            for s in ranked[:5]
        ],
    }
    save_lessons_learned(lessons)
    emit_event(
        "analyst",
        "completed",
        f"Linked viewer stats ({len(shorts)} Shorts, avg {avg_views} views) into lessons_learned.json",
    )


def collect_analytics_snapshot(
    max_videos: int = 10,
    max_comments: int = 20,
    run_dir: Path | str | None = None,
    cfg: ChannelConfig | None = None,
) -> dict[str, Any]:
    """Fetch channel metrics, recent videos, and comments, then save analytics_snapshot.json."""
    cfg = cfg or load_channel_config()
    youtube = build_youtube_service()

    # 1. Channel stats + uploads playlist
    ch_resp = youtube.channels().list(part="snippet,statistics,contentDetails", id=cfg.channel_id).execute()
    record_quota_usage("channels.list.analytics", units=1, uploads=0)
    ch_items = ch_resp.get("items", [])
    if not ch_items:
        raise RuntimeError(f"Channel not found: {cfg.channel_id}")

    channel = ch_items[0]
    channel_stats = channel.get("statistics", {})
    uploads_playlist = (
        channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    )

    recent_videos: list[dict[str, Any]] = []
    comments: list[dict[str, Any]] = []

    if uploads_playlist:
        pl_resp = (
            youtube.playlistItems()
            .list(part="contentDetails,snippet", playlistId=uploads_playlist, maxResults=max_videos)
            .execute()
        )
        record_quota_usage("playlistItems.list", units=1, uploads=0)
        video_ids = [
            item["contentDetails"]["videoId"]
            for item in pl_resp.get("items", [])
            if item.get("contentDetails", {}).get("videoId")
        ]

        if video_ids:
            vid_resp = (
                youtube.videos()
                .list(part="snippet,statistics,contentDetails,status", id=",".join(video_ids))
                .execute()
            )
            record_quota_usage("videos.list.stats", units=1, uploads=0)

            for v in vid_resp.get("items", []):
                stats = v.get("statistics", {})
                vid_id = v["id"]
                title = v.get("snippet", {}).get("title", "")
                recent_videos.append(
                    {
                        "video_id": vid_id,
                        "title": title,
                        "published_at": v.get("snippet", {}).get("publishedAt"),
                        "privacy_status": v.get("status", {}).get("privacyStatus"),
                        "duration": v.get("contentDetails", {}).get("duration"),
                        "views": int(stats.get("viewCount", 0)),
                        "likes": int(stats.get("likeCount", 0)),
                        "comments": int(stats.get("commentCount", 0)),
                        "shorts_url": f"https://youtube.com/shorts/{vid_id}",
                    }
                )

                # Fetch top-level comments for recent videos (capped)
                if len(comments) < max_comments and int(stats.get("commentCount", 0)) > 0:
                    try:
                        cm_resp = (
                            youtube.commentThreads()
                            .list(
                                part="snippet",
                                videoId=vid_id,
                                maxResults=min(5, max_comments - len(comments)),
                                order="relevance",
                                textFormat="plainText",
                            )
                            .execute()
                        )
                        record_quota_usage("commentThreads.list", units=1, uploads=0)
                        for thread in cm_resp.get("items", []):
                            top = thread.get("snippet", {}).get("topLevelComment", {})
                            snip = top.get("snippet", {})
                            comments.append(
                                {
                                    "comment_id": top.get("id", ""),
                                    "video_id": vid_id,
                                    "video_title": title,
                                    "author": snip.get("authorDisplayName", "Viewer"),
                                    "text": snip.get("textDisplay", ""),
                                    "like_count": int(snip.get("likeCount", 0)),
                                    "published_at": snip.get("publishedAt"),
                                    "draft_reply": "",
                                    "approval_status": "pending_manual_review",
                                }
                            )
                    except Exception as cm_err:
                        print(f"[analyst] Could not fetch comments for {vid_id}: {cm_err}")

    drafts = _draft_replies_with_gemini(cfg, comments)
    for c in comments:
        c["draft_reply"] = drafts.get(c["comment_id"], "")

    snapshot = {
        "captured_at": utc_now_iso(),
        "channel_id": cfg.channel_id,
        "channel_name": cfg.channel_name,
        "channel_handle": cfg.channel_handle,
        "channel_stats": {
            "subscribers": int(channel_stats.get("subscriberCount", 0)),
            "total_views": int(channel_stats.get("viewCount", 0)),
            "video_count": int(channel_stats.get("videoCount", 0)),
        },
        "recent_shorts": recent_videos,
        "comments_for_review": comments,
        "auto_reply_enabled": False,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_json(ANALYTICS_SNAPSHOT_PATH, snapshot)
    _sync_viewer_performance_to_lessons(snapshot)

    if run_dir:
        p = Path(run_dir)
        target_dir = p if p.is_absolute() or p.exists() else (OUTPUT_DIR / run_dir)
        if target_dir.exists():
            write_json(target_dir / "analytics_snapshot.json", snapshot)

    print(
        f"[analyst] Saved analytics snapshot: {len(recent_videos)} videos, "
        f"{len(comments)} comments drafted for manual approval -> {ANALYTICS_SNAPSHOT_PATH}"
    )
    return snapshot


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Fetch Shorts analytics and draft comment replies.")
    parser.add_argument("--run-id", type=str, default=None, help="Optional run ID to copy snapshot into.")
    parser.add_argument("--max-videos", type=int, default=10)
    parser.add_argument("--max-comments", type=int, default=20)
    args = parser.parse_args()
    run_studio_task(
        OUTPUT_DIR, collect_analytics_snapshot,
        max_videos=args.max_videos,
        max_comments=args.max_comments,
        run_dir=args.run_id,
    )
