"""Compare local and cloud studio state without modifying either side."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

from agents.config import OUTPUT_DIR, get_supabase_config
from agents.supabase_sync import STUDIO_STATE_FILES


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", action="store_true", help="Save a local cloud-state snapshot for reconciliation")
    args = parser.parse_args()
    config = get_supabase_config()
    if not config:
        print("Cloud configuration unavailable.")
        return 2
    url, key = config
    matched = True
    snapshot_dir = None
    if args.snapshot:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        snapshot_dir = OUTPUT_DIR / "phase0_baseline" / ("cloud-" + stamp)
        snapshot_dir.mkdir(parents=True, exist_ok=False)
        print("Local snapshot directory:", snapshot_dir)
    baseline_path = OUTPUT_DIR / "studio_sync_versions.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else {}
    for name, path in STUDIO_STATE_FILES.items():
        try:
            response = requests.get(
                url + "/rest/v1/studio_state",
                headers={"apikey": key, "Authorization": "Bearer " + key},
                params={"key": "eq." + name, "select": "value,updated_at", "limit": "1"},
                timeout=12,
            )
            if not response.ok:
                print(name, "cloud read failed", response.status_code)
                matched = False
                continue
            rows = response.json()
            local = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
            if not rows:
                print(name, "cloud row absent")
                matched = False
            else:
                remote = rows[0].get("value")
                if snapshot_dir:
                    (snapshot_dir / (name + ".json")).write_text(
                        json.dumps(rows[0], ensure_ascii=False, indent=2), encoding="utf-8")
                if local == remote:
                    print(name, "MATCH")
                else:
                    from agents.supabase_sync import _state_hash
                    previous = baseline.get(name)
                    local_unchanged = previous is not None and previous == _state_hash(local)
                    cloud_unchanged = previous is not None and previous == _state_hash(remote)
                    fields = sorted(k for k in set(local or {}) | set(remote or {})
                                    if (local or {}).get(k) != (remote or {}).get(k)) if isinstance(local, (dict, type(None))) and isinstance(remote, (dict, type(None))) else []
                    print(name, "DIFFERENT", "baseline=" + (
                        "local" if local_unchanged else "cloud" if cloud_unchanged else "unknown-or-both-changed"),
                        "fields=" + ",".join(fields))
                    matched = False
        except (requests.RequestException, OSError, ValueError, TypeError, KeyError) as exc:
            print(name, "comparison unavailable", type(exc).__name__)
            matched = False
    return 0 if matched else 1


if __name__ == "__main__":
    raise SystemExit(main())
