"""Local provider/resource accounting; never claims provider billing data."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from agents.config import OUTPUT_DIR
from agents.storage import write_json


USAGE_PATH = OUTPUT_DIR / "provider_usage.json"


def record_provider_event(provider: str, model: str, success: bool, started_at: float, estimated_cost_usd: float | None = None) -> dict[str, Any]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(USAGE_PATH.read_text(encoding="utf-8")) if USAGE_PATH.exists() else {"events": []}
    except (OSError, ValueError):
        data = {"events": []}
    event = {
        "provider": provider,
        "model": model,
        "success": bool(success),
        "duration_seconds": round(max(0.0, time.monotonic() - started_at), 3),
        "estimated_cost_usd": estimated_cost_usd,
        "cost_status": "reported" if estimated_cost_usd is not None else "unknown",
    }
    data.setdefault("events", []).append(event)
    write_json(USAGE_PATH, data)
    return event


def usage_summary(path: Path = USAGE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"requests": 0, "failures": 0, "estimated_cost_usd": None}
    data = json.loads(path.read_text(encoding="utf-8"))
    events = list(data.get("events", []))
    costs = [e["estimated_cost_usd"] for e in events if isinstance(e.get("estimated_cost_usd"), (int, float))]
    return {"requests": len(events), "failures": sum(not e.get("success", False) for e in events), "estimated_cost_usd": sum(costs) if costs else None}
