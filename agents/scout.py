"""Scout Agent v2.1: Global Trend Radar & Multi-Format Trend-Maker.

- Pulls Google Trends RSS for India (`IN`) and Global (`US`) plus YouTube RSS.
- Reddit `hot.json` is disabled (403 Blocked on automated requests).
- Labels every candidate with both `trend_angle` (`"riding_trend"` vs `"new_trend_format"`)
  and `format_mode` across all 5 rotated universes.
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

USER_AGENT = "ultron-shorts-os/2.1 (CLIPS OF STORY; educational storytelling research)"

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
    "bargain", "deal", "indian", "jugaad", "life", "why", "secret", "truth", "viral",
    "challenge", "price", "rule", "myth", "fact", "debate", "what if", "future",
}

# Original recurring formats spanning ALL 6 all-ages pillars ("new_trend_format")
NEW_TREND_FORMATS = [
    ("The Borrowed Umbrella That Saved Two Families", "everyday_twist_fable"),
    ("What If Everyone's Kindness Score Floated Above Them?", "what_if_scenario"),
    ("What If Internet Disappeared For 7 Days In India?", "what_if_scenario"),
    ("How One Simple Paperclip Changed Every Office Forever", "micro_documentary"),
    ("Why Do Railway Clocks All Look Identical Worldwide?", "micro_documentary"),
    ("The Missing Train Ticket: Can You Spot The Clue?", "clue_mystery_riddle"),
    ("Three Footprints On A Wet Terrace: Detective Riddle", "clue_mystery_riddle"),
    ("The Grandpa Who Left A Note In Every Library Book", "heartwarming_moment"),
    ("Ek Cup Chai Challenge: 100 Rupee Smart Test", "raju_chai_corner"),
]


def _is_safe_title(title: str) -> bool:
    low = title.lower()
    return not any(word in low for word in UNSAFE_KEYWORDS)


def _infer_format_mode(title: str) -> str:
    low = title.lower()
    if any(k in low for k in ("what if", "future", "ai ", "space", "2050", "disappear", "robot")):
        return "what_if_scenario"
    if any(k in low for k in ("how ", "why ", "history", "origin", "invent", "fact", "science", "secret")):
        return "micro_documentary"
    if any(k in low for k in ("mystery", "riddle", "clue", "missing", "spot", "detective", "solve")):
        return "clue_mystery_riddle"
    if any(k in low for k in ("kind", "grandpa", "family", "smile", "help", "saved", "heart", "mom", "dad")):
        return "heartwarming_moment"
    if any(k in low for k in ("chai", "tea", "seth", "raju", "stall", "biscuit")):
        return "raju_chai_corner"
    return "everyday_twist_fable"


def _score_candidate(title: str, source: str, trend_angle: str) -> int:
    low = title.lower()
    score = 50

    if source.startswith("google_trends_in"):
        score += 18
    elif source.startswith("google_trends_us"):
        score += 15
    elif source == "trend_maker_format":
        score += 22
    elif source == "youtube_rss":
        score += 8

    if trend_angle == "new_trend_format":
        score += 6

    hits = sum(1 for kw in STORY_BOOST_KEYWORDS if kw in low)
    score += min(20, hits * 5)

    word_count = len(title.split())
    if 3 <= word_count <= 12:
        score += 8
    elif word_count > 18:
        score -= 8

    return max(0, min(100, score))


def _normalize_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _fetch_google_trends_rss(geo: str, limit: int = 12) -> list[dict[str, Any]]:
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    source_name = f"google_trends_{geo.lower()}"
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
                    "source": source_name,
                    "trend_angle": "riding_trend",
                    "format_mode": _infer_format_mode(title),
                    "url": link,
                    "score": _score_candidate(title, source_name, "riding_trend"),
                    "captured_at": utc_now_iso(),
                }
            )
    except Exception as exc:
        print(f"[scout] Google Trends RSS ({geo}) skipped: {exc}")
    return results


def _fetch_youtube_rss(channel_id: str, limit: int = 10) -> list[dict[str, Any]]:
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
                    "trend_angle": "riding_trend",
                    "format_mode": _infer_format_mode(title),
                    "url": link,
                    "score": _score_candidate(title, "youtube_rss", "riding_trend"),
                    "captured_at": utc_now_iso(),
                    "is_own_channel": True,
                }
            )
    except Exception as exc:
        print(f"[scout] YouTube RSS ({channel_id}) skipped: {exc}")
    return results


def _build_trend_maker_candidates() -> list[dict[str, Any]]:
    return [
        {
            "title": title,
            "source": "trend_maker_format",
            "trend_angle": "new_trend_format",
            "format_mode": format_mode,
            "url": "",
            "score": _score_candidate(title, "trend_maker_format", "new_trend_format"),
            "captured_at": utc_now_iso(),
        }
        for title, format_mode in NEW_TREND_FORMATS
    ]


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
    """Collect global + India Google Trends RSS, YouTube RSS, and multi-format trend-maker concepts."""
    cfg = cfg or load_channel_config()
    emit_event("scout", "started", f"Scanning global/IN trends & multi-format ideas for {cfg.channel_handle}", run_id=run_id)

    raw_items: list[dict[str, Any]] = []
    raw_items.extend(_fetch_google_trends_rss("IN"))
    raw_items.extend(_fetch_google_trends_rss("US"))
    raw_items.extend(_build_trend_maker_candidates())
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

    riding = sum(1 for c in candidates if c.get("trend_angle") == "riding_trend")
    new_fmt = sum(1 for c in candidates if c.get("trend_angle") == "new_trend_format")
    formats_seen = sorted({c.get("format_mode", "twist_micro_drama") for c in candidates})
    emit_event(
        "scout",
        "completed",
        f"Saved {len(candidates)} candidates ({riding} riding, {new_fmt} new format) across {len(formats_seen)} formats.",
        run_id=run_id,
        meta={"candidate_count": len(candidates), "formats": formats_seen},
    )
    print(f"[scout] Saved {len(candidates[:30])} candidates ({riding} riding, {new_fmt} new format) across {formats_seen} -> {TRENDS_PATH}")
    return payload


if __name__ == "__main__":
    run_scout()
