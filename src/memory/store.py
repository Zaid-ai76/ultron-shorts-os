"""Append-only creative memory storage and read-only historical access."""

from __future__ import annotations

import json
import logging
import os
import shutil
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, TypeVar

from agents.storage import write_json
from src.memory.models import (
    AnalyticsObservation,
    CreativeConcept,
    HistoricalArc,
    HistoricalLessons,
    HistoricalSeriesBible,
    MemoryRecord,
    LearningRecord,
    OpportunityScore,
    OpportunityDecision,
    Prediction,
    ProductionRun,
    SourceObservation,
    Storyboard,
    TopicCandidate,
    TrendSignal,
    TrendWatchlistEntry,
)


RecordT = TypeVar("RecordT", bound=MemoryRecord)
logger = logging.getLogger(__name__)
RECORD_TYPES = {
    "source_observation": SourceObservation,
    "trend_signal": TrendSignal,
    "trend_watchlist_entry": TrendWatchlistEntry,
    "topic_candidate": TopicCandidate,
    "opportunity_score": OpportunityScore,
    "opportunity_decision": OpportunityDecision,
    "creative_concept": CreativeConcept,
    "storyboard": Storyboard,
    "production_run": ProductionRun,
    "analytics_observation": AnalyticsObservation,
    "prediction": Prediction,
    "learning_record": LearningRecord,
    "historical_arc": HistoricalArc,
    "historical_series_bible": HistoricalSeriesBible,
    "historical_lessons": HistoricalLessons,
}


class MemoryIntegrityError(RuntimeError):
    """Memory data failed duplicate or referential-integrity validation."""


class DuplicateMemoryRecord(MemoryIntegrityError):
    """A record ID or content fingerprint already exists."""


class UnsupportedMemoryRecord(MemoryIntegrityError):
    """A stored record has an unknown type or schema version."""


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def record_fingerprint(record: MemoryRecord) -> str:
    value = record.model_dump(mode="json")
    value.pop("record_id", None)
    value.pop("created_at", None)
    value.pop("content_hash", None)
    provenance = value.get("provenance")
    if isinstance(provenance, dict):
        provenance.pop("collected_at", None)
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


