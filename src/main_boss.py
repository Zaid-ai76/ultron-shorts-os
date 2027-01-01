"""Upgraded supervisor that runs the proven studio agents behind new gates."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from agents.analyst_community import collect_analytics_snapshot
from agents.brain import BrainBrief, select_brief
from agents.config import OUTPUT_DIR, get_supabase_config, load_channel_config
from agents.coordination import run_studio_task, studio_run_lock
from agents.creator import create_shorts_run
from agents.judge import judge_run
from agents.publisher import publish_run
from agents.scout import run_scout
from agents.supabase_sync import sync_run_to_supabase, sync_studio_state_down, sync_studio_state_up
from agents.telemetry import emit_event

from src.niche_loader import load_niche
from src.copyright_guard import validate_artifact
from src.auth_guard import check_youtube_credentials
from src.state_store import StateStore, stable_hash, utc_now_iso
from src.quality.video_qa import check_video
from src.run_recovery import restore_run


STAGE_ORDER = {
    "initialized": 0,
    "researched": 1,
    "scripted": 2,
    "rendered": 3,
    "quality_checked": 4,
    "gated": 5,
    "uploaded": 6,
    "analytics": 7,
    "completed": 8,
}


def _record(store: StateStore, run_id: str, **updates: Any) -> None:
    state = store.load()
    runs = [item for item in state.get("runs", []) if item.get("run_id") != run_id]
    previous = next((item for item in state.get("runs", []) if item.get("run_id") == run_id), {})
    record = {**previous, "run_id": run_id, **updates, "updated_at": utc_now_iso()}
    runs.append(record)
    state["runs"] = runs
    if record.get("topic_hash") and record["topic_hash"] not in state["used_topic_hashes"]:
        state["used_topic_hashes"].append(record["topic_hash"])
    if record.get("script_hash") and record["script_hash"] not in state["used_script_hashes"]:
        state["used_script_hashes"].append(record["script_hash"])
    store.save(state)


def _run_record(store: StateStore, run_id: str | None) -> dict[str, Any]:
    if not run_id:
        return {}
    return next((item for item in store.load().get("runs", []) if item.get("run_id") == run_id), {})


def _stage_at_least(record: dict[str, Any], stage: str) -> bool:
    current = record.get("stage")
    status = record.get("status")
    if current == "failed":
        current = record.get("last_stage")
        status = record.get("last_status")
    if current == "completed" and status == "dry_run":
        current = "gated"
    return STAGE_ORDER.get(str(current), -1) >= STAGE_ORDER[stage]


class SyncFailure(RuntimeError):
    """Production succeeded but shared state still needs synchronization."""


def sync_completed_run(store: StateStore, run_id: str) -> None:
    """Retry shared-state writes without rendering or publishing."""
    if not get_supabase_config():
        _record(store, run_id, sync_status="not_configured")
        return
    _record(store, run_id, sync_status="pending", sync_error=None)
    try:
        run_ok = sync_run_to_supabase(run_id, upload_media=True, checkpoint=_run_record(store, run_id))
        studio_results = sync_studio_state_up()
        failed = [key for key, ok in studio_results.items() if not ok]
        if not run_ok or failed:
            raise SyncFailure("Cloud sync failed: " + ", ".join(
                (["run"] if not run_ok else []) + failed))
    except Exception as exc:
        _record(store, run_id, sync_status="failed", sync_error=str(exc))
        if isinstance(exc, SyncFailure):
            raise
        raise SyncFailure("Cloud sync failed: " + str(exc)) from exc
    _record(store, run_id, sync_status="synced", sync_error=None)


def _upload_evidence(record: dict[str, Any], run_dir: Path) -> dict[str, Any]:
    if record.get("youtube_video_id"):
        return {"video_id": record["youtube_video_id"], "privacy_status": record.get("upload_status", "private")}
    result_path = run_dir / "publish_result.json"
    if result_path.exists():
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if not result.get("video_id"):
            raise RuntimeError("Existing publish result has no video ID; reconcile before retrying.")
        return result
    return {}


def run_once(mode: str, topic: str | None = None, run_id: str | None = None, niche: str = "default") -> int:
    profile = load_niche(niche)
    cfg = load_channel_config()
    store = StateStore()
    sync_studio_state_down()
    effective_run_id = run_id
    existing = _run_record(store, run_id)
    try:
        if run_id and _stage_at_least(existing, "rendered") and not (OUTPUT_DIR / run_id / "run_meta.json").exists():
            existing = restore_run(run_id, OUTPUT_DIR, store)
        if mode == "run-once":
            auth = check_youtube_credentials()
            if not auth["passed"]:
                raise RuntimeError("YouTube credentials missing: " + ", ".join(auth["missing"]))
        if not _stage_at_least(existing, "researched") and not topic:
            candidates = run_scout(cfg=cfg, run_id=run_id)
            if isinstance(candidates, dict):
                topic = candidates.get("topic") or candidates.get("title")
        if effective_run_id and not _stage_at_least(existing, "researched"):
            _record(store, effective_run_id, niche=profile["name"], stage="researched", topic=topic, status="running")
        if _stage_at_least(existing, "scripted") and existing.get("brief"):
            brief = BrainBrief.model_validate(existing["brief"])
        else:
            brief = select_brief(topic=topic, cfg=cfg, run_id=run_id)
        effective_run_id = effective_run_id or getattr(brief, "run_id", None)
        brief_data = brief.model_dump()
        if effective_run_id and not _stage_at_least(existing, "scripted"):
            _record(store, effective_run_id, niche=profile["name"], stage="scripted", topic=brief.topic, brief=brief_data, status="running")
        run_dir = OUTPUT_DIR / str(effective_run_id) if effective_run_id else None
        if _stage_at_least(existing, "rendered") and run_dir and (run_dir / "run_meta.json").exists():
            run_meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
        else:
            run_meta = create_shorts_run(topic=brief.topic, run_id=effective_run_id, cfg=cfg, brief=brief_data)
            effective_run_id = run_meta["run_id"]
            _record(store, effective_run_id, niche=profile["name"], stage="rendered", topic=brief.topic, brief=brief_data, status="running")
        topic_hash = stable_hash(str(brief.topic))
        script_hash = stable_hash(f"{brief.topic}|{getattr(brief, 'angle', '')}|{getattr(brief, 'format_mode', '')}")
        prior_script_hashes = list(store.load().get("used_script_hashes", []))
        if existing.get("script_hash") == script_hash:
            other_owners = any(
                item.get("run_id") != effective_run_id and item.get("script_hash") == script_hash
                for item in store.load().get("runs", [])
            )
            if not other_owners:
                prior_script_hashes = [value for value in prior_script_hashes if value != script_hash]
        _record(store, effective_run_id, topic_hash=topic_hash, script_hash=script_hash)
        decision_path = OUTPUT_DIR / effective_run_id / "decision.json"
        if _stage_at_least(existing, "quality_checked") and decision_path.exists():
            decision = json.loads(decision_path.read_text(encoding="utf-8"))
        else:
            decision = judge_run(run_dir=effective_run_id)
            _record(store, effective_run_id, stage="quality_checked", winner=decision.get("winner"), winner_score=decision.get("winner_score"))
        winner_name = decision.get("winner_file") or decision.get("winner")
        if not winner_name:
            raise RuntimeError("No winning video was selected.")
        if winner_name:
            video_report = check_video(
                OUTPUT_DIR / effective_run_id / str(winner_name),
                minimum_seconds=cfg.min_duration_sec,
                maximum_seconds=cfg.max_duration_sec,
                expected_dimensions=cfg.parse_resolution(),
            )
            if not video_report["passed"]:
                raise RuntimeError("Video QA failed: " + ", ".join(video_report["issues"]))
        if not _stage_at_least(existing, "gated"):
            gate = validate_artifact(
                duration_seconds=float(decision.get("winner_duration_sec") or 0),
                width=cfg.parse_resolution()[0],
                height=cfg.parse_resolution()[1],
                license_records=[{"license": "procedural_local_or_creator_generated"}],
                script_hash=script_hash,
                used_script_hashes=prior_script_hashes,
                music_path=None,
                music_root=Path("music"),
            )
            if not gate["passed"]:
                raise RuntimeError("Copyright/quality gate failed: " + ", ".join(gate["issues"]))
            _record(store, effective_run_id, stage="gated")
        upload = _upload_evidence(existing, OUTPUT_DIR / effective_run_id)
        newly_uploaded = False
        if mode == "run-once" and not upload:
            if _stage_at_least(existing, "uploaded"):
                raise RuntimeError("Previous upload has no video ID; reconcile before retrying.")
            upload = publish_run(run_dir=effective_run_id, publish_live=False, cfg=cfg, force_private=True)
            if not upload.get("video_id"):
                raise RuntimeError("Upload returned no video ID; reconcile before retrying.")
            newly_uploaded = True
        if mode == "run-once":
            _record(store, effective_run_id, stage="uploaded", status=upload.get("privacy_status") or "uploaded",
                    upload_status=upload.get("privacy_status"), youtube_video_id=upload["video_id"])
            if newly_uploaded:
                sync_completed_run(store, effective_run_id)
        analytics_done = bool(existing.get("analytics_complete")) or (
            existing.get("stage") == "completed" and existing.get("status") == "private_complete"
            and bool(existing.get("youtube_video_id")))
        if mode == "run-once" and not analytics_done:
            collect_analytics_snapshot(run_dir=effective_run_id, cfg=cfg)
            _record(store, effective_run_id, stage="analytics", analytics_complete=True)
        if mode == "dry-run" and not upload:
            _record(store, effective_run_id, stage="completed", status="dry_run")
        elif mode == "run-once":
            _record(store, effective_run_id, stage="completed",
                    status="public_complete" if upload.get("privacy_status") == "public" else "private_complete")
        if mode != "dry-run":
            sync_completed_run(store, effective_run_id)
        emit_event("main_boss", "completed", f"Completed {mode} run", run_id=effective_run_id)
        return 0
    except SyncFailure:
        emit_event("main_boss", "error", "Cloud sync pending retry", run_id=effective_run_id)
        raise
    except Exception as exc:
        if effective_run_id:
            prior = _run_record(store, effective_run_id)
            last_stage = prior.get("last_stage") if prior.get("stage") == "failed" else prior.get("stage")
            last_status = prior.get("last_status") if prior.get("stage") == "failed" else prior.get("status")
            _record(store, effective_run_id, stage="failed", last_stage=last_stage,
                    last_status=last_status, status="failed", errors=[str(exc)])
        emit_event("main_boss", "error", str(exc), run_id=effective_run_id)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Ultron Shorts OS upgraded supervisor")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--run-once", action="store_true")
    modes.add_argument("--analyze", action="store_true")
    modes.add_argument("--publish-live", action="store_true")
    modes.add_argument("--sync-only", action="store_true")
    modes.add_argument("--restore-run", action="store_true")
    parser.add_argument("--topic")
    parser.add_argument("--run-id")
    parser.add_argument("--niche", default="default")
    args = parser.parse_args()
    if args.restore_run:
        if not args.run_id:
            parser.error("--restore-run requires --run-id")
        restore_run(args.run_id, OUTPUT_DIR, StateStore())
        return 0
    if args.sync_only:
        if not args.run_id:
            parser.error("--sync-only requires --run-id")
        store = StateStore()
        if not get_supabase_config():
            raise RuntimeError("Cloud sync is not configured.")
        sync_studio_state_down()
        if not _run_record(store, args.run_id) or not (OUTPUT_DIR / args.run_id / "run_meta.json").exists():
            restore_run(args.run_id, OUTPUT_DIR, store)
        sync_completed_run(store, args.run_id)
        return 0
    if args.analyze:
        cfg = load_channel_config()
        collect_analytics_snapshot(run_dir=args.run_id, cfg=cfg)
        return 0
    if args.publish_live:
        auth = check_youtube_credentials()
        if not auth["passed"]:
            raise RuntimeError("YouTube credentials missing: " + ", ".join(auth["missing"]))
        result = publish_run(run_dir=args.run_id, publish_live=True, cfg=load_channel_config(), force_private=False)
        emit_event("main_boss", "completed", "Published approved run publicly", run_id=args.run_id)
        return 0 if result else 1
    mode = "run-once" if args.run_once else "dry-run"
    return run_once(mode=mode, topic=args.topic, run_id=args.run_id, niche=args.niche)


if __name__ == "__main__":
    if "-h" in sys.argv or "--help" in sys.argv:
        raise SystemExit(main())
    if "--restore-run" in sys.argv:
        with studio_run_lock(OUTPUT_DIR):
            raise SystemExit(main())
    raise SystemExit(run_studio_task(OUTPUT_DIR, main))

