import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.intelligence.decision_service import IntelligenceDecisionService
from src.intelligence.metrics import TrendIntelligenceEngine
from src.intelligence.opportunities import FactorEvidence
from src.intelligence.sources import RSSAdapter
from src.memory.models import AnalyticsObservation, EvidenceLevel
from src.memory.store import CreativeMemoryStore, MemoryIntegrityError
from src.research.novelty_agent import score_novelty

NOW = datetime(2027, 1, 2, tzinfo=timezone.utc)
TOPIC = "moon mystery"


class DecisionServiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = CreativeMemoryStore(Path(directory.name))
        observations = []
        for name in ("science-a", "science-b"):
            adapter = RSSAdapter(name, name, "https://example.test/feed")
            observations.extend(adapter.parse(
                "<rss><channel><item><title>Moon mystery</title><description>Observation</description></item></channel></rss>", NOW
            ))
        _, _, watches = TrendIntelligenceEngine(self.store).persist_analysis(observations, NOW)
        self.watch = watches[0]
        self.service = IntelligenceDecisionService(self.store)
        self.assessments = {TOPIC: {
            name: FactorEvidence(75, (self.watch.record_id,), EvidenceLevel.estimated, 0.8, "Fixture creative assessment")
            for name in ("originality_potential", "storytelling_potential", "production_feasibility", "retention_potential")
        }}

    def test_offline_pipeline_persists_provenance_and_measured_zero(self):
        analytics = self.store.append(AnalyticsObservation(
            record_id="views-zero", platform="youtube", metric="views", value=0, run_id="video-1",
            observed_at=NOW, provenance={"source_id": "youtube", "source_name": "YouTube", "method": "fixture"},
        ))
        prepared, evaluations, decision = self.service.decide(
            [self.watch.record_id], now=NOW, analytics_by_topic={TOPIC: [analytics.record_id]},
            assessments_by_topic=self.assessments, views_target=100,
        )
        self.assertEqual(decision.status, "RECOMMEND")
        self.assertEqual(evaluations[0].score.components["audience_demand"].value, 0)
        self.assertIn(analytics.record_id, decision.evidence_ids)
        self.assertEqual(evaluations[0].score.source_coverage, 2)
        self.assertIsNotNone(self.store.get(decision.record_id))
        self.assertEqual(prepared.gates[prepared.candidates[0].record_id]["production"], "NOT_AUTHORIZED")

    def test_missing_analytics_remains_unknown(self):
        prepared, scores, decision = self.service.decide(
            [self.watch.record_id], now=NOW, assessments_by_topic=self.assessments
        )
        self.assertEqual(decision.status, "NEEDS_MORE_EVIDENCE")
        self.assertIsNone(scores[0].score.components["audience_demand"].value)
        self.assertEqual(scores[0].score.components["audience_demand"].evidence_level, EvidenceLevel.unknown)

    def test_duplicate_stale_and_novelty_exclusions(self):
        prepared = self.service.prepare([self.watch.record_id, self.watch.record_id], now=NOW)
        self.assertEqual(len(prepared.candidates), 1)
        stale = self.service.prepare([self.watch.record_id], now=NOW + timedelta(days=30))
        self.assertFalse(stale.candidates)
        digest = score_novelty(self.watch.topic, [])["topic_hash"]
        duplicate = self.service.prepare([self.watch.record_id], now=NOW, used_topic_hashes=[digest])
        self.assertEqual(duplicate.candidates[0].status, "rejected")

    def test_invalid_record_type_is_rejected(self):
        with self.assertRaises(MemoryIntegrityError):
            self.service.prepare([self.watch.observation_ids[0]], now=NOW)

    def test_legacy_topic_cannot_override_persisted_decision(self):
        analytics = self.store.append(AnalyticsObservation(
            platform="youtube", metric="views", value=50, run_id="video-1", observed_at=NOW,
            provenance={"source_id": "youtube", "source_name": "YouTube", "method": "fixture"},
        ))
        _, _, decision = self.service.decide(
            [self.watch.record_id], now=NOW, analytics_by_topic={TOPIC: [analytics.record_id]},
            assessments_by_topic=self.assessments, views_target=100,
        )
        self.assertEqual(self.service.require_decision_topic(decision.record_id), "Moon mystery")
        with self.assertRaises(MemoryIntegrityError):
            self.service.require_decision_topic(decision.record_id, proposed_topic="Different topic")


if __name__ == "__main__":
    unittest.main()
