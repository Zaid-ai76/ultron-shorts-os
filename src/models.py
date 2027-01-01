"""Small, dependency-light contracts shared by upgraded agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


STAGES = (
    "initialized",
    "researched",
    "scripted",
    "linted",
    "rendered",
    "quality_checked",
    "gated",
    "uploaded",
    "completed",
    "failed",
)


@dataclass
class RunState:
    run_id: str
    niche: str = "default"
    stage: str = "initialized"
    status: str = "running"
    topic: str | None = None
    topic_hash: str | None = None
    script_hash: str | None = None
    tts_provider: str | None = None
    media_sources: list[dict[str, Any]] = field(default_factory=list)
    license_records: list[dict[str, Any]] = field(default_factory=list)
    video_path: str | None = None
    duration_seconds: float | None = None
    upload_status: str | None = None
    youtube_video_id: str | None = None
    errors: list[str] = field(default_factory=list)
    updated_at: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "niche": self.niche,
            "stage": self.stage,
            "status": self.status,
            "topic": self.topic,
            "topic_hash": self.topic_hash,
            "script_hash": self.script_hash,
            "tts_provider": self.tts_provider,
            "media_sources": self.media_sources,
            "license_records": self.license_records,
            "video_path": self.video_path,
            "duration_seconds": self.duration_seconds,
            "upload_status": self.upload_status,
            "youtube_video_id": self.youtube_video_id,
            "errors": self.errors,
            "updated_at": self.updated_at,
        }

