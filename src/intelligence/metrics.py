"""Explainable trend measurements and append-only watchlist snapshots."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.intelligence.normalization import ObservationCluster, cluster_observations, normalize_topic
from src.memory.models import Provenance, SourceObservation, TrendMeasurement, TrendSignal, TrendWatchlistEntry
from src.memory.store import CreativeMemoryStore, DuplicateMemoryRecord


def _clamp(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 4)


def calculate_trend_metrics(cluster: ObservationCluster, now: datetime, recent_window_days: int = 2) -> dict[str, float | int]:
    now = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(days=recent_window_days)
    recent = [item for item in cluster.observations if item.last_checked_at >= cutoff]
    older = [item for item in cluster.observations if item.last_checked_at < cutoff]
    frequency = len(cluster.content_keys)
    recent_count, older_count = len(recent), len(older)
    growth = (recent_count - older_count) / max(1, older_count)
    latest = max((item.last_checked_at for item in cluster.observations), default=now)
    age_hours = max(0.0, (now - latest).total_seconds() / 3600)
    freshness = _clamp(100.0 * (2.718281828 ** (-age_hours / 72.0)))
    momentum = _clamp(50.0 + (growth * 25.0))
    saturation = _clamp(frequency * 8.0 + max(0, len(cluster.source_ids) - 1) * 6.0)
    support = _clamp(len(cluster.source_ids) * 25.0)
    return {"frequency": frequency, "source_count": len(cluster.source_ids), "growth": round(growth, 4), "momentum": momentum, "freshness": freshness, "saturation": saturation, "cross_source_support": support}


def _status(metrics: dict[str, float | int], previous: TrendWatchlistEntry | None) -> str:
    if float(metrics["freshness"]) < 20:
        return "stale"
    if previous and previous.status == "stale":
        return "renewed"
    if previous and float(metrics["momentum"]) < previous.momentum - 10:
        return "declining"
    if float(metrics["momentum"]) >= 60:
        return "rising"
    return "stable"


class TrendIntelligenceEngine:
    def __init__(self, store: CreativeMemoryStore) -> None:
        self.store = store

    def ingest(self, observations: list[SourceObservation]) -> list[SourceObservation]:
        stored: list[SourceObservation] = []
        for observation in observations:
            try:
                stored.append(self.store.append(observation, validate_references=False))
            except DuplicateMemoryRecord:
                existing = self.store.get(observation.record_id)
                if existing is None:
                    existing = self.store.find_by_content_hash(observation.content_hash or "")
                if existing is not None:
                    stored.append(SourceObservation.model_validate(existing))
        return stored

    def analyze(self, observations: list[SourceObservation], now: datetime, previous_watchlist: list[TrendWatchlistEntry] | None = None) -> tuple[list[TrendSignal], list[TrendWatchlistEntry]]:
        previous = {item.normalized_topic: item for item in previous_watchlist or []}
        signals: list[TrendSignal] = []
        watchlist: list[TrendWatchlistEntry] = []
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for cluster in cluster_observations(observations):
            metrics = calculate_trend_metrics(cluster, now)
            evidence = [item.record_id for item in cluster.observations]
            provenance = Provenance(source_id="trend-engine", source_name="ULTRON trend intelligence", observed_at=now, method="deterministic_fixture_analysis", supporting_evidence_ids=evidence)
            topic = cluster.observations[0].title
            for name in ("momentum", "freshness", "saturation", "cross_source_support"):
                signals.append(TrendSignal(record_id=f"trend-{cluster.normalized_topic[:36]}-{name}-{stamp}", provenance=provenance, evidence_ids=evidence, topic=topic, signal_type=name, value=float(metrics[name]), decay_rate=1 / 72, source_observation_ids=evidence))
            first_seen = min(item.first_seen_at for item in cluster.observations)
            watchlist.append(TrendWatchlistEntry(record_id=f"watch-{cluster.normalized_topic[:42]}-{stamp}", provenance=provenance, evidence_ids=evidence, topic=topic, normalized_topic=cluster.normalized_topic, status=_status(metrics, previous.get(cluster.normalized_topic)), first_seen_at=first_seen, last_checked_at=now, observation_ids=evidence, measurements=[TrendMeasurement(observed_at=now, frequency=int(metrics["frequency"]), source_count=int(metrics["source_count"]), evidence_ids=evidence)], momentum=float(metrics["momentum"]), freshness=float(metrics["freshness"]), saturation=float(metrics["saturation"]), cross_source_support=float(metrics["cross_source_support"])))
        return signals, watchlist

    def persist_analysis(self, observations: list[SourceObservation], now: datetime, previous_watchlist: list[TrendWatchlistEntry] | None = None) -> tuple[list[SourceObservation], list[TrendSignal], list[TrendWatchlistEntry]]:
        stored = self.ingest(observations)
        signals, watchlist = self.analyze(stored, now, previous_watchlist)
        for record in [*signals, *watchlist]:
            try:
                self.store.append(record)
            except DuplicateMemoryRecord:
                pass
        return stored, signals, watchlist
