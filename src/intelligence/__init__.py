"""Offline-capable trend and audience intelligence primitives."""

from src.intelligence.audience import AudienceAvailability, AudienceIntelligence
from src.intelligence.metrics import TrendIntelligenceEngine, calculate_trend_metrics
from src.intelligence.opportunities import (
    CandidateEvidence,
    FactorEvidence,
    OpportunityEngine,
    OpportunityEvaluation,
    OpportunityScoringConfig,
)
from src.intelligence.sources import RedditAdapter, RSSAdapter, SourceAdapterResult, YouTubeRSSAdapter

__all__ = [
    "AudienceAvailability", "AudienceIntelligence", "RedditAdapter", "RSSAdapter",
    "SourceAdapterResult", "TrendIntelligenceEngine", "YouTubeRSSAdapter",
    "calculate_trend_metrics",
    "CandidateEvidence", "FactorEvidence", "OpportunityEngine", "OpportunityEvaluation", "OpportunityScoringConfig",
]
