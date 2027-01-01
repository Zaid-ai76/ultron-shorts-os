"""Collect optional analytics and refresh weekly lessons under the studio lock."""

import argparse
import sys

from agents.analyst_community import collect_analytics_snapshot
from agents.brain import refresh_lessons_from_history
from agents.config import OUTPUT_DIR, load_channel_config
from agents.coordination import run_studio_task
from agents.supabase_sync import sync_studio_state_down, sync_studio_state_up


def reflect():
    return refresh_lessons_from_history()


def run_reflection(*, analyze: bool = False) -> int:
    sync_studio_state_down()
    if analyze:
        collect_analytics_snapshot(cfg=load_channel_config())
    reflect()
    results = sync_studio_state_up()
    failed = [key for key, ok in results.items() if not ok]
    if failed:
        raise RuntimeError("Reflection sync failed: " + ", ".join(failed))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh weekly creative lessons")
    parser.add_argument("--analyze", action="store_true", help="Collect channel analytics before reflection")
    args = parser.parse_args()
    return run_studio_task(OUTPUT_DIR, run_reflection, analyze=args.analyze)


if __name__ == "__main__":
    if "-h" in sys.argv or "--help" in sys.argv:
        raise SystemExit(main())
    raise SystemExit(main())

