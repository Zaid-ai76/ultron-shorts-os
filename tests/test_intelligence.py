import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.intelligence.audience import AudienceIntelligence
from src.intelligence.metrics import TrendIntelligenceEngine, calculate_trend_metrics
from src.intelligence.normalization import cluster_observations, normalize_topic
from src.intelligence.sources import RedditAdapter, RSSAdapter, YouTubeRSSAdapter
from src.memory.models import SourceObservation, TrendWatchlistEntry
from src.memory.store import CreativeMemoryStore


NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


class IntelligenceTests(unittest.TestCase):
    def test_rss_and_youtube_adapters_parse_provenance(self):
        xml = """<rss><channel><item><title>Why tiny airplane windows are round</title><description>A design explanation</description><link>https://example.test/a</link><pubDate>Fri, 01 Jan 2027 00:00:00 GMT</pubDate></item></channel></rss>"""
        observations = RSSAdapter("rss-1", "Example RSS", "https://example.test/feed").parse(xml, NOW)
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0].provenance.source_id, "rss-1")
        self.assertEqual(observations[0].retrieval_status, "ok")
        self.assertEqual(observations[0].first_seen_at, datetime(2027, 1, 1, tzinfo=timezone.utc))
        youtube = YouTubeRSSAdapter("yt-1", "YouTube", "https://youtube.test/feed").parse(xml, NOW)
        self.assertEqual(youtube[0].source_kind, "youtube_rss")

    def test_reddit_adapter_parses_public_fixture(self):
        payload = {"data": {"children": [{"data": {"title": "A surprising science fact", "selftext": "A useful explanation", "permalink": "/r/test/comments/x/post", "created_utc": NOW.timestamp()}}]}}
        values = RedditAdapter("reddit-1", "Reddit", "https://reddit.test").parse(payload, NOW)
        self.assertEqual(values[0].source_kind, "reddit_public")
        self.assertTrue(values[0].provenance.source_url.endswith("/r/test/comments/x/post"))

    def test_source_failures_are_safe_and_offline(self):
        adapter = RSSAdapter("rss-1", "Example", "https://example.test/feed")
        self.assertEqual(adapter.collect(lambda *_: (429, ""), NOW).status, "rate_limited")
        self.assertEqual(adapter.collect(lambda *_: (_ for _ in ()).throw(TimeoutError()), NOW).error, "timeout")

    def test_normalization_and_syndicated_clustering(self):
        self.assertEqual(normalize_topic("Why The Moon Is Red", ""), "moon is red")
        a = RSSAdapter("a", "A", "https://a").parse("<rss><channel><item><title>Why tiny windows are round</title><description>airplane design</description></item></channel></rss>", NOW)[0]
        b = RSSAdapter("b", "B", "https://b").parse("<rss><channel><item><title>Why tiny windows are round</title><description>airplane design</description></item></channel></rss>", NOW)[0]
        clusters = cluster_observations([a, b])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].content_keys), 1)
        self.assertEqual(len(clusters[0].source_ids), 2)

    def test_trend_metrics_and_watchlist_statuses(self):
        adapter = RSSAdapter("rss", "RSS", "https://example")
        recent = adapter.parse("<rss><channel><item><title>Rising topic</title><description>new</description></item></channel></rss>", NOW)[0]
        older = adapter.parse("<rss><channel><item><title>Rising topic</title><description>old</description></item></channel></rss>", NOW - timedelta(days=5))[0]
        cluster = cluster_observations([recent, older])[0]
        metrics = calculate_trend_metrics(cluster, NOW)
        self.assertGreaterEqual(metrics["freshness"], 0)
        self.assertIn(metrics["source_count"], (1, 2))
        with tempfile.TemporaryDirectory() as directory:
            engine = TrendIntelligenceEngine(CreativeMemoryStore(Path(directory)))
            stored, signals, watchlist = engine.persist_analysis([recent, older], NOW)
            self.assertEqual(len(stored), 2)
            self.assertTrue(signals and watchlist)
            self.assertEqual(len(engine.store.list_records("trend_signal")), 4)
            self.assertEqual(len(engine.store.list_records("trend_watchlist_entry")), 1)

    def test_audience_separates_measured_data_and_unknown(self):
        unavailable, empty = AudienceIntelligence.unavailable()
        self.assertEqual(unavailable.status, "UNKNOWN")
        self.assertEqual(empty, [])
        availability, values = AudienceIntelligence.from_youtube_response({"rows": [{"video_id": "v1", "views": 10, "average_percentage_viewed": 70.5, "made_up_metric": 99}]}, "https://youtube.test/analytics", NOW)
        self.assertTrue(availability.available)
        self.assertEqual({item.metric for item in values}, {"views", "average_percentage_viewed"})
        self.assertTrue(all(item.evidence_level.value == "measured" for item in values))

    def test_phase_a_store_references_and_duplicate_prevention(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CreativeMemoryStore(Path(directory))
            observation = RSSAdapter("rss", "RSS", "https://example").parse("<rss><channel><item><title>Unique topic</title><description>evidence</description></item></channel></rss>", NOW)[0]
            engine = TrendIntelligenceEngine(store)
            engine.persist_analysis([observation], NOW)
            engine.persist_analysis([observation], NOW)
            self.assertEqual(len(store.list_records("source_observation")), 1)
            self.assertEqual(len(store.list_records("trend_watchlist_entry")), 1)


if __name__ == "__main__":
    unittest.main()
