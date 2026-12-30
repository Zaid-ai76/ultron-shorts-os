"""Scout Agent: collects trending story signals from Google Trends RSS, Reddit JSON, and YouTube RSS.

Saves scored candidates to `output/trends.json` and optionally upserts them into
Supabase table `trends` when `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are set.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests

from agents.config import (
    OUTPUT_DIR,
    TRENDS_PATH,
    ChannelConfig,
    get_supabase_config,
    load_channel_config,
    utc_now_iso,
)
from agents.telemetry import emit_event

USER_AGENT = "ultron-shorts-os/2.0 (CLIPS OF STORY; educational storytelling research)"

UNSAFE_KEYWORDS = {
    "nsfw", "porn", "sex", "murder", "suicide", "terror", "bomb", "riot", "war",
    "crypto", "forex", "stock tip", "trading", "election", "politics", "bjp", "congress",
    "death", "killed", "shooting", "drug", "scam",
}

STORY_BOOST_KEYWORDS = {
    "story", "funny", "chai", "tea", "street", "friend", "boss", "office", "college",
    "shop", "money", "bill", "trick", "hack", "discount", "free", "wait", "twist",
    "shocked", "mistake", "clever", "smart", "neighbour", "neighbor", "uncle", "aunty",
    "auto", "metro", "train", "food", "cricket", "festival", "phone", "wifi", "rent",
    "bargain", "deal", "indian", "jugaad", "life", "why", "secret", "truth",
}


def _is_safe_title(title: str) -> bool:
    low = title.lower()
    return not any(word in low for word in UNSAFE_KEYWORDS)


def _score_candidate(title: str, source: str, extra_score: int = 0) -> int:
    low = title.lower()
    score = 45 + extra_score

    if source.startswith("google_trends"):
        score += 18
    elif source.startswith("reddit"):
        score += 14
    elif source == "youtube_rss":
        score += 8

    hits = sum(1 for kw in STORY_BOOST_KEYWORDS if kw in low)
    score += min(24, hits * 6)

    word_count = len(title.split())
    if 3 <= word_count <= 12:
        score += 10
    elif word_count > 20:
        score -= 8

    return max(0, min(100, score))


def _normalize_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _fetch_google_trends_rss(geo: str = "IN", limit: int = 12) -> list[dict[str, Any]]:
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    results: list[dict[str, Any]] = []
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        for item in root.findall(".//item")[:limit]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not title or not _is_safe_title(title):
                continue
            results.append(
                {
                    "title": title,
                    "source": f"google_trends_{geo.lower()}",
                    "url": link,
                    "score": _score_candidate(title, f"google_trends_{geo.lower()}"),
                    "captured_at": utc_now_iso(),
                }
            )
    except Exception as exc:
        print(f"[scout] Google Trends RSS ({geo}) skipped: {exc}")
    return results


def _fetch_reddit_json(subreddit: str, limit: int = 12) -> list[dict[str, Any]]:
    url = f"https://www.reddit.com/r/{subreddit}/hot.json?limit={limit}"
    results: list[dict[str, Any]] = []
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12)
        resp.raise_for_status()
        children = resp.json().get("data", {}).get("children", [])
        for child in children:
            post = child.get("data", {})
            if post.get("over_18") or post.get("stickied"):
                continue
            title = str(post.get("title", "")).strip()
            if not title or not _is_safe_title(title):
                continue
            ups = int(post.get("ups", 0))
            ups_boost = min(15, ups // 500)
            permalink = post.get("permalink", "")
            results.append(
                {
                    "title": title[:140],
                    "source": f"reddit_r_{subreddit.lower()}",
                    "url": f"https://www.reddit.com{permalink}" if permalink else "",
                    "score": _score_candidate(title, f"reddit_r_{subreddit.lower()}", extra_score=ups_boost),
                    "captured_at": utc_now_iso(),
                }
            )
    except Exception as exc:
        print(f"[scout] Reddit r/{subreddit} skipped: {exc}")
    return results


def _fetch_youtube_rss(channel_id: str, limit: int = 8) -> list[dict[str, Any]]:
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    results: list[dict[str, Any]] = []
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=12)
        resp.raise_for_status()
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        root = ET.fromstring(resp.text)
        for entry in root.findall("atom:entry", ns)[:limit]:
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            link = link_el.attrib.get("href", "") if link_el is not None else ""
            if not title:
                continue
            results.append(
                {
                    "title": title,
                    "source": "youtube_rss",
                    "url": link,
                    "score": _score_candidate(title, "youtube_rss"),
                    "captured_at": utc_now_iso(),
                    "is_own_channel": True,
                }
            )
    except Exception as exc:
        print(f"[scout] YouTube RSS ({channel_id}) skipped: {exc}")
    return results


def _upsert_supabase_trends(candidates: list[dict[str, Any]], channel_id: str) -> None:
    cfg = get_supabase_config()
    if not cfg or not candidates:
        return
    url, service_key = cfg
    endpoint = f"{url}/rest/v1/trends?on_conflict=trend_key"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    rows = [
        {
            "trend_key": _normalize_key(c["title"])[:120],
            "channel_id": channel_id,
            "title": c["title"],
            "source": c["source"],
            "url": c.get("url", ""),
            "score": int(c["score"]),
            "captured_at": c["captured_at"],
        }
        for c in candidates[:25]
        if _normalize_key(c["title"])
    ]
    try:
        resp = requests.post(endpoint, headers=headers, json=rows, timeout=10)
        if not resp.ok:
            print(f"[scout] Warning: Supabase trends upsert failed ({resp.status_code}): {resp.text[:200]}")
    except Exception as exc:
        print(f"[scout] Warning: Supabase trends unreachable ({exc})")


def run_scout(cfg: ChannelConfig | None = None, run_id: str | None = None) -> dict[str, Any]:
    """Collect, score, deduplicate, and persist trending candidates to output/trends.json."""
    cfg = cfg or load_channel_config()
    emit_event("scout", "started", f"Scanning trends for {cfg.channel_handle}", run_id=run_id)

    raw_items: list[dict[str, Any]] = []
    raw_items.extend(_fetch_google_trends_rss("IN"))
    if len(raw_items) < 5:
        raw_items.extend(_fetch_google_trends_rss("US"))
    raw_items.extend(_fetch_reddit_json("india"))
    raw_items.extend(_fetch_reddit_json("AskReddit"))
    own_videos = _fetch_youtube_rss(cfg.channel_id)

    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for item in sorted(raw_items, key=lambda x: x["score"], reverse=True):
        key = _normalize_key(item["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append(item)

    payload: dict[str, Any] = {
        "captured_at": utc_now_iso(),
        "channel_id": cfg.channel_id,
        "candidate_count": len(candidates),
        "candidates": candidates[:30],
        "own_channel_recent": own_videos,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    TRENDS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _upsert_supabase_trends(candidates, cfg.channel_id)

    emit_event(
        "scout",
        "completed",
        f"Collected {len(candidates)} scored trend candidates and {len(own_videos)} own-channel RSS items.",
        run_id=run_id,
        meta={"candidate_count": len(candidates), "top_score": candidates[0]["score"] if candidates else 0},
    )
    print(f"[scout] Saved {len(candidates[:30])} trend candidates -> {TRENDS_PATH}")
    return payload


if __name__ == "__main__":
    run_scout()
