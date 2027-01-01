"""Offline-capable public-source adapters.

Adapters parse injected payloads. They never perform network I/O themselves; a
caller must explicitly provide a fetcher, which makes tests and dry runs safe.
"""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable
from urllib.parse import urljoin

from src.intelligence.normalization import normalize_topic, topic_terms
from src.memory.models import Provenance, SourceObservation

Fetcher = Callable[[str, float], Any]


def _utc(value: datetime | None = None) -> datetime:
    value = value or datetime.now(timezone.utc)
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _stable_id(source_id: str, title: str, url: str | None) -> str:
    import hashlib
    return f"obs-{hashlib.sha256(f'{source_id}|{url or title}'.encode()).hexdigest()[:24]}"


@dataclass
class SourceAdapterResult:
    source_id: str
    status: str
    observations: list[SourceObservation]
    error: str | None = None
    retry_after_seconds: int | None = None


class RSSAdapter:
    source_kind = "rss"

    def __init__(self, source_id: str, source_name: str, url: str, reliability: float = 0.7, timeout: float = 10.0) -> None:
        self.source_id, self.source_name, self.url = source_id, source_name, url
        self.reliability, self.timeout = reliability, timeout

    def _observation(self, title: str, summary: str, published: datetime | None, item_url: str | None, checked_at: datetime, status: str = "ok") -> SourceObservation:
        published = _utc(published or checked_at)
        return SourceObservation(
            record_id=_stable_id(self.source_id, title, item_url),
            provenance=Provenance(source_id=self.source_id, source_name=self.source_name, source_url=item_url or self.url, observed_at=published, method="offline_rss_parse"),
            source_kind=self.source_kind, title=title.strip() or "untitled", summary=summary.strip() or title.strip() or "empty item",
            topic_terms=topic_terms(title, summary), first_seen_at=published, last_checked_at=checked_at,
            retrieval_status=status, source_reliability=self.reliability,
        )

    def parse(self, xml_text: str, checked_at: datetime | None = None) -> list[SourceObservation]:
        checked_at = _utc(checked_at)
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            return [self._observation("source retrieval failure", str(exc), checked_at, None, checked_at, "error")]
        items = list(root.findall(".//item")) + list(root.findall(".//{http://www.w3.org/2005/Atom}entry"))
        result: list[SourceObservation] = []
        for item in items:
            def text(*names: str) -> str:
                for name in names:
                    node = item.find(name)
                    if node is not None and node.text:
                        return node.text
                return ""
            link_node = item.find("link")
            if link_node is None:
                link_node = item.find("{http://www.w3.org/2005/Atom}link")
            item_url = (link_node.text.strip() if link_node is not None and link_node.text else None) or (link_node.attrib.get("href") if link_node is not None else None)
            published_text = text("pubDate", "published", "updated", "{http://www.w3.org/2005/Atom}published", "{http://www.w3.org/2005/Atom}updated")
            published = None
            if published_text:
                try:
                    published = parsedate_to_datetime(published_text)
                except (TypeError, ValueError, OverflowError):
                    try:
                        published = datetime.fromisoformat(published_text.replace("Z", "+00:00"))
                    except ValueError:
                        published = None
            result.append(self._observation(text("title", "{http://www.w3.org/2005/Atom}title"), text("description", "summary", "{http://www.w3.org/2005/Atom}summary"), published, item_url, checked_at))
        return result

    def collect(self, fetcher: Fetcher, checked_at: datetime | None = None) -> SourceAdapterResult:
        checked_at = _utc(checked_at)
        try:
            response = fetcher(self.url, self.timeout)
            status, body = response if isinstance(response, tuple) else (200, response)
            if status == 429:
                return SourceAdapterResult(self.source_id, "rate_limited", [], "rate limited", 60)
            if status >= 400:
                return SourceAdapterResult(self.source_id, "error", [], f"HTTP {status}")
            observations = self.parse(str(body), checked_at)
            return SourceAdapterResult(self.source_id, "ok" if observations else "empty", observations)
        except TimeoutError:
            return SourceAdapterResult(self.source_id, "error", [], "timeout")
        except Exception as exc:
            return SourceAdapterResult(self.source_id, "error", [], type(exc).__name__)


class YouTubeRSSAdapter(RSSAdapter):
    source_kind = "youtube_rss"


class RedditAdapter:
    source_kind = "reddit_public"

    def __init__(self, source_id: str, source_name: str, url: str, reliability: float = 0.6, timeout: float = 10.0) -> None:
        self.source_id, self.source_name, self.url = source_id, source_name, url
        self.reliability, self.timeout = reliability, timeout

    def parse(self, payload: dict[str, Any] | str, checked_at: datetime | None = None) -> list[SourceObservation]:
        checked_at = _utc(checked_at)
        data = json.loads(payload) if isinstance(payload, str) else payload
        result: list[SourceObservation] = []
        for child in data.get("data", {}).get("children", []):
            item = child.get("data", {})
            title = str(item.get("title") or "untitled")
            permalink = item.get("permalink") or item.get("url")
            published = datetime.fromtimestamp(float(item.get("created_utc", checked_at.timestamp())), timezone.utc)
            summary = str(item.get("selftext") or title)
            result.append(SourceObservation(record_id=_stable_id(self.source_id, title, permalink), provenance=Provenance(source_id=self.source_id, source_name=self.source_name, source_url=urljoin("https://www.reddit.com", permalink) if permalink and permalink.startswith("/") else permalink or self.url, observed_at=published, method="offline_reddit_parse"), source_kind=self.source_kind, title=title, summary=summary, topic_terms=topic_terms(title, summary), first_seen_at=published, last_checked_at=checked_at, source_reliability=self.reliability))
        return result

    def collect(self, fetcher: Fetcher, checked_at: datetime | None = None) -> SourceAdapterResult:
        checked_at = _utc(checked_at)
        try:
            response = fetcher(self.url, self.timeout)
            status, body = response if isinstance(response, tuple) else (200, response)
            if status == 429:
                return SourceAdapterResult(self.source_id, "rate_limited", [], "rate limited", 60)
            if status >= 400:
                return SourceAdapterResult(self.source_id, "error", [], f"HTTP {status}")
            observations = self.parse(body, checked_at)
            return SourceAdapterResult(self.source_id, "ok" if observations else "empty", observations)
        except TimeoutError:
            return SourceAdapterResult(self.source_id, "error", [], "timeout")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return SourceAdapterResult(self.source_id, "error", [], type(exc).__name__)
        except Exception as exc:
            return SourceAdapterResult(self.source_id, "error", [], type(exc).__name__)
