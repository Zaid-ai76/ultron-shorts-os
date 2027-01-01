import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from src.intelligence.opportunities import CandidateEvidence, FactorEvidence, OpportunityEngine, OpportunityScoringConfig
from src.memory.models import AnalyticsObservation, EvidenceLevel, SourceObservation, TopicCandidate
from src.memory.store import CreativeMemoryStore, MemoryIntegrityError
from src.memory.store import DuplicateMemoryRecord, record_fingerprint


NOW = datetime(2027, 1, 2, tzinfo=timezone.utc)


def make_candidate(record_id: str, topic: str, source_id: str = "source-a") -> TopicCandidate:
    return TopicCandidate(record_id=record_id, provenance={"source_id": "fixture", "source_name": "Fixture", "method": "fixture"}, topic=topic, normalized_topic=topic.casefold(), source_observation_ids=[source_id, "source-b"], evidence_ids=[source_id, "source-b", "analytics-a"])


def make_evidence(*, audience_level: EvidenceLevel = EvidenceLevel.measured, audience_value: float | None = 80.0, confidence: float = 0.9, source_coverage: int = 3, freshness: float = 90.0, base: float = 80.0) -> CandidateEvidence:
    factors = {
        "trend_momentum": FactorEvidence(base, ("source-a",), EvidenceLevel.derived, confidence, "Momentum from watchlist measurements"),
        "audience_demand": FactorEvidence(audience_value, ("analytics-a",), audience_level, confidence, "Measured channel demand", measurement_target=125) if audience_value is not None else FactorEvidence.unknown("No channel analytics"),
        "competition_gap": FactorEvidence(base, ("source-a",), EvidenceLevel.derived, confidence, "Transparent saturation proxy"),
        "originality_potential": FactorEvidence(base, ("source-a",), EvidenceLevel.estimated, confidence, "Fixture creative assessment"),
        "storytelling_potential": FactorEvidence(base, ("source-a",), EvidenceLevel.estimated, confidence, "Hindi story assessment"),
        "production_feasibility": FactorEvidence(base, ("source-a",), EvidenceLevel.estimated, confidence, "Balanced profile assessment"),
        "retention_potential": FactorEvidence(base, ("source-a",), EvidenceLevel.estimated, confidence, "Hook/retention assessment"),
    }
    return CandidateEvidence(factors=factors, source_coverage=source_coverage, trend_freshness=freshness)


class OpportunityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = CreativeMemoryStore(Path(directory.name))
        for suffix in ("a", "b"):
            self.store.append(SourceObservation(record_id=f"source-{suffix}", provenance={"source_id": f"fixture-{suffix}", "source_name": f"Fixture {suffix}", "method": "fixture"}, source_kind="rss", title=f"Evidence {suffix}", summary="Fixture observation"))
        self.store.append(AnalyticsObservation(record_id="analytics-a", provenance={"source_id": "fixture-analytics", "source_name": "Fixture Analytics", "method": "fixture"}, platform="youtube", metric="views", value=100, run_id="video-a", observed_at=NOW))
        self.engine = OpportunityEngine(store=self.store)

    def test_default_weights_are_configured_and_sum_to_one(self):
        config = OpportunityScoringConfig()
        self.assertAlmostEqual(sum(config.weights.values()), 1.0)
        self.assertEqual(config.weights["trend_momentum"], 0.20)
        with self.assertRaises(ValueError):
            OpportunityScoringConfig(weights={"trend_momentum": 1.0})

    def test_weighted_score_keeps_confidence_separate(self):
        engine = self.engine
        candidate = make_candidate("candidate-a", "Moon mystery")
        evaluation = engine.score_candidate(candidate, make_evidence(base=80), decision_time=NOW)
        self.assertAlmostEqual(evaluation.score.total_score, 80.0)
        self.assertLessEqual(evaluation.score.overall_confidence, 1.0)
        self.assertAlmostEqual(evaluation.score.uncertainty, 1.0 - evaluation.score.overall_confidence)
        self.assertTrue(evaluation.score.eligible)
        self.assertTrue(all(component.explanation for component in evaluation.score.components.values()))

    def test_ranking_is_deterministic_and_explains_recommendation(self):
        engine = self.engine
        candidates = [make_candidate("c1", "Topic one"), make_candidate("c2", "Topic two"), make_candidate("c3", "Topic three")]
        evidence = {"c1": make_evidence(base=70), "c2": make_evidence(base=90), "c3": make_evidence(base=80)}
        evaluations, decision = engine.evaluate(candidates, evidence, decision_time=NOW)
        self.assertEqual(decision.status, "RECOMMEND")
        self.assertEqual(decision.recommended_candidate_id, "c2")
        self.assertEqual(decision.ranked_candidate_ids, ["c2", "c3", "c1"])
        self.assertIn("Topic two", decision.recommendation_explanation)
        again, same_decision = engine.evaluate(candidates, evidence, decision_time=NOW)
        self.assertEqual([item.score.total_score for item in evaluations], [item.score.total_score for item in again])
        self.assertEqual(decision.ranked_candidate_ids, same_decision.ranked_candidate_ids)

    def test_missing_audience_is_unknown_and_blocks_winner(self):
        engine = self.engine
        candidate = make_candidate("c1", "Unknown audience")
        evidence = make_evidence(audience_value=None, audience_level=EvidenceLevel.unknown)
        evaluations, decision = engine.evaluate([candidate], {"c1": evidence}, decision_time=NOW)
        score = evaluations[0].score
        self.assertEqual(score.components["audience_demand"].evidence_level, EvidenceLevel.unknown)
        self.assertIn("measured_channel_audience", score.missing_evidence)
        self.assertEqual(decision.status, "NEEDS_MORE_EVIDENCE")
        self.assertIsNone(decision.recommended_candidate_id)

    def test_stale_and_duplicate_topics_are_rejected(self):
        engine = self.engine
        candidates = [make_candidate("c1", "Same topic"), make_candidate("c2", "Same topic"), make_candidate("c3", "Old topic")]
        evidence = {"c1": make_evidence(), "c2": make_evidence(), "c3": make_evidence(freshness=10)}
        evaluations, decision = engine.evaluate(candidates, evidence, decision_time=NOW)
        by_id = {item.candidate.record_id: item.score for item in evaluations}
        self.assertIn("duplicate_topic", by_id["c2"].rejection_reasons)
        self.assertIn("stale_topic", by_id["c3"].rejection_reasons)
        self.assertEqual(decision.recommended_candidate_id, "c1")

    def test_low_confidence_requires_more_evidence(self):
        engine = self.engine
        candidate = make_candidate("c1", "Low confidence")
        evaluations, decision = engine.evaluate([candidate], {"c1": make_evidence(confidence=0.2)}, decision_time=NOW)
        self.assertIn("low_confidence", evaluations[0].score.rejection_reasons)
        self.assertEqual(decision.status, "NEEDS_MORE_EVIDENCE")

    def test_missing_invalid_and_wrong_type_support(self):
        candidate = make_candidate("c1", "Topic")
        for refs in ((), ("missing",), ("source-a",)):
            with self.subTest(refs=refs):
                evidence = make_evidence()
                factors = dict(evidence.factors)
                factors["audience_demand"] = replace(factors["audience_demand"], evidence_ids=refs)
                evaluation = self.engine.score_candidate(candidate, replace(evidence, factors=factors))
                self.assertFalse(evaluation.score.eligible)

    def test_unknown_rejects_numeric_values_and_confidence(self):
        with self.assertRaises(ValueError):
            FactorEvidence(0, evidence_level=EvidenceLevel.unknown)
        with self.assertRaises(ValueError):
            FactorEvidence(None, evidence_level=EvidenceLevel.unknown, confidence=0.9)

    def test_measured_zero_is_distinct_from_unknown(self):
        self.store.append(AnalyticsObservation(record_id="zero", platform="youtube", metric="views", value=0,
            run_id="video-zero", observed_at=NOW, provenance={"source_id": "youtube", "source_name": "YouTube", "method": "fixture"}))
        candidate = make_candidate("c1", "Topic").model_copy(update={"evidence_ids": ["source-a", "source-b", "zero"]})
        evidence = make_evidence()
        factors = dict(evidence.factors)
        factors["audience_demand"] = replace(factors["audience_demand"], value=0, evidence_ids=("zero",))
        zero = self.engine.score_candidate(candidate, replace(evidence, factors=factors))
        unknown = self.engine.score_candidate(candidate, make_evidence(audience_value=None, audience_level=EvidenceLevel.unknown))
        self.assertTrue(zero.score.eligible)
        self.assertEqual(zero.score.components["audience_demand"].evidence_level, EvidenceLevel.measured)
        self.assertFalse(unknown.score.eligible)

    def test_measured_value_must_match_stored_analytics(self):
        evidence = make_evidence()
        factors = dict(evidence.factors)
        factors["audience_demand"] = replace(factors["audience_demand"], value=99)
        result = self.engine.score_candidate(make_candidate("c1", "Topic"), replace(evidence, factors=factors))
        self.assertFalse(result.score.eligible)
        self.assertIn("audience_measurement_mismatch", result.score.missing_evidence)

    def test_coverage_uses_distinct_source_identities(self):
        self.store.append(SourceObservation(record_id="source-repeat", provenance={"source_id": "fixture-a", "source_name": "Fixture a", "method": "fixture"}, source_kind="rss", title="Repeat", summary="Another observation"))
        candidate = make_candidate("c1", "Topic").model_copy(update={"source_observation_ids": ["source-a", "source-a", "source-repeat"]})
        evaluation = self.engine.score_candidate(candidate, make_evidence(source_coverage=999))
        self.assertEqual(evaluation.score.source_coverage, 1)
        self.assertFalse(evaluation.score.eligible)

    def test_ineligible_candidates_cannot_win(self):
        candidate = make_candidate("c1", "Topic")
        for update in ({"status": "expired"}, {"status": "rejected"}, {"historical": True}):
            with self.subTest(update=update):
                result = self.engine.score_candidate(candidate.model_copy(update=update), make_evidence())
                self.assertFalse(result.score.eligible)
        self.assertTrue(self.engine.score_candidate(candidate, make_evidence()).score.eligible)

    def test_decision_classification_and_ties(self):
        candidate = make_candidate("c1", "Topic")
        self.assertEqual(self.engine.evaluate([])[1].status, "NO_ELIGIBLE_CANDIDATES")
        self.assertEqual(self.engine.evaluate([candidate])[1].status, "NEEDS_MORE_EVIDENCE")
        self.assertEqual(self.engine.evaluate([candidate], {"c1": make_evidence(freshness=1)})[1].status, "NO_ELIGIBLE_CANDIDATES")
        candidates = [make_candidate("c2", "Beta"), make_candidate("c1", "Alpha")]
        evidence = {c.record_id: make_evidence() for c in candidates}
        self.assertEqual(self.engine.evaluate(candidates, evidence)[1].ranked_candidate_ids, ["c1", "c2"])
        self.assertEqual(self.engine.evaluate(candidates[::-1], evidence)[1].ranked_candidate_ids, ["c1", "c2"])

    def test_score_and_decision_reject_contradictions(self):
        candidate = make_candidate("c1", "Topic")
        scores, decision = self.engine.evaluate([candidate], {"c1": make_evidence()})
        value = scores[0].score.model_dump()
        value["total_score"] = 1
        with self.assertRaises(ValidationError):
            type(scores[0].score).model_validate(value)
        value = decision.model_dump()
        value["status"] = "NO_ELIGIBLE_CANDIDATES"
        with self.assertRaises(ValidationError):
            type(decision).model_validate(value)

    def test_same_second_decisions_and_batch_reload(self):
        candidate = self.store.append(make_candidate("c1", "Topic"))
        args = ([candidate], {"c1": make_evidence()})
        first, decision = self.engine.evaluate(*args, decision_time=NOW)
        second, other = self.engine.evaluate(*args, decision_time=NOW)
        self.assertNotEqual(decision.record_id, other.record_id)
        self.engine.persist(self.store, first, decision)
        self.engine.persist(self.store, second, other)
        self.assertEqual(type(decision).model_validate(self.store.get(decision.record_id)).status, "RECOMMEND")
        with self.assertRaises(DuplicateMemoryRecord):
            self.engine.persist(self.store, first, decision)

    def test_wrong_typed_decision_reference_rolls_back(self):
        candidate = self.store.append(make_candidate("c1", "Topic"))
        scores, decision = self.engine.evaluate([candidate], {"c1": make_evidence()}, decision_time=NOW)
        bad = decision.model_copy(update={"opportunity_score_ids": ["source-a"]})
        with self.assertRaises(MemoryIntegrityError):
            self.engine.persist(self.store, scores, bad)
        self.assertIsNone(self.store.get(scores[0].score.record_id))
        self.assertIsNotNone(self.store.get("source-a"))

    def test_write_failure_and_pending_recovery(self):
        from agents.storage import write_json
        import json
        candidate = self.store.append(make_candidate("c1", "Topic"))
        scores, decision = self.engine.evaluate([candidate], {"c1": make_evidence()}, decision_time=NOW)
        def fail_decision(path, value):
            if isinstance(value, dict) and value.get("record_type") == "opportunity_decision":
                raise OSError("simulated write failure")
            write_json(path, value)
        with patch("src.memory.store.write_json", side_effect=fail_decision):
            with self.assertRaises(MemoryIntegrityError):
                self.engine.persist(self.store, scores, decision)
        self.assertIsNone(self.store.get(scores[0].score.record_id))
        score = self.store.append(scores[0].score)
        self.store.journal.write_text(json.dumps([{"type": score.record_type, "id": score.record_id, "hash": record_fingerprint(score)}]), encoding="utf-8")
        self.assertIsNone(self.store.get(score.record_id))
        self.assertIsNotNone(self.store.get(candidate.record_id))

    def test_persistence_preserves_provenance_and_rejects_invalid_references(self):
        store = self.store
        source = store.get("source-a")
        candidate = make_candidate("c1", "Evidence topic")
        store.append(candidate)
        engine = self.engine
        evaluations, decision = engine.evaluate([candidate], {candidate.record_id: make_evidence()}, decision_time=NOW)
        scores, stored_decision = engine.persist(store, evaluations, decision)
        self.assertEqual(scores[0].topic_candidate_id, candidate.record_id)
        self.assertEqual(set(stored_decision.evidence_ids), {source["record_id"], "source-b", "analytics-a"})
        bad_candidate = make_candidate("bad", "Bad")
        bad_eval = engine.score_candidate(bad_candidate, make_evidence(), decision_time=NOW)
        with self.assertRaises(MemoryIntegrityError):
            store.append(bad_eval.score)

    def test_historical_state_is_not_an_input_to_selection(self):
        engine = self.engine
        candidates = [make_candidate("new-a", "Independent topic A"), make_candidate("new-b", "Independent topic B")]
        evaluations, decision = engine.evaluate(candidates, {"new-a": make_evidence(base=85), "new-b": make_evidence(base=75)}, decision_time=NOW)
        self.assertEqual(decision.recommended_candidate_id, "new-a")
        self.assertNotIn("active_arc", evaluations[0].candidate.model_dump())


if __name__ == "__main__":
    unittest.main()
