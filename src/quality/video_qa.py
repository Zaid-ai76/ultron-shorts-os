"""Video artifact validation for duration, portrait composition, and audio."""

import json
import shutil
import subprocess
import re
from pathlib import Path
from typing import Any

from src.quality.audio_qa import check_audio


def _filter_report(path: Path, video_filter: str) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return ""
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path), "-vf", video_filter, "-an", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    return (proc.stderr or "") + (proc.stdout or "")


def detect_black_frames(path: Path, *, minimum_seconds: float = 1.0, pixel_threshold: float = 0.10) -> dict[str, Any]:
    report = _filter_report(path, f"blackdetect=d={minimum_seconds}:pix_th={pixel_threshold}")
    durations = [float(value) for value in re.findall(r"black_duration:([0-9.]+)", report)]
    return {"passed": not any(value >= minimum_seconds for value in durations), "durations": durations, "threshold_seconds": minimum_seconds}


def detect_frozen_frames(path: Path, *, minimum_seconds: float = 1.5) -> dict[str, Any]:
    report = _filter_report(path, f"freezedetect=n=-60dB:d={minimum_seconds}")
    durations = [float(value) for value in re.findall(r"freeze_duration:\s*([0-9.]+)", report)]
    return {"passed": not any(value >= minimum_seconds for value in durations), "durations": durations, "threshold_seconds": minimum_seconds}


def validate_audio_video_sync(video_duration: float, audio_duration: float | None, tolerance_seconds: float = 0.5) -> dict[str, Any]:
    if audio_duration is None:
        return {"passed": False, "issues": ["audio_duration_missing"]}
    delta = abs(float(video_duration) - float(audio_duration))
    return {"passed": delta <= tolerance_seconds, "issues": [] if delta <= tolerance_seconds else ["audio_video_duration_mismatch"], "delta_seconds": round(delta, 3)}


def check_video(
    path: Path,
    *,
    minimum_seconds: float = 55.0,
    maximum_seconds: float = 60.0,
    expected_dimensions: tuple[int, int] = (1080, 1920),
    analyze_frames: bool = True,
) -> dict[str, Any]:
    if not path.exists():
        return {"passed": False, "issues": ["missing_video"]}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"passed": False, "issues": ["ffprobe_missing"]}
    try:
        raw = subprocess.check_output(
            [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,codec_name", "-of", "json", str(path)],
            text=True,
        )
        payload = json.loads(raw)
        streams = payload.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        duration = float((payload.get("format") or {}).get("duration") or 0)
        issues: list[str] = []
        if not video:
            issues.append("missing_video_stream")
        elif (int(video.get("width") or 0), int(video.get("height") or 0)) != expected_dimensions:
            issues.append("invalid_dimensions")
        if duration < minimum_seconds:
            issues.append("below_duration_window")
        if duration > maximum_seconds:
            issues.append("over_60_seconds")
        audio = check_audio(path)
        issues.extend(audio["issues"])
        audio_duration = None
        if audio.get("streams"):
            try:
                audio_duration = float(audio["streams"][0].get("duration"))
            except (TypeError, ValueError):
                audio_duration = None
        sync = validate_audio_video_sync(duration, audio_duration)
        issues.extend(sync["issues"])
        black = detect_black_frames(path) if analyze_frames else {"passed": True, "durations": []}
        frozen = detect_frozen_frames(path) if analyze_frames else {"passed": True, "durations": []}
        if not black["passed"]:
            issues.append("black_frame_segment")
        if not frozen["passed"]:
            issues.append("frozen_frame_segment")
        return {
            "passed": not issues,
            "issues": issues,
            "duration_seconds": duration,
            "video_stream": video,
            "audio": audio,
            "audio_video_sync": sync,
            "black_frames": black,
            "frozen_frames": frozen,
        }
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return {"passed": False, "issues": [f"video_probe_failed:{type(exc).__name__}"]}

