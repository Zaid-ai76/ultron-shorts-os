"""Shared configuration, environment checks, YouTube OAuth, and quota logging."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator

from agents.storage import JSON_LOCK, write_json

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "channel_config.json"
STORY_BIBLE_PATH = ROOT_DIR / "story_bible.json"
OUTPUT_DIR = ROOT_DIR / "output"
CACHE_DIR = OUTPUT_DIR / "_cache"
QUOTA_LOG_PATH = OUTPUT_DIR / "quota_log.json"
ANALYTICS_SNAPSHOT_PATH = OUTPUT_DIR / "analytics_snapshot.json"
AGENT_LOGS_PATH = OUTPUT_DIR / "agent_logs.json"
TRENDS_PATH = OUTPUT_DIR / "trends.json"
LESSONS_LEARNED_PATH = OUTPUT_DIR / "lessons_learned.json"
STORY_ARCS_PATH = OUTPUT_DIR / "story_arcs.json"
SERIES_BIBLE_PATH = OUTPUT_DIR / "series_bible.json"

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_PROVIDER_TIMEOUT_SECONDS = 45
DEFAULT_CHANNEL_ID = "UCn2_fCacaM4v8gK5wHChBQQ"
DAILY_YOUTUBE_QUOTA_LIMIT = 10_000

# Hard ban: never copy, adapt, or paraphrase the reference video's schoolboy attendance plot.
FORBIDDEN_MOTIFS: tuple[str, ...] = (
    "low attendance",
    "attendance mystery",
    "schoolboy attendance",
    "absent student attendance",
    "attendance register",
    "missing attendance",
    "fake attendance",
    "attendance scam",
    "attendance trick",
)


def is_forbidden_motif(text: str) -> str | None:
    """Return the matched forbidden motif phrase if text copies a banned premise, else None."""
    low = (text or "").lower()
    for motif in FORBIDDEN_MOTIFS:
        if motif in low:
            return motif
    # Also catch combined 'school' + 'attendance' paraphrases
    if ("attendance" in low) and any(k in low for k in ("schoolboy", "student", "classroom", "teacher", "roll call")):
        return "schoolboy_attendance_paraphrase"
    return None

T = TypeVar("T")

load_dotenv(ROOT_DIR / ".env")


class ContentPillar(BaseModel):
    id: str
    weight: float = Field(gt=0, le=1.0)


class ChannelConfig(BaseModel):
    """Strictly typed YouTube Shorts channel configuration."""

    mode: str = "youtube_shorts_only"
    channel_name: str
    channel_handle: str
    channel_id: str
    niche: str = "storytelling_and_clips"
    audience_profile: str = "universal_all_ages_family_safe"
    production_profile: str = "balanced"
    animation_style: str = "mixed"
    primary_language: str = "hi"
    max_estimated_cost_per_run_usd: float = Field(default=0.0, ge=0)
    content_pillars: list[ContentPillar] = Field(default_factory=list)
    takes_per_short: int = Field(default=3, ge=1, le=3)
    auto_publish: bool = False
    default_privacy: str = "private"
    aspect_ratio: str = "1080x1920"
    min_duration_sec: int = Field(default=55, ge=10, le=60)
    max_duration_sec: int = Field(default=60, ge=30, le=60)
    allow_trading: bool = False
    allow_calls: bool = False
    allow_calendar: bool = False

    @model_validator(mode="after")
    def validate_production_profile(self) -> ChannelConfig:
        if self.production_profile.lower() not in {"fast", "balanced", "high_quality"}:
            raise ValueError("production_profile must be fast, balanced, or high_quality")
        if self.animation_style.lower() not in {"mixed", "2d", "cinematic_cartoon", "motion_graphics"}:
            raise ValueError("animation_style must be mixed, 2d, cinematic_cartoon, or motion_graphics")
        if self.primary_language.lower() not in {"hi", "hindi", "hinglish"}:
            raise ValueError("primary_language must be hi, hindi, or hinglish")
        return self

    @model_validator(mode="after")
    def validate_duration_window(self) -> ChannelConfig:
        if self.min_duration_sec > self.max_duration_sec:
            raise ValueError("min_duration_sec must not exceed max_duration_sec")
        return self

    def parse_resolution(self) -> tuple[int, int]:
        parts = self.aspect_ratio.lower().split("x")
        if len(parts) != 2:
            raise ValueError(f"Invalid aspect_ratio '{self.aspect_ratio}'. Expected WxH (e.g., 1080x1920).")
        return int(parts[0]), int(parts[1])

    def duration_in_window(self, seconds: float) -> bool:
        return self.min_duration_sec <= seconds <= self.max_duration_sec


def load_channel_config(path: Path = CONFIG_PATH) -> ChannelConfig:
    """Load and validate channel_config.json, enforcing Shorts-only mode."""
    if not path.exists():
        raise FileNotFoundError(
            f"Missing channel config at {path}. Expected channel_config.json in repo root."
        )
    raw = json.loads(path.read_text(encoding="utf-8"))
    # Deployment environments may override profile settings without editing
    # the repository config; secrets are never read into this model.
    for key, env_name in (
        ("production_profile", "PRODUCTION_PROFILE"),
        ("animation_style", "ANIMATION_STYLE"),
        ("primary_language", "PRIMARY_LANGUAGE"),
    ):
        if os.getenv(env_name, "").strip():
            raw[key] = os.getenv(env_name).strip()
    if os.getenv("MAX_ESTIMATED_COST_PER_RUN_USD", "").strip():
        raw["max_estimated_cost_per_run_usd"] = float(os.getenv("MAX_ESTIMATED_COST_PER_RUN_USD"))
    cfg = ChannelConfig.model_validate(raw)
    if cfg.mode != "youtube_shorts_only":
        raise ValueError(f"Unsupported mode '{cfg.mode}'. Only 'youtube_shorts_only' is allowed.")
    if cfg.allow_trading or cfg.allow_calls or cfg.allow_calendar:
        raise ValueError("Trading, phone calls, and calendar are strictly disabled in ultron-shorts-os.")
    return cfg


def require_ffmpeg() -> str:
    """Verify ffmpeg is available on PATH and return its executable path."""
    ffmpeg_path = shutil.which("ffmpeg")
    if not ffmpeg_path:
        raise RuntimeError(
            "ffmpeg is not installed or not on PATH. "
            "Install it (e.g., `winget install Gyan.FFmpeg` on Windows, "
            "`brew install ffmpeg` on macOS, or `sudo apt-get install -y ffmpeg` on Ubuntu)."
        )
    return ffmpeg_path


def require_ffprobe() -> str | None:
    """Return ffprobe executable path if available."""
    return shutil.which("ffprobe")


def require_env(name: str, hint: str = "") -> str:
    """Fetch a required environment variable with a clear error message if missing."""
    value = os.getenv(name, "").strip()
    if not value:
        extra = f" {hint}" if hint else ""
        raise RuntimeError(f"Missing required environment variable `{name}` in .env or environment.{extra}")
    return value


def get_provider_timeout_seconds() -> float:
    """Return the shared provider timeout without allowing an unsafe value."""
    raw = os.getenv("PROVIDER_TIMEOUT_SECONDS", str(DEFAULT_PROVIDER_TIMEOUT_SECONDS)).strip()
    try:
        value = float(raw)
    except ValueError:
        value = float(DEFAULT_PROVIDER_TIMEOUT_SECONDS)
    return min(max(value, 5.0), 120.0)


def get_tts_voice() -> str:
    return os.getenv("TTS_VOICE", "en-US-AriaNeural").strip() or "en-US-AriaNeural"


def redact_secrets(message: object) -> str:
    """Remove configured credential values from diagnostic text."""
    text = str(message)
    secret_names = (
        "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY",
        "FREELLMAPI_API_KEY", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN",
        "SUPABASE_SERVICE_ROLE_KEY", "GITHUB_TOKEN", "DASHBOARD_API_TOKEN",
    )
    for name in secret_names:
        value = os.getenv(name, "").strip()
        if value:
            text = text.replace(value, "[REDACTED]")
    return re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", text)


def get_gemini_client() -> Any:
    """Create a Google GenAI client using GEMINI_API_KEY."""
    api_key = require_env(
        "GEMINI_API_KEY",
        "Get a key from Google AI Studio and add GEMINI_API_KEY=... to your .env file.",
    )
    from google import genai

    timeout_ms = int(get_provider_timeout_seconds() * 1000)
    try:
        return genai.Client(api_key=api_key, http_options={"timeout": timeout_ms})
    except TypeError:
        # Keep compatibility with older google-genai versions while retaining
        # the bounded timeout on versions that support http_options.
        return genai.Client(api_key=api_key)


def get_gemini_model() -> str:
    """Return configured Gemini model, defaulting to yt-shorts-studio convention."""
    return os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL


def is_retryable_gemini_error(exc: Exception) -> bool:
    """Return True for transient Gemini 429/503/rate-limit/unavailable errors."""
    msg = str(exc).upper()
    tokens = ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE", "DEADLINE_EXCEEDED", "RATE LIMIT", "OVERLOADED", "TIMEOUT")
    return any(tok in msg for tok in tokens)


def call_with_retry(
    fn: Callable[[], T],
    label: str = "operation",
    max_attempts: int = 3,
    base_delay: float = 1.5,
    retryable: Callable[[Exception], bool] | None = None,
) -> T:
    """Run a callable with bounded exponential backoff (default 3 tries)."""
    last_exc: Exception | None = None
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            should_retry = retryable(exc) if retryable else True
            if attempt >= max_attempts or not should_retry:
                raise
            delay = round(base_delay * (2 ** (attempt - 1)), 2)
            print(f"[retry] {label} failed (attempt {attempt}/{max_attempts}): {redact_secrets(exc)} -> retrying in {delay}s")
            time.sleep(delay)
    raise last_exc if last_exc else RuntimeError(f"{label} failed without exception")


def gemini_generate_content(prompt: str, model: str | None = None) -> str:
    """Call Gemini generate_content with bounded 3-attempt retry/backoff on 429/503 errors.
    Supports optional FREELLMAPI_BASE_URL and FREELLMAPI_API_KEY override routing to OpenAI-compatible endpoints.
    """
    base_url = os.getenv("FREELLMAPI_BASE_URL", "").strip().rstrip("/")
    api_key = os.getenv("FREELLMAPI_API_KEY", "").strip()

    if base_url and api_key:
        import urllib.request
        import json as json_mod

        target_model = model or os.getenv("FREELLMAPI_MODEL", "").strip() or os.getenv("GEMINI_MODEL", "").strip() or "auto"
        endpoint = f"{base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        payload = {
            "model": target_model,
            "messages": [{"role": "user", "content": prompt}],
        }
        data = json_mod.dumps(payload).encode("utf-8")

        def _call_freellm() -> str:
            req = urllib.request.Request(endpoint, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60) as resp:
                resp_data = json_mod.loads(resp.read().decode("utf-8"))
            # Parse OpenAI-compatible response format
            choices = resp_data.get("choices", [])
            if not choices:
                raise RuntimeError(f"FreeLLMAPI endpoint '{endpoint}' returned no choices.")
            message = choices[0].get("message", {})
            raw_text = message.get("content", "") or ""
            if not raw_text.strip():
                raise RuntimeError(f"FreeLLMAPI model '{target_model}' returned an empty response.")
            return raw_text

        return call_with_retry(
            _call_freellm,
            label=f"freellmapi:{target_model}",
            max_attempts=3,
            base_delay=2.0,
            retryable=is_retryable_gemini_error,
        )

    client = get_gemini_client()
    target_model = model or get_gemini_model()

    def _call() -> str:
        response = client.models.generate_content(model=target_model, contents=prompt)
        raw_text = getattr(response, "text", "") or ""
        if not raw_text.strip():
            raise RuntimeError(f"Gemini model '{target_model}' returned an empty response.")
        return raw_text

    return call_with_retry(
        _call,
        label=f"gemini:{target_model}",
        max_attempts=3,
        base_delay=2.0,
        retryable=is_retryable_gemini_error,
    )


def get_supabase_config() -> tuple[str, str] | None:
    """Return (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY) stripped of whitespace & trailing slashes."""
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if url and key:
        return url, key
    return None


def get_visual_mode() -> str:
    """Return visual mode, defaulting to 'animated_story' (no stock-video keys required)."""
    mode = os.getenv("VISUAL_MODE", "animated_story").strip().lower()
    return mode if mode in {"animated_story", "stock"} else "animated_story"


def load_story_bible(path: Path = STORY_BIBLE_PATH) -> dict[str, Any]:
    """Load story_bible.json for recurring 2D cartoon characters, palette, and caption rules."""
    if not path.exists():
        raise FileNotFoundError(
            f"Missing story bible at {path}. Expected story_bible.json in repo root."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def load_story_arcs(path: Path = STORY_ARCS_PATH) -> dict[str, Any]:
    """Load output/story_arcs.json managing active 10-part saga & completed arcs."""
    defaults: dict[str, Any] = {
        "updated_at": utc_now_iso(),
        "active_arc": None,
        "completed_arcs": [],
    }
    if not path.exists():
        return defaults
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            return defaults
        loaded.setdefault("active_arc", None)
        loaded.setdefault("completed_arcs", [])
        return loaded
    except Exception:
        return defaults


def save_story_arcs(data: dict[str, Any], path: Path = STORY_ARCS_PATH) -> dict[str, Any]:
    """Persist output/story_arcs.json cleanly."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = utc_now_iso()
    write_json(path, data)
    return data


