"""Ultron Shorts OS CLI entry point (strictly YouTube Shorts only)."""

from __future__ import annotations

import argparse
import sys

from agents.analyst_community import collect_analytics_snapshot
from agents.brain import select_brief
from agents.config import load_channel_config
from agents.creator import create_shorts_run
from agents.judge import judge_run
from agents.publisher import publish_run
from agents.scout import run_scout
from agents.supabase_sync import (
    sync_quota_snapshot,
    sync_run_to_supabase,
    sync_studio_state_down,
    sync_studio_state_up,
)
from agents.telemetry import emit_event


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="ultron-shorts-os",
        description="Automated YouTube Shorts studio for CLIPS OF STORY (@STORYMASTERZAID).",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Scout/Brain pick brief, generate 3 takes, and judge the winner (no upload).",
    )
    mode.add_argument(
        "--run-once",
        action="store_true",
        help="Scout/Brain pick brief, generate 3 takes, judge the winner, and upload best_take.mp4 as private.",
    )
    mode.add_argument(
        "--publish-live",
        action="store_true",
        help="Publish an already-reviewed run's best_take.mp4 publicly.",
    )
    mode.add_argument(
        "--analyze",
        action="store_true",
        help="Fetch recent Shorts stats/comments and draft replies for manual approval.",
    )

    parser.add_argument("--topic", type=str, default=None, help="Optional topic for the Short.")
    parser.add_argument("--run-id", type=str, default=None, help="Target run ID under output/.")
    args = parser.parse_args()

    try:
        cfg = load_channel_config()
        sync_studio_state_down()

        if args.dry_run:
            if not args.topic:
                run_scout(cfg=cfg, run_id=args.run_id)
            brief = select_brief(topic=args.topic, cfg=cfg, run_id=args.run_id)
            run_meta = create_shorts_run(
                topic=brief.topic,
                run_id=args.run_id,
                cfg=cfg,
                brief=brief.model_dump(),
            )
            decision = judge_run(run_dir=run_meta["run_id"])
            sync_run_to_supabase(run_meta["run_id"], upload_media=True)
            sync_studio_state_up()
            sync_quota_snapshot()
            print(
                f"\n[DONE] Dry run complete: {run_meta['run_id']} | "
                f"Winner: {decision['winner']} ({decision['winner_score']}/100)"
            )
            return 0

        if args.run_once:
            if not args.topic:
                run_scout(cfg=cfg, run_id=args.run_id)
            brief = select_brief(topic=args.topic, cfg=cfg, run_id=args.run_id)
            run_meta = create_shorts_run(
                topic=brief.topic,
                run_id=args.run_id,
                cfg=cfg,
                brief=brief.model_dump(),
            )
            decision = judge_run(run_dir=run_meta["run_id"])
            result = publish_run(run_dir=run_meta["run_id"], publish_live=False, cfg=cfg)
            sync_run_to_supabase(run_meta["run_id"], upload_media=True)
            sync_studio_state_up()
            sync_quota_snapshot()
            print(
                f"\n[DONE] Run complete: {run_meta['run_id']} | "
                f"Winner: {decision['winner']} | "
                f"Uploaded ({result['privacy_status']}): {result['shorts_url']}"
            )
            return 0

        if args.publish_live:
            result = publish_run(run_dir=args.run_id, publish_live=True, cfg=cfg)
            sync_run_to_supabase(result["run_id"], upload_media=False)
            sync_quota_snapshot()
            print(
                f"\n[DONE] Published live: {result['run_id']} -> {result['shorts_url']}"
            )
            return 0

        if args.analyze:
            emit_event("analyst", "started", f"Collecting analytics for {cfg.channel_handle}", run_id=args.run_id)
            collect_analytics_snapshot(run_dir=args.run_id, cfg=cfg)
            sync_studio_state_up()
            sync_quota_snapshot()
            emit_event("analyst", "completed", "Saved analytics_snapshot.json", run_id=args.run_id)
            return 0

    except Exception as exc:
        emit_event("cli", "error", str(exc), run_id=args.run_id)
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