class CreativeMemoryStore:
    """Store new memory records outside existing historical production JSON."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.records_root = self.root / "records"
        self.backups_root = self.root / "backups"
        self.journal = self.root / ".pending-transaction.json"

    @contextmanager
    def _locked(self):
        """Serialize store operations across processes, including crash recovery."""
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".memory.lock").open("a+b") as stream:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                if stream.read(1) == b"":
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                self._recover_pending()
                yield
            finally:
                if os.name == "nt":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def _recover_pending(self) -> None:
        if not self.journal.exists():
            return
        try:
            entries = json.loads(self.journal.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                raise ValueError("Invalid transaction journal")
            for entry in reversed(entries):
                kind, record_id, fingerprint = entry["type"], entry["id"], entry["hash"]
                if kind not in RECORD_TYPES or Path(record_id).name != record_id:
                    raise ValueError("Invalid transaction entry")
                path = self.records_root / kind / f"{record_id}.json"
                if path.exists():
                    value = json.loads(path.read_text(encoding="utf-8"))
                    record = RECORD_TYPES[kind].model_validate(value)
                    if record.content_hash != fingerprint or record_fingerprint(record) != fingerprint:
                        raise ValueError(f"Transaction record changed: {record_id}")
                    path.unlink()
            self.journal.unlink()
            logger.warning("Recovered an interrupted memory transaction")
        except Exception as exc:
            raise MemoryIntegrityError(f"Transaction recovery failed; journal retained at {self.journal}") from exc

    def _path(self, record: MemoryRecord) -> Path:
        record_type = str(getattr(record, "record_type", "unknown"))
        return self.records_root / record_type / f"{record.record_id}.json"

    def _iter_records(self) -> list[dict[str, Any]]:
        if not self.records_root.exists():
            return []
        values: list[dict[str, Any]] = []
        for path in sorted(self.records_root.glob("*/*.json")):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise MemoryIntegrityError(f"Corrupted memory record: {path}") from exc
            if not isinstance(value, dict) or not value.get("record_type"):
                raise MemoryIntegrityError(f"Invalid stored memory envelope: {path}")
            model = RECORD_TYPES.get(str(value.get("record_type")))
            if model is None:
                raise UnsupportedMemoryRecord(f"Unsupported memory record type: {value.get('record_type')}")
            try:
                model.model_validate(value)
            except Exception as exc:
                raise MemoryIntegrityError(f"Invalid memory record: {path}") from exc
            values.append(value)
        return values

    def _validate_references(self, record: MemoryRecord) -> None:
        indexed = {str(item.get("record_id")): item for item in self._iter_records()}
        existing = set(indexed)
        references: list[str] = list(record.evidence_ids)
        references.extend(record.provenance.supporting_evidence_ids)
        for field in ("source_observation_ids", "historical_reference_ids", "source_record_ids", "scene_checkpoint_ids", "observation_ids", "opportunity_score_ids", "ranked_candidate_ids"):
            references.extend(str(value) for value in getattr(record, field, []) or [])
        for field in ("topic_candidate_id", "concept_id", "storyboard_id", "run_id", "target_id"):
            if field == "run_id" and isinstance(record, AnalyticsObservation):
                # Analytics run_id may be an external platform video identifier.
                continue
            value = getattr(record, field, None)
            if value:
                references.append(str(value))
        missing = sorted({reference for reference in references if reference not in existing})
        # SourceObservation provenance identifies an external source, not a local record.
        if isinstance(record, SourceObservation):
            missing = [item for item in missing if item not in {record.provenance.source_id}]
        if missing:
            raise MemoryIntegrityError(f"Broken memory references: {', '.join(missing)}")
        def require(ref: str, kinds: set[str]) -> dict[str, Any]:
            item = indexed.get(ref)
            if item is None or item.get("record_type") not in kinds:
                raise MemoryIntegrityError(f"Reference {ref} must identify one of {sorted(kinds)}")
            return item

        if isinstance(record, OpportunityScore):
            candidate = require(record.topic_candidate_id, {"topic_candidate"})
            for ref in record.evidence_ids:
                require(ref, {"source_observation", "analytics_observation", "trend_signal", "trend_watchlist_entry"})
            sources = [require(ref, {"source_observation"}) for ref in candidate["source_observation_ids"]
                       if ref in record.evidence_ids]
            if len({s["provenance"]["source_id"].strip().casefold() for s in sources}) != record.source_coverage:
                raise MemoryIntegrityError("Score source coverage does not match its sources")
            for component in record.components.values():
                for ref in component.evidence_ids:
                    if ref not in record.evidence_ids:
                        raise MemoryIntegrityError(f"Component evidence absent from score: {ref}")
            audience = record.components.get("audience_demand")
            if audience and audience.evidence_level.value == "measured":
                values = [require(ref, {"analytics_observation"}) for ref in audience.evidence_ids]
                if (not audience.measurement_target or not values
                    or any(v["platform"] != "youtube" or v["metric"] != "views" or not v["run_id"] for v in values)
                    or len({v["run_id"] for v in values}) != len(values)
                    or not set(audience.evidence_ids).issubset(set(candidate["evidence_ids"]))):
                    raise MemoryIntegrityError("Invalid measured audience references")
                expected = min(100.0, 100 * sum(v["value"] for v in values) / audience.measurement_target)
                if abs(expected - audience.value) > 0.0001:
                    raise MemoryIntegrityError("Measured audience value does not match analytics")
        if isinstance(record, OpportunityDecision):
            scores = [require(ref, {"opportunity_score"}) for ref in record.opportunity_score_ids]
            by_candidate = {score["topic_candidate_id"]: score for score in scores}
            if len(by_candidate) != len(scores):
                raise MemoryIntegrityError("Decision contains multiple scores for one candidate")
            for ref in record.ranked_candidate_ids:
                require(ref, {"topic_candidate"})
            eligible = {key for key, score in by_candidate.items() if score["eligible"]}
            if set(record.ranked_candidate_ids) != eligible:
                raise MemoryIntegrityError("Decision ranking must contain exactly its eligible scored candidates")
            expected = sorted(eligible, key=lambda key: (
                -by_candidate[key]["total_score"],
                require(key, {"topic_candidate"})["normalized_topic"], key,
            ))
            if record.ranked_candidate_ids != expected:
                raise MemoryIntegrityError("Decision ranking does not match score order")
            if record.recommended_candidate_id:
                require(record.recommended_candidate_id, {"topic_candidate"})
                winner = by_candidate[record.recommended_candidate_id]
                if abs(winner["overall_confidence"] - record.decision_confidence) > 1e-8:
                    raise MemoryIntegrityError("Decision confidence does not match winner")
                if winner["source_coverage"] != record.source_coverage:
                    raise MemoryIntegrityError("Decision source coverage does not match winner")
            evidence = {ref for score in scores for ref in score["evidence_ids"]}
            if set(record.evidence_ids) != evidence:
                raise MemoryIntegrityError("Decision evidence does not match its scores")

    def append(self, record: RecordT, *, validate_references: bool = True) -> RecordT:
        with self._locked():
            return self._append(record, validate_references=validate_references)

    def _append(self, record: RecordT, *, validate_references: bool = True) -> RecordT:
        record = type(record).model_validate(record.model_dump())
        path = self._path(record)
        if path.exists() or any(item["record_id"] == record.record_id for item in self._iter_records()):
            raise DuplicateMemoryRecord(f"Memory record already exists: {record.record_id}")
        fingerprint = record_fingerprint(record)
        for existing in self._iter_records():
            if existing.get("content_hash") == fingerprint and not isinstance(record, (OpportunityScore, OpportunityDecision)):
                raise DuplicateMemoryRecord(f"Duplicate memory content matches {existing.get('record_id')}")
        if validate_references:
            self._validate_references(record)
        stored = record.model_copy(update={"content_hash": fingerprint})
        write_json(path, stored.model_dump(mode="json"))
        return stored

    def append_batch(self, records: list[MemoryRecord]) -> list[MemoryRecord]:
        """Commit new records together or roll them back on failure or next access."""
        if not records:
            return []
        with self._locked():
            validated = [type(record).model_validate(record.model_dump()) for record in records]
            ids = [record.record_id for record in validated]
            existing = {item["record_id"] for item in self._iter_records()}
            if len(set(ids)) != len(ids) or existing.intersection(ids):
                raise DuplicateMemoryRecord("Batch contains an existing or repeated record ID")
            if any(Path(record.record_id).name != record.record_id for record in validated):
                raise MemoryIntegrityError("Invalid batch record ID")
            journal = [{"type": record.record_type, "id": record.record_id, "hash": record_fingerprint(record)} for record in validated]
            write_json(self.journal, journal)
            try:
                stored = [self._append(record) for record in validated]
                self.journal.unlink()
                return stored
            except Exception as exc:
                self._recover_pending()
                logger.warning("Memory batch failed and was rolled back: %s", type(exc).__name__)
                raise MemoryIntegrityError("Batch persistence failed and was rolled back") from exc

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self._locked():
            matches = [item for item in self._iter_records() if item.get("record_id") == record_id]
        if len(matches) > 1:
            raise MemoryIntegrityError(f"Duplicate record ID detected: {record_id}")
        return matches[0] if matches else None

    def find_by_content_hash(self, content_hash: str) -> dict[str, Any] | None:
        with self._locked():
            return next((item for item in self._iter_records() if item.get("content_hash") == content_hash), None)

    def list_records(self, record_type: str | None = None) -> list[dict[str, Any]]:
        with self._locked():
            values = self._iter_records()
        if record_type:
            values = [item for item in values if item.get("record_type") == record_type]
        return values

    def backup(self, record_id: str) -> Path:
        record = self.get(record_id)
        if record is None:
            raise FileNotFoundError(record_id)
        source = self.records_root / str(record["record_type"]) / f"{record_id}.json"
        destination = self.backups_root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") / source.relative_to(self.records_root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        return destination

    def restore_backup(self, backup_path: Path) -> dict[str, Any]:
        backup_path = Path(backup_path)
        if not backup_path.is_file() or self.backups_root not in backup_path.parents:
            raise MemoryIntegrityError("Backup path is outside the memory backup root")
        value = json.loads(backup_path.read_text(encoding="utf-8"))
        record_type = value.get("record_type")
        model = RECORD_TYPES.get(str(record_type))
        if model is None:
            raise UnsupportedMemoryRecord(f"Unsupported memory record type: {record_type}")
        validated = model.model_validate(value)
        destination = self._path(validated)
        write_json(destination, validated.model_dump(mode="json"))
        return validated.model_dump(mode="json")


class HistoricalMemoryReader:
    """Read-only adapter over current local historical JSON files."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = Path(output_dir)

    def _read(self, filename: str) -> dict[str, Any]:
        path = self.output_dir / filename
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise MemoryIntegrityError(f"Cannot read historical file: {path}") from exc
        if not isinstance(value, dict):
            raise MemoryIntegrityError(f"Historical file must contain an object: {path}")
        return value

    def read_arcs(self) -> HistoricalArc:
        value = self._read("story_arcs.json")
        original_id = str((value.get("active_arc") or {}).get("arc_id") or "local-story-arcs")
        return HistoricalArc(
            original_id=original_id,
            source_branch="local-story-arcs",
            provenance={"source_id": "local-output", "source_name": "local output/story_arcs.json", "method": "read_only_import"},
            payload=value,
        )

    def read_series_bible(self) -> HistoricalSeriesBible:
        value = self._read("series_bible.json")
        return HistoricalSeriesBible(
            original_id=str(value.get("arc_id") or "local-series-bible"),
            source_branch="local-series-bible",
            provenance={"source_id": "local-output", "source_name": "local output/series_bible.json", "method": "read_only_import"},
            payload=value,
        )

    def read_lessons(self) -> HistoricalLessons:
        value = self._read("lessons_learned.json")
        return HistoricalLessons(
            original_id="local-lessons-learned",
            source_branch="local-lessons-learned",
            provenance={"source_id": "local-output", "source_name": "local output/lessons_learned.json", "method": "read_only_import"},
            payload=value,
        )
