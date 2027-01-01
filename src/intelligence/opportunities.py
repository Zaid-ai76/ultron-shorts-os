"""Offline opportunity scoring and autonomous-topic recommendation.

This module is deliberately decision-only. It consumes injected Phase A/B
records and feature evidence; it never fetches data, calls an LLM, starts
production, or changes historical creative state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from typing import Mapping
from uuid import uuid4

from src.memory.models import AnalyticsObservation, EvidenceLevel, OpportunityDecision, OpportunityScore, Provenance, ScoreComponent, SourceObservation, TopicCandidate, TrendSignal, TrendWatchlistEntry
from src.memory.store import CreativeMemoryStore, MemoryIntegrityError


FACTOR_NAMES = (
    "trend_momentum",
    "audience_demand",
    "competition_gap",
    "originality_potential",
    "storytelling_potential",
    "production_feasibility",
    "retention_potential",
)


@dataclass(frozen=True)
class FactorEvidence:
    value: float | None
    evidence_ids: tuple[str, ...] = ()
    evidence_level: EvidenceLevel = EvidenceLevel.unknown
    confidence: float = 0.0
    explanation: str = "No reliable evidence supplied"
    missing_evidence: tuple[str, ...] = ()
    measurement_target: float | None = None

    def __post_init__(self) -> None:
        if self.value is not None and not 0.0 <= self.value <= 100.0:
            raise ValueError("Factor value must be between 0 and 100")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Factor confidence must be between 0 and 1")
        if self.value is None and self.evidence_level is not EvidenceLevel.unknown:
            raise ValueError("A missing factor value must have UNKNOWN evidence level")
        if self.evidence_level is EvidenceLevel.unknown and (self.value is not None or self.confidence != 0 or self.evidence_ids):
            raise ValueError("UNKNOWN evidence must have no value, confidence or supporting IDs")
        if self.measurement_target is not None and (not isfinite(self.measurement_target) or self.measurement_target <= 0):
            raise ValueError("Measurement target must be finite and positive")

    @classmethod
    def unknown(cls, reason: str) -> "FactorEvidence":
        return cls(None, evidence_level=EvidenceLevel.unknown, confidence=0.0, explanation=reason, missing_evidence=(reason,))


@dataclass(frozen=True)
class CandidateEvidence:
    factors: Mapping[str, FactorEvidence] = field(default_factory=dict)
    source_coverage: int = 0
    trend_freshness: float | None = None
    missing_evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class OpportunityScoringConfig:
    weights: Mapping[str, float] = field(default_factory=lambda: {
        "trend_momentum": 0.20,
        "audience_demand": 0.15,
        "competition_gap": 0.10,
        "originality_potential": 0.20,
        "storytelling_potential": 0.15,
        "production_feasibility": 0.10,
        "retention_potential": 0.10,
    })
    stale_freshness_threshold: float = 20.0
    minimum_confidence: float = 0.60
    minimum_source_coverage: int = 2
    require_measured_audience: bool = True

    def __post_init__(self) -> None:
        if set(self.weights) != set(FACTOR_NAMES):
            raise ValueError(f"Weights must contain exactly: {', '.join(FACTOR_NAMES)}")
        if any(value < 0.0 for value in self.weights.values()):
            raise ValueError("Weights cannot be negative")
        if abs(sum(self.weights.values()) - 1.0) > 1e-9:
            raise ValueError("Opportunity weights must sum to 1.0")
        if not 0.0 <= self.stale_freshness_threshold <= 100.0:
            raise ValueError("Stale freshness threshold must be between 0 and 100")
        if not 0.0 <= self.minimum_confidence <= 1.0:
            raise ValueError("Minimum confidence must be between 0 and 1")


@dataclass(frozen=True)
class OpportunityEvaluation:
    candidate: TopicCandidate
    score: OpportunityScore


def _coerce_evidence(value: CandidateEvidence | Mapping[str, FactorEvidence] | None) -> CandidateEvidence:
    if value is None:
        return CandidateEvidence()
    if isinstance(value, CandidateEvidence):
        return value
    return CandidateEvidence(factors=value)


class OpportunityEngine:
    def __init__(self, config: OpportunityScoringConfig | None = None, *, store: CreativeMemoryStore | None = None) -> None:
        self.config = config or OpportunityScoringConfig()
        self.store = store

    def _factors(self, evidence: CandidateEvidence) -> dict[str, FactorEvidence]:
        return {name: evidence.factors.get(name) or FactorEvidence.unknown(f"missing_{name}") for name in FACTOR_NAMES}

    def _validate_evidence(self, candidate: TopicCandidate, factors: dict[str, FactorEvidence]) -> tuple[int, list[str], list[str]]:
        """Resolve support from the ledger and count distinct public source identities."""
        sources: set[str] = set()
        problems: list[str] = []
        if self.store is None:
            for name in factors:
                factors[name] = FactorEvidence.unknown(f"unverified_{name}")
            return 0, ["evidence_store_unavailable"], []

        def resolve(record_id: str):
            value = self.store.get(record_id)
            if value is None:
                return None
            from src.memory.store import RECORD_TYPES
            return RECORD_TYPES[value["record_type"]].model_validate(value)

        candidate_sources = set(candidate.source_observation_ids)
        linked = candidate_sources | set(candidate.evidence_ids)
        valid_sources = []
        for ref in sorted(candidate_sources):
            record = resolve(ref)
            if not isinstance(record, SourceObservation) or record.historical or record.retrieval_status not in {"ok", "cached"}:
                problems.append("invalid_candidate_source")
            else:
                sources.add(record.provenance.source_id.strip().casefold())
                valid_sources.append(ref)
        for name, factor in list(factors.items()):
            if factor.evidence_level is EvidenceLevel.unknown:
                continue
            before = len(problems)
            if not factor.evidence_ids:
                problems.append(f"missing_support:{name}")
                factors[name] = FactorEvidence.unknown(f"unverified_{name}")
                continue
            if not set(factor.evidence_ids).issubset(linked):
                problems.append(f"unlinked_support:{name}")
                factors[name] = FactorEvidence.unknown(f"unverified_{name}")
                continue
            records = [resolve(ref) for ref in set(factor.evidence_ids)]
            if any(record is None or not isinstance(record, (SourceObservation, AnalyticsObservation, TrendSignal, TrendWatchlistEntry)) for record in records):
                problems.append(f"invalid_support:{name}")
                factors[name] = FactorEvidence.unknown(f"unverified_{name}")
                continue
            if name == "audience_demand" and factor.evidence_level is EvidenceLevel.measured:
                if any(not isinstance(record, AnalyticsObservation) or record.historical for record in records):
                    problems.append("invalid_measured_audience")
                elif not set(factor.evidence_ids).issubset(set(candidate.evidence_ids)):
                    problems.append("unlinked_measured_audience")
                elif (factor.measurement_target is None or any(
                    r.platform != "youtube" or r.metric != "views" or not r.run_id for r in records
                ) or len({r.run_id for r in records}) != len(records)):
                    problems.append("unsupported_audience_measurement")
                elif abs(min(100.0, 100 * sum(r.value for r in records) / factor.measurement_target) - factor.value) > 0.0001:
                    problems.append("audience_measurement_mismatch")
            elif factor.evidence_level is EvidenceLevel.measured:
                if any(record.evidence_level is not EvidenceLevel.measured for record in records):
                    problems.append(f"evidence_level_mismatch:{name}")
            elif factor.evidence_level is EvidenceLevel.sourced:
                if any(not isinstance(record, SourceObservation) for record in records):
                    problems.append(f"evidence_level_mismatch:{name}")
            elif factor.evidence_level is EvidenceLevel.derived:
                if any(not isinstance(record, (SourceObservation, TrendSignal, TrendWatchlistEntry)) for record in records):
                    problems.append(f"evidence_level_mismatch:{name}")
            if any(isinstance(record, SourceObservation) and (record.historical or record.retrieval_status not in {"ok", "cached"}) for record in records):
                problems.append(f"unusable_support:{name}")
            if len(problems) != before:
                factors[name] = FactorEvidence.unknown(f"unverified_{name}")
        return len(sources), sorted(set(problems)), valid_sources

    def score_candidate(self, candidate: TopicCandidate, evidence: CandidateEvidence | Mapping[str, FactorEvidence] | None = None, *, decision_time: datetime | None = None) -> OpportunityEvaluation:
        candidate = TopicCandidate.model_validate(candidate.model_dump())
        evidence = _coerce_evidence(evidence)
        factors = self._factors(evidence)
        missing = list(evidence.missing_evidence)
        rejection: list[str] = []
        if candidate.status in {"expired", "rejected"}:
            rejection.append(f"candidate_{candidate.status}")
        if candidate.historical:
            rejection.append("historical_candidate")
        coverage, evidence_problems, valid_sources = self._validate_evidence(candidate, factors)
        missing.extend(evidence_problems)
        if evidence.trend_freshness is None:
            missing.append("trend_freshness")
        elif evidence.trend_freshness < self.config.stale_freshness_threshold:
            rejection.append("stale_topic")
        if coverage < self.config.minimum_source_coverage:
            missing.append("independent_source_coverage")
        if self.config.require_measured_audience and factors["audience_demand"].evidence_level is not EvidenceLevel.measured:
            missing.append("measured_channel_audience")
        for name, factor in factors.items():
            if factor.value is None:
                missing.extend(factor.missing_evidence or (f"missing_{name}",))
        missing = sorted(set(missing))
        if missing:
            rejection.append("insufficient_evidence")
        values = {name: factor.value for name, factor in factors.items()}
        total = round(sum((values[name] or 0.0) * self.config.weights[name] for name in FACTOR_NAMES), 4)
        confidence = round(sum(factors[name].confidence * self.config.weights[name] for name in FACTOR_NAMES), 4)
        if confidence < self.config.minimum_confidence:
            rejection.append("low_confidence")
        eligible = not rejection
        components = {
            name: ScoreComponent(value=values[name], weight=self.config.weights[name], confidence=factors[name].confidence, evidence_level=factors[name].evidence_level, evidence_ids=list(factors[name].evidence_ids), explanation=factors[name].explanation, missing_evidence=list(factors[name].missing_evidence), measurement_target=factors[name].measurement_target)
            for name in FACTOR_NAMES
        }
        decision_time = decision_time or datetime.now(timezone.utc)
        record = OpportunityScore(
            record_id=f"opportunity-{uuid4()}",
            provenance=Provenance(source_id="opportunity-engine", source_name="ULTRON opportunity intelligence", observed_at=decision_time, method="offline_weighted_scoring", supporting_evidence_ids=valid_sources),
            evidence_ids=sorted(set(valid_sources + [item for factor in factors.values() for item in factor.evidence_ids])),
            topic_candidate_id=candidate.record_id, components=components, total_score=total, uncertainty=round(1.0 - confidence, 4), overall_confidence=confidence, source_coverage=coverage, missing_evidence=missing, rejection_reasons=sorted(set(rejection)), eligible=eligible,
            explanation="Weighted score is separate from confidence; unknown factors contribute no evidence-backed demand and block recommendation when required evidence is missing.",
        )
        return OpportunityEvaluation(candidate, record)

    def evaluate(self, candidates: list[TopicCandidate], evidence_by_candidate: Mapping[str, CandidateEvidence | Mapping[str, FactorEvidence]] | None = None, *, decision_time: datetime | None = None) -> tuple[list[OpportunityEvaluation], OpportunityDecision]:
        decision_time = decision_time or datetime.now(timezone.utc)
        if len({c.record_id for c in candidates}) != len(candidates):
            raise ValueError("Candidate IDs must be unique")
        evidence_by_candidate = evidence_by_candidate or {}
        evaluations: list[OpportunityEvaluation] = []
        seen_topics: set[str] = set()
        scored = [self.score_candidate(candidate, evidence_by_candidate.get(candidate.record_id), decision_time=decision_time)
                  for candidate in candidates]
        hard = {"stale_topic", "candidate_expired", "candidate_rejected", "historical_candidate"}
        for evaluation in sorted(scored, key=lambda item: (item.candidate.normalized_topic,
                bool(hard.intersection(item.score.rejection_reasons)), not item.score.eligible, item.candidate.record_id)):
            candidate = evaluation.candidate
            if candidate.normalized_topic in seen_topics:
                evaluation.score.rejection_reasons.append("duplicate_topic")
                evaluation.score.eligible = False
                evaluation.score.rejection_reasons = sorted(set(evaluation.score.rejection_reasons))
            seen_topics.add(candidate.normalized_topic)
            evaluations.append(evaluation)
        evaluations.sort(key=lambda item: (-int(item.score.eligible), -item.score.total_score, item.candidate.normalized_topic, item.candidate.record_id))
        eligible = [item for item in evaluations if item.score.eligible]
        top = eligible[0] if eligible else None
        missing = sorted(set(value for item in evaluations for value in item.score.missing_evidence))
        hard_rejections = {"stale_topic", "duplicate_topic", "candidate_expired", "candidate_rejected", "historical_candidate"}
        potential = any(not hard_rejections.intersection(item.score.rejection_reasons) for item in evaluations)
        status = "RECOMMEND" if top else ("NEEDS_MORE_EVIDENCE" if potential else "NO_ELIGIBLE_CANDIDATES")
        if top:
            explanation = f"Recommended '{top.candidate.topic}' because it ranked first among eligible candidates with score {top.score.total_score:.2f} and confidence {top.score.overall_confidence:.2f}."
            recommended = top.candidate.record_id
            decision_confidence = top.score.overall_confidence
            coverage = top.score.source_coverage
        else:
            explanation = "No topic was recommended: required evidence, freshness, source coverage, or confidence thresholds were not satisfied."
            recommended = None
            decision_confidence = 0.0
            coverage = max((item.score.source_coverage for item in evaluations), default=0)
        decision_time = decision_time or datetime.now(timezone.utc)
        all_evidence = sorted(set(value for item in evaluations for value in item.score.evidence_ids))
        decision = OpportunityDecision(record_id=f"decision-{uuid4()}", provenance=Provenance(source_id="opportunity-engine", source_name="ULTRON opportunity intelligence", observed_at=decision_time, method="offline_ranked_decision", supporting_evidence_ids=all_evidence), evidence_ids=all_evidence, status=status, opportunity_score_ids=[item.score.record_id for item in evaluations], ranked_candidate_ids=[item.candidate.record_id for item in eligible], recommended_candidate_id=recommended, recommendation_explanation=explanation, missing_evidence=missing, source_coverage=coverage, decision_confidence=decision_confidence)
        return evaluations, decision

    def persist(self, store: CreativeMemoryStore, evaluations: list[OpportunityEvaluation], decision: OpportunityDecision) -> tuple[list[OpportunityScore], OpportunityDecision]:
        records = store.append_batch([*(evaluation.score for evaluation in evaluations), decision])
        return records[:-1], records[-1]
