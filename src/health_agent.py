"""Local health report for providers and execution dependencies."""

import shutil


def health_report() -> dict[str, bool]:
    return {"ffmpeg": bool(shutil.which("ffmpeg")), "ffprobe": bool(shutil.which("ffprobe")), "node": bool(shutil.which("node"))}

