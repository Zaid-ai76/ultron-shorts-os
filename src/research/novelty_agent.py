"""Novelty scoring worker."""

from src.research.dedup import topic_hash


def score_novelty(topic: str, used_topic_hashes: list[str]) -> dict[str, object]:
    digest = topic_hash(topic)
    return {"topic_hash": digest, "is_new": digest not in used_topic_hashes, "score": 100 if digest not in used_topic_hashes else 0}

