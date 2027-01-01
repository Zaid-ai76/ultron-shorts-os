"""Audience evidence parsing with an explicit unavailable state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.memory.models import AnalyticsObservation, Provenance


@dataclass(frozen=True)
class AudienceAvailability:
    available: bool
    status: str
    reason: str


class AudienceIntelligence:
    SUPPORTED_METRICS = {"views", "likes", "comments", "subscribers_gained", "average_percentage_viewed", "viewed_vs_swiped_away"}

    @staticmethod
    def unavailable(reason: str = "YouTube OAuth or analytics payload is unavailable") -> tuple[AudienceAvailability, list[AnalyticsObservation]]:
        return AudienceAvailability(False, "UNKNOWN", reason), []

    @classmethod
    def from_youtube_response(cls, payload: dict[str, Any] | None, source_url: str, observed_at: datetime | None = None) -> tuple[AudienceAvailability, list[AnalyticsObservation]]:
        if not payload:
            return cls.unavailable()
        observed_at = observed_at or datetime.now(timezone.utc)
        rows = payload.get("recent_shorts") or payload.get("rows") or []
        observations: list[AnalyticsObservation] = []
        for row in rows:
            run_id = str(row.get("video_id") or row.get("run_id") or "unknown-video")
            for metric in cls.SUPPORTED_METRICS:
                value = row.get(metric)
                if isinstance(value, (int, float)) and value >= 0:
                    observations.append(AnalyticsObservation(record_id=f"analytics-{run_id}-{metric}-{observed_at.strftime('%Y%m%dT%H%M%SZ')}", provenance=Provenance(source_id="youtube-analytics", source_name="YouTube Analytics", source_url=source_url, observed_at=observed_at, method="authenticated_response_parse"), platform="youtube", metric=metric, value=float(value), run_id=run_id, observed_at=observed_at))
        if not observations:
            return cls.unavailable("Authenticated response contained no supported measured metrics"), []
        return AudienceAvailability(True, "MEASURED", "Authenticated YouTube analytics parsed"), observations
