"""Versioned, provenance-aware schemas for autonomous creative memory."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


SCHEMA_VERSION = 1


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class MemoryValidationError(ValueError):
    """Raised when a memory record violates a safety or reference rule."""


class EvidenceLevel(StrEnum):
    measured = "measured"
    sourced = "sourced"
    derived = "derived"
    estimated = "estimated"
    unknown = "unknown"


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1)
    source_name: str = Field(min_length=1)
    source_url: str | None = None
    observed_at: datetime | None = None
    collected_at: datetime = Field(default_factory=now_utc)
    method: str = Field(min_length=1)
    supporting_evidence_ids: list[str] = Field(default_factory=list)


class MemoryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    schema_version: int = Field(default=SCHEMA_VERSION, ge=1)
    created_at: datetime = Field(default_factory=now_utc)
    provenance: Provenance
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence_ids: list[str] = Field(default_factory=list)
    historical: bool = False
    active_candidate: bool = False
    content_hash: str | None = None

    @model_validator(mode="after")
    def validate_version(self) -> "MemoryRecord":
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported memory schema version: {self.schema_version}")
        if self.historical and self.active_candidate:
            raise ValueError("Historical records cannot be active candidates")
        if self.provenance.supporting_evidence_ids and self.provenance.source_id in self.provenance.supporting_evidence_ids:
            raise ValueError("A provenance source cannot cite itself as supporting evidence")
        return self


class SourceObservation(MemoryRecord):
    record_type: Literal["source_observation"] = "source_observation"
    evidence_level: EvidenceLevel = EvidenceLevel.sourced
    source_kind: str = Field(min_length=1)
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    topic_terms: list[str] = Field(default_factory=list)
    observed_value: float | None = None
    first_seen_at: datetime = Field(default_factory=now_utc)
    last_checked_at: datetime = Field(default_factory=now_utc)
    retrieval_status: Literal["ok", "empty", "rate_limited", "blocked", "error", "cached"] = "ok"
    source_reliability: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def source_evidence_must_be_sourced(self) -> "SourceObservation":
        if self.evidence_level not in {EvidenceLevel.sourced, EvidenceLevel.measured}:
            raise ValueError("Source observations must be sourced or measured evidence")
        return self


class TrendSignal(MemoryRecord):
    record_type: Literal["trend_signal"] = "trend_signal"
    evidence_level: EvidenceLevel = EvidenceLevel.derived
    topic: str = Field(min_length=1)
    signal_type: str = Field(min_length=1)
    value: float = Field(ge=0.0, le=100.0)
    decay_rate: float | None = Field(default=None, ge=0.0)
    source_observation_ids: list[str] = Field(min_length=1)


class TrendMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_at: datetime
    frequency: int = Field(ge=0)
    source_count: int = Field(ge=0)
    evidence_ids: list[str] = Field(default_factory=list)


class TrendWatchlistEntry(MemoryRecord):
    record_type: Literal["trend_watchlist_entry"] = "trend_watchlist_entry"
    evidence_level: EvidenceLevel = EvidenceLevel.derived
    topic: str = Field(min_length=1)
    normalized_topic: str = Field(min_length=1)
    status: Literal["rising", "declining", "stale", "renewed", "stable"] = "stable"
    first_seen_at: datetime
    last_checked_at: datetime
    observation_ids: list[str] = Field(default_factory=list)
    measurements: list[TrendMeasurement] = Field(default_factory=list)
    momentum: float = Field(ge=0.0, le=100.0)
    freshness: float = Field(ge=0.0, le=100.0)
    saturation: float = Field(ge=0.0, le=100.0)
    cross_source_support: float = Field(ge=0.0, le=100.0)


class TopicCandidate(MemoryRecord):
    record_type: Literal["topic_candidate"] = "topic_candidate"
    evidence_level: EvidenceLevel = EvidenceLevel.derived
    topic: str = Field(min_length=1)
    normalized_topic: str = Field(min_length=1)
    status: Literal["candidate", "selected", "rejected", "expired"] = "candidate"
    historical_reference_ids: list[str] = Field(default_factory=list)
    source_observation_ids: list[str] = Field(default_factory=list)


class ScoreComponent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: float | None = Field(default=None, ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=1.0)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_level: EvidenceLevel
    evidence_ids: list[str] = Field(default_factory=list)
    explanation: str = Field(default="Component score supplied by the opportunity engine", min_length=1)
    missing_evidence: list[str] = Field(default_factory=list)
    measurement_target: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_evidence(self) -> "ScoreComponent":
        if self.evidence_level == EvidenceLevel.unknown:
            if self.value is not None or self.confidence != 0 or self.evidence_ids:
                raise ValueError("UNKNOWN components cannot contain measurements or confidence")
        elif self.value is None or not self.evidence_ids:
            raise ValueError("Known components require a value and supporting evidence")
        return self


class OpportunityScore(MemoryRecord):
    record_type: Literal["opportunity_score"] = "opportunity_score"
    evidence_level: EvidenceLevel = EvidenceLevel.derived
    topic_candidate_id: str = Field(min_length=1)
    components: dict[str, ScoreComponent] = Field(min_length=1)
    total_score: float = Field(ge=0.0, le=100.0)
    uncertainty: float = Field(ge=0.0, le=1.0)
    overall_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source_coverage: int = Field(default=0, ge=0)
    missing_evidence: list[str] = Field(default_factory=list)
    rejection_reasons: list[str] = Field(default_factory=list)
    eligible: bool = True
    explanation: str = Field(default="Opportunity score derived from configured evidence components", min_length=1)

    @model_validator(mode="after")
    def score_requires_derived_evidence(self) -> "OpportunityScore":
        if self.evidence_level != EvidenceLevel.derived:
            raise ValueError("Opportunity scores must be derived evidence")
        if abs(sum(c.weight for c in self.components.values()) - 1.0) > 1e-8:
            raise ValueError("Component weights must total 1")
        total = round(sum((c.value or 0.0) * c.weight for c in self.components.values()), 4)
        confidence = round(sum(c.confidence * c.weight for c in self.components.values()), 4)
        if abs(total - self.total_score) > 0.00001 or abs(confidence - self.overall_confidence) > 0.00001:
            raise ValueError("Score or confidence does not match components")
        if abs(round(1 - confidence, 4) - self.uncertainty) > 0.00001:
            raise ValueError("Uncertainty does not match confidence")
        if self.eligible and (self.rejection_reasons or self.missing_evidence):
            raise ValueError("Eligible scores cannot contain rejection reasons or missing evidence")
        if self.eligible and any(c.evidence_level == EvidenceLevel.unknown for c in self.components.values()):
            raise ValueError("Eligible scores cannot contain unknown components")
        if not self.eligible and not self.rejection_reasons:
            raise ValueError("Ineligible scores require a rejection reason")
        return self


class OpportunityDecision(MemoryRecord):
    """A ranked, evidence-backed topic decision; never a production command."""

    record_type: Literal["opportunity_decision"] = "opportunity_decision"
    evidence_level: EvidenceLevel = EvidenceLevel.derived
    status: Literal["RECOMMEND", "NEEDS_MORE_EVIDENCE", "NO_ELIGIBLE_CANDIDATES"] = "NEEDS_MORE_EVIDENCE"
    opportunity_score_ids: list[str] = Field(default_factory=list)
    ranked_candidate_ids: list[str] = Field(default_factory=list)
    recommended_candidate_id: str | None = None
    recommendation_explanation: str = Field(min_length=1)
    missing_evidence: list[str] = Field(default_factory=list)
    source_coverage: int = Field(default=0, ge=0)
    decision_confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_decision(self) -> "OpportunityDecision":
        if self.evidence_level != EvidenceLevel.derived:
            raise ValueError("Decisions must be derived evidence")
        if len(set(self.ranked_candidate_ids)) != len(self.ranked_candidate_ids) or len(set(self.opportunity_score_ids)) != len(self.opportunity_score_ids):
            raise ValueError("Decision references must be unique")
        if self.status == "RECOMMEND":
            if not self.ranked_candidate_ids or self.recommended_candidate_id != self.ranked_candidate_ids[0]:
                raise ValueError("Recommendation must be the first ranked candidate")
        elif self.recommended_candidate_id is not None:
            raise ValueError("Only RECOMMEND may have a winner")
        if self.status != "RECOMMEND" and (self.ranked_candidate_ids or self.decision_confidence != 0):
            raise ValueError("Unconfirmed decisions cannot have an eligible ranking or confidence")
        return self


class CreativeConcept(MemoryRecord):
    record_type: Literal["creative_concept"] = "creative_concept"
    evidence_level: EvidenceLevel = EvidenceLevel.estimated
    topic_candidate_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    premise: str = Field(min_length=1)
    language: Literal["hi", "hindi", "hinglish"] = "hi"
    characters: list[dict[str, Any]] = Field(default_factory=list)
    setting: str = Field(min_length=1)
    hook: str = Field(min_length=1)
    payoff: str = Field(min_length=1)
    historical_reference_ids: list[str] = Field(default_factory=list)


class StoryboardScene(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_number: int = Field(ge=1)
    duration_seconds: float = Field(gt=0.0)
    character_ids: list[str] = Field(default_factory=list)
    environment: str = Field(min_length=1)
    action: str = Field(min_length=1)
    camera_direction: str = Field(min_length=1)
    dialogue_or_narration: str = Field(min_length=1)
    emotional_tone: str = Field(min_length=1)
    animation_style: str = Field(min_length=1)
    sound_effects: list[str] = Field(default_factory=list)
    transition: str = Field(min_length=1)


class Storyboard(MemoryRecord):
    record_type: Literal["storyboard"] = "storyboard"
    evidence_level: EvidenceLevel = EvidenceLevel.estimated
    concept_id: str = Field(min_length=1)
    target_duration_seconds: float = Field(ge=55.0, le=60.0)
    scenes: list[StoryboardScene] = Field(min_length=1)

    @model_validator(mode="after")
    def storyboard_duration_must_fit(self) -> "Storyboard":
        total = sum(scene.duration_seconds for scene in self.scenes)
        if total > 60.0 or total < 55.0:
            raise ValueError(f"Storyboard scene durations must total 55–60 seconds, got {total:.2f}")
        return self


class ProductionRun(MemoryRecord):
    record_type: Literal["production_run"] = "production_run"
    concept_id: str = Field(min_length=1)
    storyboard_id: str = Field(min_length=1)
    status: Literal["planned", "running", "failed", "qa_passed", "private_ready"] = "planned"
    production_profile: Literal["fast", "balanced", "high_quality"] = "balanced"
    scene_checkpoint_ids: list[str] = Field(default_factory=list)
    video_path: str | None = None


class AnalyticsObservation(MemoryRecord):
    record_type: Literal["analytics_observation"] = "analytics_observation"
    evidence_level: Literal[EvidenceLevel.measured] = EvidenceLevel.measured
    platform: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    value: float = Field(ge=0.0)
    run_id: str | None = None
    observed_at: datetime = Field(default_factory=now_utc)


class Prediction(MemoryRecord):
    record_type: Literal["prediction"] = "prediction"
    evidence_level: Literal[EvidenceLevel.estimated] = EvidenceLevel.estimated
    target_type: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    predicted_value: float = Field(ge=0.0)


class LearningRecord(MemoryRecord):
    record_type: Literal["learning_record"] = "learning_record"
    evidence_level: Literal[EvidenceLevel.derived] = EvidenceLevel.derived
    statement: str = Field(min_length=1)
    source_record_ids: list[str] = Field(min_length=1)
    applies_to: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None


class HistoricalRecord(MemoryRecord):
    historical: Literal[True] = True
    active_candidate: Literal[False] = False
    original_id: str = Field(min_length=1)
    source_branch: str = Field(min_length=1)
    payload: dict[str, Any] = Field(min_length=1)


class HistoricalArc(HistoricalRecord):
    record_type: Literal["historical_arc"] = "historical_arc"


class HistoricalSeriesBible(HistoricalRecord):
    record_type: Literal["historical_series_bible"] = "historical_series_bible"


class HistoricalLessons(HistoricalRecord):
    record_type: Literal["historical_lessons"] = "historical_lessons"
