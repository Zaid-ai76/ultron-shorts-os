import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from agents.storage import write_json
from src.memory.models import (
    CreativeConcept,
    EvidenceLevel,
    OpportunityScore,
    ScoreComponent,
    SourceObservation,
    Storyboard,
    StoryboardScene,
    TopicCandidate,
    TrendSignal,
)
from src.memory.store import CreativeMemoryStore, DuplicateMemoryRecord, HistoricalMemoryReader, MemoryIntegrityError, UnsupportedMemoryRecord


def provenance():
    return {"source_id": "rss-source", "source_name": "Fixture RSS", "method": "fixture"}


class CreativeMemoryTests(unittest.TestCase):
    def test_new_topic_candidate_does_not_require_active_arc(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CreativeMemoryStore(Path(directory))
            source = store.append(SourceObservation(
                provenance=provenance(), source_kind="rss", title="A new idea", summary="A sourced topic", topic_terms=["idea"]
            ), validate_references=False)
            candidate = store.append(TopicCandidate(
                provenance=provenance(), topic="A new idea", normalized_topic="a new idea",
                source_observation_ids=[source.record_id], evidence_ids=[source.record_id],
            ))
            self.assertTrue(candidate.record_id)
            self.assertNotIn("active_arc", candidate.model_dump())

    def test_historical_reader_is_read_only_and_preserves_branch_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_json(output / "story_arcs.json", {"active_arc": {"arc_id": "local-arc"}, "completed_arcs": []})
            write_json(output / "series_bible.json", {"arc_id": "local-arc", "title": "Historical"})
            write_json(output / "lessons_learned.json", {"run_takeaways": []})
            before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in output.iterdir()}
            reader = HistoricalMemoryReader(output)
            arc = reader.read_arcs()
            self.assertEqual(arc.original_id, "local-arc")
            self.assertTrue(arc.historical)
            self.assertFalse(arc.active_candidate)
            after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in output.iterdir()}
            self.assertEqual(before, after)

    def test_evidence_level_separation_rejects_estimated_source_observation(self):
        with self.assertRaises(ValidationError):
            SourceObservation(
                provenance=provenance(), source_kind="rss", title="Bad", summary="Bad",
                evidence_level=EvidenceLevel.estimated,
            )

    def test_schema_version_and_types_fail_safely(self):
        with self.assertRaises(ValidationError):
            SourceObservation(provenance=provenance(), source_kind="rss", title="Bad", summary="Bad", schema_version=99)
        with self.assertRaises(ValidationError):
            TopicCandidate(provenance=provenance(), topic="", normalized_topic="bad")

    def test_references_and_duplicate_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CreativeMemoryStore(Path(directory))
            source = SourceObservation(provenance=provenance(), source_kind="rss", title="Signal", summary="Signal")
            store.append(source, validate_references=False)
            with self.assertRaises(MemoryIntegrityError):
                store.append(TrendSignal(
                    provenance=provenance(), topic="Signal", signal_type="momentum", value=50,
                    source_observation_ids=["missing-source"], evidence_ids=["missing-source"],
                ))
            candidate = store.append(TopicCandidate(
                provenance=provenance(), topic="Signal", normalized_topic="signal",
                source_observation_ids=[source.record_id], evidence_ids=[source.record_id],
            ))
            with self.assertRaises(DuplicateMemoryRecord):
                store.append(candidate)
            with self.assertRaises(DuplicateMemoryRecord):
                store.append(TopicCandidate(
                    provenance=provenance(), topic="Signal", normalized_topic="signal",
                    source_observation_ids=[source.record_id], evidence_ids=[source.record_id],
                ))

    def test_storyboard_duration_and_opportunity_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CreativeMemoryStore(Path(directory))
            source = store.append(SourceObservation(provenance=provenance(), source_kind="rss", title="Story", summary="Story"), validate_references=False)
            candidate = store.append(TopicCandidate(
                provenance=provenance(), topic="Story", normalized_topic="story",
                source_observation_ids=[source.record_id], evidence_ids=[source.record_id],
            ))
            score = store.append(OpportunityScore(
                provenance=provenance(), topic_candidate_id=candidate.record_id,
                evidence_ids=[source.record_id], components={
                    "originality": ScoreComponent(value=80, weight=1, confidence=0.8, evidence_level=EvidenceLevel.derived, evidence_ids=[source.record_id])
                }, total_score=80, uncertainty=0.2, overall_confidence=0.8, source_coverage=1,
            ))
            concept = store.append(CreativeConcept(
                provenance=provenance(), topic_candidate_id=candidate.record_id, title="Story",
                premise="A fresh premise", setting="A town", hook="Wait for the twist", payoff="Kindness wins",
                evidence_ids=[score.record_id],
            ))
            scenes = [StoryboardScene(
                scene_number=i, duration_seconds=58 / 7, character_ids=[], environment="town",
                action="action", camera_direction="push in", dialogue_or_narration="Hindi line",
                emotional_tone="curious", animation_style="2d", transition="cut",
            ) for i in range(1, 8)]
            storyboard = Storyboard(
                provenance=provenance(), concept_id=concept.record_id, evidence_ids=[concept.record_id],
                target_duration_seconds=58, scenes=scenes,
            )
            self.assertAlmostEqual(sum(scene.duration_seconds for scene in storyboard.scenes), 58)

    def test_atomic_append_backup_and_restore_for_new_memory_only(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CreativeMemoryStore(Path(directory))
            record = store.append(SourceObservation(provenance=provenance(), source_kind="rss", title="Atomic", summary="Atomic"), validate_references=False)
            path = store._path(record)
            backup = store.backup(record.record_id)
            write_json(path, {**record.model_dump(mode="json"), "title": "changed"})
            restored = store.restore_backup(backup)
            self.assertEqual(restored["record_id"], record.record_id)
            self.assertEqual(json.loads(path.read_text())["title"], "Atomic")

    def test_conflict_marker_is_not_touched_by_new_memory_store(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "studio_sync_conflict.json"
            marker.write_text('{"key":"story_arcs"}', encoding="utf-8")
            before = marker.read_bytes()
            store = CreativeMemoryStore(Path(directory) / "memory")
            store.append(SourceObservation(provenance=provenance(), source_kind="fixture", title="Safe", summary="Safe"), validate_references=False)
            self.assertEqual(marker.read_bytes(), before)

    def test_corrupt_or_unsupported_stored_records_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = CreativeMemoryStore(root)
            record = store.append(SourceObservation(provenance=provenance(), source_kind="fixture", title="Stored", summary="Stored"), validate_references=False)
            path = store._path(record)
            value = json.loads(path.read_text())
            value["schema_version"] = 99
            path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(MemoryIntegrityError):
                store.list_records()
            path.write_text(json.dumps({"record_id": "x", "record_type": "future_type"}), encoding="utf-8")
            with self.assertRaises(UnsupportedMemoryRecord):
                store.list_records()


if __name__ == "__main__":
    unittest.main()
