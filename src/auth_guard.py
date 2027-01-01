"""Preflight YouTube authentication without uploading anything."""

import os


def check_youtube_credentials() -> dict[str, object]:
    names = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
    missing = [name for name in names if not os.getenv(name, "").strip()]
    return {"passed": not missing, "missing": missing}

