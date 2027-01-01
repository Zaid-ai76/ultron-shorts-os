"""Offline Phase B to C adapter. No collection or production actions are performed."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from math import exp
from typing import Mapping, Sequence

from src.intelligence.metrics import calculate_trend_metrics
from src.intelligence.normalization import ObservationCluster, normalize_topic, observation_content_key, token_similarity
from src.intelligence.opportunities import CandidateEvidence, FactorEvidence, OpportunityEngine
from src.memory.models import AnalyticsObservation, EvidenceLevel, OpportunityDecision, OpportunityScore, Provenance, SourceObservation, TopicCandidate, TrendWatchlistEntry
from src.memory.store import CreativeMemoryStore, MemoryIntegrityError
from src.research.novelty_agent import score_novelty


@dataclass(frozen=True)
class PreparedCandidates:
    candidates: list[TopicCandidate]
    evidence: dict[str, CandidateEvidence]
    exclusions: dict[str, str]
    gates: dict[str, dict[str, str]]


class IntelligenceDecisionService:
    """Prepare ledger-backed candidates and run the existing decision engine.

    Analytics associations and creative assessments must be supplied explicitly.
    Missing inputs remain unknown. This service never authorizes production.
    """

    def __init__(self, store: CreativeMemoryStore, engine: OpportunityEngine | None = None) -> None:
        self.store = store
        self.engine = engine or OpportunityEngine(store=store)
        if self.engine.store is not store:
            raise ValueError("Decision service and engine must share the same store")

    def _load(self, record_id: str, model):
        value = self.store.get(record_id)
        if value is None or value.get("record_type") != model.model_fields["record_type"].default:
            raise MemoryIntegrityError(f"{record_id} does not identify a {model.__name__}")
        return model.model_validate(value)

    def prepare(
        self, watchlist_ids: Sequence[str], *, now: datetime,
        analytics_by_topic: Mapping[str, Sequence[str]] | None = None,
        assessments_by_topic: Mapping[str, Mapping[str, FactorEvidence]] | None = None,
        views_target: float | None = None,
        used_topic_hashes: Sequence[str] | None = None,
    ) -> PreparedCandidates:
        if now.tzinfo is None:
            raise ValueError("Decision time must include a timezone")
        if views_target is not None and views_target <= 0:
            raise ValueError("Views target must be positive")
        analytics_by_topic = analytics_by_topic or {}
        assessments_by_topic = assessments_by_topic or {}
        watches = [self._load(ref, TrendWatchlistEntry) for ref in sorted(set(watchlist_ids))]
        watches.sort(key=lambda item: (-item.last_checked_at.timestamp(), item.record_id))
        candidates, evidence, exclusions, gates = [], {}, {}, {}
        seen: set[str] = set()
        for watch in watches:
            topic = normalize_topic(watch.topic)
            if watch.historical or topic == "unknown-topic" or topic != watch.normalized_topic:
                exclusions[watch.record_id] = "invalid_or_historical_watch"
                continue
            if topic in seen:
                exclusions[watch.record_id] = "duplicate_topic"
                continue
            seen.add(topic)
            if watch.last_checked_at > now or watch.status == "stale":
                exclusions[watch.record_id] = "stale_or_future_watch"
                continue
            sources = [self._load(ref, SourceObservation) for ref in sorted(set(watch.observation_ids))]
            if not set(watch.provenance.supporting_evidence_ids).issubset(set(watch.observation_ids)) or any(
                not set(measurement.evidence_ids).issubset(set(watch.observation_ids)) for measurement in watch.measurements
            ):
                raise MemoryIntegrityError(f"Inconsistent watchlist provenance for {watch.record_id}")
            if any(normalize_topic(source.title, source.summary) != topic and
                   token_similarity(normalize_topic(source.title, source.summary), topic) < 0.72 for source in sources):
                raise MemoryIntegrityError(f"Unrelated observations in {watch.record_id}")
            usable = [
                source for source in sources
                if not source.historical and source.retrieval_status in {"ok", "cached"}
                and source.first_seen_at <= now and source.last_checked_at <= now
                and 100 * exp(-(now - source.first_seen_at).total_seconds() / 259200) >= self.engine.config.stale_freshness_threshold
            ]
            if not usable:
                exclusions[watch.record_id] = "no_fresh_observations"
                continue
            freshness = min(watch.freshness, max(
                100 * exp(-(now - source.first_seen_at).total_seconds() / 259200) for source in usable
            ))
            if freshness < self.engine.config.stale_freshness_threshold:
                exclusions[watch.record_id] = "stale_topic"
                continue
            analytics = [self._load(ref, AnalyticsObservation) for ref in sorted(set(analytics_by_topic.get(topic, ())))]
            if any(item.historical or item.observed_at > now for item in analytics):
                raise MemoryIntegrityError(f"Historical or future analytics for {topic}")
            source_ids = [item.record_id for item in usable]
            cluster = ObservationCluster(
                topic, observations=usable,
                content_keys={observation_content_key(s.title, s.summary) for s in usable},
                source_ids={s.provenance.source_id for s in usable},
            )
            metrics = calculate_trend_metrics(cluster, now)
            analytics_ids = [item.record_id for item in analytics]
            novelty = "UNKNOWN" if used_topic_hashes is None else (
                "PASS" if score_novelty(watch.topic, list(used_topic_hashes))["is_new"] else "DUPLICATE"
            )
            identity = sha256(repr((watch.record_id, source_ids, analytics_ids, novelty)).encode()).hexdigest()[:24]
            candidate = TopicCandidate(
                record_id=f"topic-{identity}", topic=watch.topic, normalized_topic=topic,
                status="rejected" if novelty == "DUPLICATE" else "candidate",
                provenance=Provenance(source_id="phase-b-adapter", source_name="ULTRON intelligence adapter",
                    observed_at=watch.last_checked_at, method="watchlist_candidate",
                    supporting_evidence_ids=[watch.record_id]),
                source_observation_ids=source_ids, evidence_ids=sorted(set([watch.record_id, *source_ids, *analytics_ids])),
            )
            existing = self.store.get(candidate.record_id)
            if existing:
                candidate = TopicCandidate.model_validate(existing)
                if candidate.status != "candidate" and candidate.status != "rejected":
                    raise MemoryIntegrityError(f"Candidate {candidate.record_id} is no longer current")
            else:
                candidate = self.store.append(candidate)
            confidence = min(0.9, sum(max(s.source_reliability for s in usable if s.provenance.source_id == key)
                for key in {s.provenance.source_id for s in usable}) / len({s.provenance.source_id for s in usable}))
            factors = {
                "trend_momentum": FactorEvidence(float(metrics["momentum"]), (watch.record_id, *source_ids), EvidenceLevel.derived, confidence, "Phase B momentum recomputed from fresh observations"),
                "competition_gap": FactorEvidence(100 - float(metrics["saturation"]), (watch.record_id, *source_ids), EvidenceLevel.derived, confidence, "Inverse Phase B saturation proxy from fresh observations"),
            }
            latest_views: dict[str, AnalyticsObservation] = {}
            for item in sorted(analytics, key=lambda a: (a.observed_at, a.record_id)):
                if item.metric == "views" and item.platform == "youtube" and item.run_id:
                    latest_views[item.run_id] = item
            views = list(latest_views.values())
            if views_target is not None and views:
                factors["audience_demand"] = FactorEvidence(
                    min(100, 100 * sum(item.value for item in views) / views_target),
                    tuple(item.record_id for item in views), EvidenceLevel.measured, 0.8,
                    "Linked measured YouTube views normalized against the supplied target",
                    measurement_target=views_target,
                )
            else:
                factors["audience_demand"] = FactorEvidence.unknown("measured_channel_audience")
            for name, factor in assessments_by_topic.get(topic, {}).items():
                if name not in {"originality_potential", "storytelling_potential", "production_feasibility", "retention_potential"}:
                    raise ValueError(f"Unexpected assessment factor {name}")
                if factor.evidence_level not in {EvidenceLevel.estimated, EvidenceLevel.unknown}:
                    raise ValueError(f"Creative assessment {name} must be estimated or unknown")
                if not set(factor.evidence_ids).issubset(set(candidate.evidence_ids)):
                    raise MemoryIntegrityError(f"Unlinked assessment evidence for {name}")
                factors[name] = factor
            candidates.append(candidate)
            evidence[candidate.record_id] = CandidateEvidence(factors, trend_freshness=freshness)
            gates[candidate.record_id] = {
                "topic_novelty": novelty,
                "story_duplication": "NOT_RUN",
                "copyright": "NOT_RUN",
                "content_safety": "NOT_RUN",
                "production": "NOT_AUTHORIZED",
            }
        return PreparedCandidates(candidates, evidence, exclusions, gates)

    def decide(self, watchlist_ids: Sequence[str], *, now: datetime, **options):
        prepared = self.prepare(watchlist_ids, now=now, **options)
        evaluations, decision = self.engine.evaluate(prepared.candidates, prepared.evidence, decision_time=now)
        self.engine.persist(self.store, evaluations, decision)
        return prepared, evaluations, decision

    def require_decision_topic(self, decision_id: str, *, proposed_topic: str | None = None) -> str:
        """Resolve a persisted recommendation for an explicitly approved caller.

        A legacy selector's different topic is rejected. This boundary grants
        no production approval and does not run downstream content gates.
        """
        decision = self._load(decision_id, OpportunityDecision)
        if decision.status != "RECOMMEND" or not decision.recommended_candidate_id:
            raise MemoryIntegrityError("Decision has no confirmed recommendation")
        candidate = self._load(decision.recommended_candidate_id, TopicCandidate)
        scores = [self._load(ref, OpportunityScore) for ref in decision.opportunity_score_ids]
        winning = [score for score in scores if score.topic_candidate_id == candidate.record_id and score.eligible]
        if len(winning) != 1 or candidate.historical or candidate.status not in {"candidate", "selected"}:
            raise MemoryIntegrityError("Decision winner is not eligible")
        if proposed_topic is not None and normalize_topic(proposed_topic) != candidate.normalized_topic:
            raise MemoryIntegrityError("Legacy topic conflicts with the persisted recommendation")
        return candidate.topic
