"""Compare local studio state with a saved cloud snapshot without writing."""

import argparse
import json
from pathlib import Path

from agents.supabase_sync import (
    STUDIO_STATE_FILES, _state_hash, studio_reconciliation_action,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True,
                        help="JSON array of key, value and updated_at rows")
    args = parser.parse_args()
    rows = json.loads(args.snapshot.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        parser.error("Snapshot must contain a list of rows.")
    cloud = {row["key"]: row["value"] for row in rows}
    if len(cloud) != len(rows) or set(cloud) != set(STUDIO_STATE_FILES):
        parser.error("Snapshot must contain exactly one row per studio state key.")
    baseline_path = next(iter(STUDIO_STATE_FILES.values())).parent / "studio_sync_versions.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else {}
    actions = {}
    local = {}
    for key, path in STUDIO_STATE_FILES.items():
        local[key] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        actions[key] = studio_reconciliation_action(
            _state_hash(local[key]) if local[key] is not None else None,
            _state_hash(cloud[key]), baseline.get(key))
        print(f"{key}: {actions[key]}")
    for label, values in (("local", local), ("cloud", cloud)):
        arc = (values["story_arcs"] or {}).get("active_arc") or {}
        bible = values["series_bible"] or {}
        if not arc.get("arc_id") or arc.get("arc_id") != bible.get("arc_id"):
            print(f"{label}: story arc and bible IDs do not match")
            return 1
        print(f"{label} active arc: {arc.get('arc_id')}")
    if "conflict" in actions.values():
        print("Owner decision required. No files or cloud rows changed.")
        return 1
    print("Preview complete. No files or cloud rows changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
