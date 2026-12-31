"""Structured telemetry logger for Ultron Shorts OS agents.

Writes events to `output/agent_logs.json` and optionally inserts into Supabase
table `agent_logs` when `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are set.
"""

from __future__ import annotations

import json
from typing import Any

import requests

from agents.config import AGENT_LOGS_PATH, OUTPUT_DIR, get_supabase_config, utc_now_iso
from agents.storage import JSON_LOCK, write_json

MAX_LOCAL_LOG_EVENTS = 500
_supabase_warned = False


def load_agent_logs(limit: int = 100) -> list[dict[str, Any]]:
    """Return the most recent local telemetry log entries."""
    if not AGENT_LOGS_PATH.exists():
        return []
    try:
        data = json.loads(AGENT_LOGS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data[-limit:]
        return list(data.get("events", []))[-limit:]
    except Exception:
        return []


def _push_supabase_log(event: dict[str, Any]) -> None:
    global _supabase_warned
    cfg = get_supabase_config()
    if not cfg:
        return
    url, service_key = cfg
    endpoint = f"{url}/rest/v1/agent_logs"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }
    payload = {
        "agent": event["agent"],
        "status": event["status"],
        "message": event["message"],
        "run_id": event.get("run_id"),
        "created_at": event["timestamp"],
    }
    try:
        resp = requests.post(endpoint, headers=headers, json=payload, timeout=8)
        if not resp.ok and not _supabase_warned:
            print(f"[telemetry] Warning: Supabase agent_logs insert failed ({resp.status_code}): {resp.text[:200]}")
            _supabase_warned = True
    except Exception as exc:
        if not _supabase_warned:
            print(f"[telemetry] Warning: Supabase agent_logs unreachable ({exc})")
            _supabase_warned = True


def emit_event(
    agent: str,
    status: str,
    message: str,
    run_id: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a structured (agent, status, message, run_id) event locally and optionally to Supabase."""
    event: dict[str, Any] = {
        "timestamp": utc_now_iso(),
        "agent": agent,
        "status": status,
        "message": message,
        "run_id": run_id,
    }
    if meta:
        event["meta"] = meta

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with JSON_LOCK:
        events = load_agent_logs(limit=MAX_LOCAL_LOG_EVENTS - 1)
        events.append(event)
        write_json(AGENT_LOGS_PATH, {"updated_at": event["timestamp"], "events": events})

    _push_supabase_log(event)
    return event
