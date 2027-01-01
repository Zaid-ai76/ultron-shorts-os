"""Commercial-safe single-hop TTS routing."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from agents.config import get_provider_timeout_seconds, get_tts_voice, require_ffmpeg


async def edge_tts_once(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    out_mp3: Path,
    max_attempts: int = 1,
) -> str:
    """Generate one edge-tts file; fallback policy remains owned by the caller."""
    import edge_tts

    cleaned = " ".join((text or "").split()) or "Kahani aage badhti hai."
    last_error: Exception | None = None
    for attempt in range(max(1, max_attempts)):
        try:
            communicator = edge_tts.Communicate(text=cleaned, voice=voice, rate=rate, pitch=pitch)
            await asyncio.wait_for(communicator.save(str(out_mp3)), timeout=get_provider_timeout_seconds())
            if out_mp3.exists() and out_mp3.stat().st_size > 800:
                return f"edge-tts:{voice} (rate={rate}, pitch={pitch})"
            raise RuntimeError("edge-tts output empty or tiny")
        except Exception as exc:
            last_error = exc
            if attempt + 1 >= max_attempts:
                break
            await asyncio.sleep(0.8 * (2**attempt))
    raise RuntimeError(f"edge-tts failed: {last_error}")


def synthesize(text: str, output_dir: Path, voice: str | None = None) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "narration.mp3"
    voice = voice or get_tts_voice()
    try:
        engine = asyncio.run(edge_tts_once(text, voice, "+0%", "+0Hz", output_path, max_attempts=1))
    except Exception:
        from agents.creator import _pyttsx3_fallback

        engine = _pyttsx3_fallback(text, output_path, require_ffmpeg())
    return {"provider": engine, "audio_path": str(output_path), "commercial_safe": True}