def load_series_bible(path: Path = SERIES_BIBLE_PATH) -> dict[str, Any] | None:
    """Load locked output/series_bible.json for the active 10-part series, if present."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_series_bible(data: dict[str, Any], path: Path = SERIES_BIBLE_PATH) -> dict[str, Any]:
    """Persist locked output/series_bible.json cleanly."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = utc_now_iso()
    write_json(path, data)
    return data


def build_youtube_service() -> Any:
    """Build an authenticated YouTube Data API v3 client using OAuth refresh token."""
    client_id = require_env("YOUTUBE_CLIENT_ID", "Set your Google OAuth Desktop client ID.")
    client_secret = require_env("YOUTUBE_CLIENT_SECRET", "Set your Google OAuth Desktop client secret.")
    refresh_token = require_env(
        "YOUTUBE_REFRESH_TOKEN",
        "Run your OAuth refresh-token flow for the channel owner account and set YOUTUBE_REFRESH_TOKEN.",
    )

    import requests
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    token_uri = "https://oauth2.googleapis.com/token"
    resp = requests.post(
        token_uri,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    try:
        token_data = resp.json()
    except Exception:
        token_data = {}

    if not resp.ok or "access_token" not in token_data:
        err_detail = token_data or resp.text
        raise RuntimeError(f"YouTube OAuth token refresh failed ({resp.status_code}): {err_detail}")

    granted_scope = token_data.get("scope", "")
    print(f"[oauth] Refreshed YouTube access token. Granted scope: {granted_scope!r}")

    # Pass scopes=None so Credentials uses the refresh token's originally granted scopes.
    creds = Credentials(
        token=token_data["access_token"],
        refresh_token=refresh_token,
        token_uri=token_uri,
        client_id=client_id,
        client_secret=client_secret,
        scopes=None,
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def generate_run_id() -> str:
    return datetime.now(timezone.utc).strftime("run_%Y%m%d_%H%M%S")


def load_quota_log() -> dict[str, Any]:
    """Load daily YouTube API quota log."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if not QUOTA_LOG_PATH.exists():
        return {"daily_limit": DAILY_YOUTUBE_QUOTA_LIMIT, "days": {}}
    try:
        return json.loads(QUOTA_LOG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"daily_limit": DAILY_YOUTUBE_QUOTA_LIMIT, "days": {}}


def record_quota_usage(
    action: str,
    units: int,
    uploads: int = 0,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Append an API usage event to output/quota_log.json."""
    with JSON_LOCK:
        return _record_quota_usage(action, units, uploads, run_id)


def _record_quota_usage(action: str, units: int, uploads: int, run_id: str | None) -> dict[str, Any]:
    log = load_quota_log()
    day = today_utc()
    days = log.setdefault("days", {})
    entry = days.setdefault(
        day,
        {"units_used": 0, "uploads": 0, "events": []},
    )
    entry["units_used"] = int(entry.get("units_used", 0)) + units
    entry["uploads"] = int(entry.get("uploads", 0)) + uploads
    entry.setdefault("events", []).append(
        {
            "timestamp": utc_now_iso(),
            "action": action,
            "units": units,
            "uploads": uploads,
            "run_id": run_id,
        }
    )
    log["daily_limit"] = DAILY_YOUTUBE_QUOTA_LIMIT
    log["updated_at"] = utc_now_iso()
    write_json(QUOTA_LOG_PATH, log)
    return log


def get_latest_run_dir() -> Path | None:
    """Return the most recently created run_<timestamp> directory under output/."""
    if not OUTPUT_DIR.exists():
        return None
    runs = sorted(
        [p for p in OUTPUT_DIR.iterdir() if p.is_dir() and p.name.startswith("run_")],
        key=lambda p: p.name,
        reverse=True,
    )
    return runs[0] if runs else None


def strip_json_fences(text: str) -> str:
    """Strip markdown ```json ... ``` fences from LLM output."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned
