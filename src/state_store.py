"""Atomic state persistence for resumable, conflict-safe runs."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.errors import StateConflict


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_STATE_PATH = ROOT_DIR / "state.json"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def stable_hash(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()


class StateStore:
    def __init__(self, path: Path = DEFAULT_STATE_PATH) -> None:
        self.path = Path(path)

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "runs": [], "used_topic_hashes": [], "used_script_hashes": []}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StateConflict(f"Cannot read state file: {self.path}") from exc
        if not isinstance(value, dict):
            raise StateConflict("state.json must contain an object")
        value.setdefault("version", 1)
        value.setdefault("runs", [])
        value.setdefault("used_topic_hashes", [])
        value.setdefault("used_script_hashes", [])
        return value

    def save(self, value: dict[str, Any], expected_digest: str | None = None) -> str:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        current = self.path.read_bytes() if self.path.exists() else b""
        current_digest = hashlib.sha256(current).hexdigest()
        if expected_digest is not None and current_digest != expected_digest:
            raise StateConflict("state.json changed since it was read")
        value["updated_at"] = utc_now_iso()
        payload = json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        fd, temporary = tempfile.mkstemp(prefix="state-", suffix=".json", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def record_run(self, run: dict[str, Any]) -> dict[str, Any]:
        state = self.load()
        state["runs"] = [item for item in state["runs"] if item.get("run_id") != run.get("run_id")]
        state["runs"].append(run)
        if run.get("topic_hash") and run["topic_hash"] not in state["used_topic_hashes"]:
            state["used_topic_hashes"].append(run["topic_hash"])
        if run.get("script_hash") and run["script_hash"] not in state["used_script_hashes"]:
            state["used_script_hashes"].append(run["script_hash"])
        self.save(state)
        return state

