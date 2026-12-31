"""Check local prerequisites without contacting services or printing values."""

import os
import shutil

from agents.config import load_channel_config


def main() -> int:
    cfg = load_channel_config()
    print(f"Config: {cfg.min_duration_sec}-{cfg.max_duration_sec}s, {cfg.takes_per_short} takes")
    for tool in ("ffmpeg", "ffprobe", "node"):
        print(f"{tool}: {'found' if shutil.which(tool) else 'missing'}")
    groups = {
        "Gemini": ("GEMINI_API_KEY",),
        "YouTube": ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"),
        "Supabase": ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"),
        "Dashboard Supabase": ("NEXT_PUBLIC_SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_ANON_KEY"),
        "GitHub dispatch": ("GITHUB_TOKEN", "GITHUB_OWNER", "GITHUB_REPO"),
    }
    for name, keys in groups.items():
        missing = [key for key in keys if not os.getenv(key, "").strip()]
        print(f"{name}: missing {', '.join(missing)}" if missing else f"{name}: configured")
    print("Configuration presence only. Next.js loads environment files from dashboard/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
