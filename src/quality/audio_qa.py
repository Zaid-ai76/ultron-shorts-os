"""Local audio validation using FFprobe metadata."""

import json
import re
import shutil
import subprocess
from pathlib import Path


def analyze_audio(path: Path, *, max_silence_seconds: float = 2.5, clipping_db: float = -0.05) -> dict:
    """Analyze technical silence/clipping only; pronunciation remains unmeasured."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"passed": False, "issues": ["ffmpeg_missing"]}
    cmd = [
        ffmpeg, "-hide_banner", "-i", str(path),
        "-af", f"silencedetect=noise=-45dB:d={max_silence_seconds},volumedetect",
        "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        text = (proc.stderr or "") + (proc.stdout or "")
        silence_durations = [float(v) for v in re.findall(r"silence_duration:\s*([0-9.]+)", text)]
        peaks = re.findall(r"max_volume:\s*(-?[0-9.]+)\s*dB", text)
        peak_db = float(peaks[-1]) if peaks else None
        issues: list[str] = []
        if any(duration > max_silence_seconds for duration in silence_durations):
            issues.append("excessive_silence")
        if peak_db is not None and peak_db >= clipping_db:
            issues.append("possible_clipping")
        if proc.returncode != 0:
            issues.append("audio_analysis_failed")
        return {"passed": not issues, "issues": issues, "silence_durations": silence_durations, "peak_db": peak_db}
    except OSError as exc:
        return {"passed": False, "issues": [f"audio_analysis_failed:{type(exc).__name__}"]}


def check_audio(path: Path, *, analyze: bool = True) -> dict:
    if not path.exists() or path.stat().st_size == 0:
        return {"passed": False, "issues": ["missing_audio"]}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"passed": False, "issues": ["ffprobe_missing"]}
    try:
        raw = subprocess.check_output([ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)], text=True)
        streams = json.loads(raw).get("streams", [])
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        issues = []
        if not audio:
            issues.append("missing_audio_stream")
        if audio and int(audio[0].get("channels") or 0) < 1:
            issues.append("invalid_audio_channels")
        analysis = analyze_audio(path) if analyze and audio else {"passed": True, "issues": []}
        issues.extend(analysis["issues"])
        return {"passed": not issues, "issues": issues, "streams": audio, "analysis": analysis}
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return {"passed": False, "issues": [f"audio_probe_failed:{type(exc).__name__}"]}

