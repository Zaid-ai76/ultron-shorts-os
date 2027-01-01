"""Deterministic topic normalization and cross-source clustering."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from hashlib import sha256

from src.memory.models import SourceObservation

_STOPWORDS = {"a", "an", "and", "are", "for", "from", "in", "of", "on", "the", "to", "why", "what", "how"}


def normalize_text(value: str) -> str:
    tokens = re.findall(r"[\w]+", value.casefold())
    return " ".join(token for token in tokens if token not in _STOPWORDS)


def normalize_topic(title: str, summary: str = "") -> str:
    return normalize_text(title) or normalize_text(summary) or "unknown-topic"


def topic_terms(title: str, summary: str = "") -> list[str]:
    return sorted(set(normalize_text(f"{title} {summary}").split()))


def observation_content_key(title: str, summary: str = "") -> str:
    value = f"{normalize_text(title)}|{normalize_text(summary)}"
    return sha256(value.encode("utf-8")).hexdigest()


def token_similarity(left: str, right: str) -> float:
    a, b = set(normalize_text(left).split()), set(normalize_text(right).split())
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class ObservationCluster:
    normalized_topic: str
    observations: list[SourceObservation] = field(default_factory=list)
    content_keys: set[str] = field(default_factory=set)
    source_ids: set[str] = field(default_factory=set)


def cluster_observations(observations: list[SourceObservation], similarity_threshold: float = 0.72) -> list[ObservationCluster]:
    clusters: list[ObservationCluster] = []
    for observation in observations:
        key = normalize_topic(observation.title, observation.summary)
        match = next((cluster for cluster in clusters if cluster.normalized_topic == key or token_similarity(key, cluster.normalized_topic) >= similarity_threshold), None)
        if match is None:
            match = ObservationCluster(key)
            clusters.append(match)
        match.observations.append(observation)
        match.content_keys.add(observation_content_key(observation.title, observation.summary))
        match.source_ids.add(observation.provenance.source_id)
    return clusters
