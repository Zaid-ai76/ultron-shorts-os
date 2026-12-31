"""Scout Agent v6.0: Deep Multi-Domain Idea-Search + Novelty Scoring.

- Fetches India (`IN`) + Global (`US`) Google Trends RSS and YouTube RSS.
- Expands coverage with multi-domain original seed queries (paradoxes, science/history
  twists, workplace/family dilemmas, civic mysteries) across all 6 content pillars.
- Tags every item with `pillar`, `format_mode`, `trend_angle` (`riding_trend` |
  `new_trend_format`), `domain`, and `novelty_score` penalizing recent runs and
  strictly blocking forbidden motifs (e.g., schoolboy attendance premise).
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
    is_forbidden_motif,
    load_channel_config,
    utc_now_iso,
)
from agents.telemetry import emit_event
from agents.storage import write_json
from agents.coordination import run_studio_task

USER_AGENT = "ultron-shorts-os/6.0 (CLIPS OF STORY; original storytelling research)"

UNSAFE_KEYWORDS = {
    "nsfw", "porn", "sex", "murder", "suicide", "terror", "bomb", "riot", "war",
    "crypto", "forex", "stock tip", "trading", "election", "politics", "bjp", "congress",
    "death", "killed", "shooting", "drug", "scam",
}

STORY_BOOST_KEYWORDS = {
    "story", "paradox", "history", "science", "invention", "clock", "bridge", "city",
    "office", "boss", "family", "grandpa", "mystery", "riddle", "clue", "signal",
    "water", "metro", "train", "light", "map", "paper", "money", "bill", "promise",
    "twist", "what if", "why", "how", "secret", "origin", "civic", "park", "library",
    "chai", "tea", "challenge", "neighbour", "neighbor", "doctor", "engineer", "rain",
}

# Multi-domain original seed bank (paradoxes, science/history twists, workplace/family dilemmas, civic mysteries)
MULTI_DOMAIN_SEEDS: list[tuple[str, str, str]] = [
    # Paradoxes & What-If
    ("The Ship Of Theseus In One Family Kitchen", "what_if_scenario", "paradox"),
    ("What If City Traffic Lights Only Turned Green For Honest Drivers?", "what_if_scenario", "paradox"),
    ("What If Every Elevator Stopped On The Floor You Needed Most?", "what_if_scenario", "paradox"),
    ("The Two-Envelope Salary Dilemma That Tricks Smart Minds", "what_if_scenario", "paradox"),
    # Science & History Twists
    ("Why Railway Clocks Around The World Pause At 59 Seconds", "micro_documentary", "science_history"),
    ("How One Accidental Spill Created The Post-It Note Empire", "micro_documentary", "science_history"),
    ("Why Airplane Windows Have A Tiny Hole You Never Notice", "micro_documentary", "science_history"),
    ("The Forgotten Engineer Who Fixed A Leaning City Tower", "micro_documentary", "science_history"),
    # Workplace & Family Dilemmas
    ("The Midnight Bonus Memo Nobody Read Until Monday", "everyday_twist_fable", "workplace_dilemma"),
    ("The Borrowed Brass Watch Passed Between Two Neighbors", "everyday_twist_fable", "family_dilemma"),
    ("The Office Suggestion Box That Reversed Everyone's Role", "everyday_twist_fable", "workplace_dilemma"),
    ("The Grandpa Who Left A Hidden Map Inside Recipe Books", "heartwarming_moment", "family_dilemma"),
    ("The Rainy Bus Stop Where Three Strangers Shared One Secret", "heartwarming_moment", "civic_mystery"),
    # Civic Mysteries & Riddles
    ("Why Does Street Lamp Number 42 Blink Morse Code At Dusk?", "clue_mystery_riddle", "civic_mystery"),
    ("The Missing Park Bench Plaque: Three Footprints Tell The Truth", "clue_mystery_riddle", "civic_mystery"),
    ("The Sealed Time Capsule Under The Old Post Office Steps", "clue_mystery_riddle", "civic_mystery"),
    # Classic Chai Pillar (10% weight only)
    ("Ek Cup Chai Challenge: 100 Rupee Smart Math Test", "raju_chai_corner", "chai_comedy"),
]


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def _load_recent_titles(limit: int = 15) -> list[str]:
    titles: list[str] = []
    if not OUTPUT_DIR.exists():
        return titles
    for rdir in sorted(
        [p for p in OUTPUT_DIR.iterdir() if p.is_dir() and p.name.startswith("run_")],
        key=lambda p: p.name,
        reverse=True,
    )[:limit]:
        mp = rdir / "run_meta.json"
        if not mp.exists():
            continue
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
            if meta.get("topic"):
                titles.append(str(meta["topic"]))
            if meta.get("arc_title"):
                titles.append(str(meta["arc_title"]))
        except Exception:
            continue
    return titles


def _is_safe_title(title: str) -> bool:
    low = title.lower()
    if any(word in low for word in UNSAFE_KEYWORDS):
        return False
    if is_forbidden_motif(title):
        return False
    return True


def _infer_pillar(title: str) -> str:
    low = title.lower()
    if any(k in low for k in ("what if", "paradox", "future", "freeze", "disappear", "elevator", "robot", "space")):
        return "what_if_scenario"
    if any(k in low for k in ("how ", "why ", "history", "origin", "invent", "science", "tower", "airplane", "clock")):
        return "micro_documentary"
    if any(k in low for k in ("mystery", "riddle", "clue", "lamp", "plaque", "capsule", "missing", "morse", "detective")):
        return "clue_mystery_riddle"
    if any(k in low for k in ("grandpa", "family", "stranger", "recipe", "smile", "kind", "bus stop", "help", "saved")):
        return "heartwarming_moment"
    if any(k in low for k in ("chai", "tea", "seth", "raju", "stall", "biscuit")):
        return "raju_chai_corner"
    return "everyday_twist_fable"


def _compute_novelty_score(title: str, recent_titles: list[str]) -> int:
    if is_forbidden_motif(title):
        return 0
    c_toks = _tokenize(title)
    if not c_toks:
        return 40
    max_overlap = 0.0
    for prev in recent_titles:
        p_toks = _tokenize(prev)
        if not p_toks:
            continue
        overlap = len(c_toks & p_toks) / max(1, min(len(c_toks), len(p_toks)))
        if overlap > max_overlap:
            max_overlap = overlap
    return max(0, min(100, int(round(100 * (1.0 - max_overlap * 0.9)))))


def _score_candidate(title: str, source: str, trend_angle: str, novelty_score: int) -> int:
    if novelty_score == 0:
        return 0
    low = title.lower()
    base = 42
    if source.startswith("google_trends_in"):
        base += 16
    elif source.startswith("google_trends_us"):
        base += 14
    elif source == "multi_domain_seed":
        base += 20
    elif source == "youtube_rss":
        base += 8

    if trend_angle == "new_trend_format":
        base += 5
    hits = sum(1 for kw in STORY_BOOST_KEYWORDS if kw in low)
    base += min(18, hits * 4)
    if 4 <= len(title.split()) <= 14:
        base += 6
    # Blend base quality (65%) + novelty (35%)
    return max(0, min(100, int(round(base * 0.65 + novelty_score * 0.35))))


def _normalize_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _fetch_google_trends_rss(geo: str, recent_titles: list[str], limit: int = 12) -> list[dict[str, Any]]:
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
            pillar = _infer_pillar(title)
            nov = _compute_novelty_score(title, recent_titles)
            results.append(
                {
                    "title": title,
                    "source": source_name,
                    "domain": "live_trend",
                    "pillar": pillar,
                    "format_mode": pillar,
                    "trend_angle": "riding_trend",
                    "novelty_score": nov,
                    "url": link,
                    "score": _score_candidate(title, source_name, "riding_trend", nov),
                    "captured_at": utc_now_iso(),
                }
            )
    except Exception as exc:
        print(f"[scout] Google Trends RSS ({geo}) skipped: {exc}")
    return results


def _fetch_youtube_rss(channel_id: str, recent_titles: list[str], limit: int = 10) -> list[dict[str, Any]]:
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
            pillar = _infer_pillar(title)
            nov = _compute_novelty_score(title, recent_titles)
            results.append(
                {
                    "title": title,
                    "source": "youtube_rss",
                    "domain": "own_channel",
                    "pillar": pillar,
                    "format_mode": pillar,
                    "trend_angle": "riding_trend",
                    "novelty_score": nov,
                    "url": link,
                    "score": _score_candidate(title, "youtube_rss", "riding_trend", nov),
                    "captured_at": utc_now_iso(),
                    "is_own_channel": True,
                }
            )
    except Exception as exc:
        print(f"[scout] YouTube RSS ({channel_id}) skipped: {exc}")
    return results


def _build_multi_domain_seeds(recent_titles: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for title, pillar, domain in MULTI_DOMAIN_SEEDS:
        if not _is_safe_title(title):
            continue
        nov = _compute_novelty_score(title, recent_titles)
        out.append(
            {
                "title": title,
                "source": "multi_domain_seed",
                "domain": domain,
                "pillar": pillar,
                "format_mode": pillar,
                "trend_angle": "new_trend_format",
                "novelty_score": nov,
                "url": "",
                "score": _score_candidate(title, "multi_domain_seed", "new_trend_format", nov),
                "captured_at": utc_now_iso(),
            }
        )
    return out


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
        if resp.status_code == 400 and "PGRST204" in resp.text and "'captured_at'" in resp.text:
            slim_rows = [{k: v for k, v in r.items() if k != "captured_at"} for r in rows]
            resp = requests.post(endpoint, headers=headers, json=slim_rows, timeout=10)
        if not resp.ok:
            print(f"[scout] Warning: Supabase trends upsert failed ({resp.status_code}): {resp.text[:200]}")
    except Exception as exc:
        print(f"[scout] Warning: Supabase trends unreachable ({exc})")


def run_scout(cfg: ChannelConfig | None = None, run_id: str | None = None) -> dict[str, Any]:
    """Collect IN/US Google Trends RSS, YouTube RSS, and multi-domain original seeds with novelty scores."""
    cfg = cfg or load_channel_config()
    recent_titles = _load_recent_titles()
    emit_event("scout", "started", f"v6.0 deep idea-search (IN/US + multi-domain) for {cfg.channel_handle}", run_id=run_id)

    raw_items: list[dict[str, Any]] = []
    raw_items.extend(_fetch_google_trends_rss("IN", recent_titles))
    raw_items.extend(_fetch_google_trends_rss("US", recent_titles))
    raw_items.extend(_build_multi_domain_seeds(recent_titles))
    own_videos = _fetch_youtube_rss(cfg.channel_id, recent_titles)

    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for item in sorted(raw_items, key=lambda x: (x["score"], x["novelty_score"]), reverse=True):
        key = _normalize_key(item["title"])
        if not key or key in seen or item["novelty_score"] == 0:
            continue
        seen.add(key)
        candidates.append(item)

    payload: dict[str, Any] = {
        "captured_at": utc_now_iso(),
        "version": "6.0",
        "channel_id": cfg.channel_id,
        "candidate_count": len(candidates),
        "candidates": candidates[:35],
        "own_channel_recent": own_videos,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    write_json(TRENDS_PATH, payload)
    _upsert_supabase_trends(candidates, cfg.channel_id)

    riding = sum(1 for c in candidates if c.get("trend_angle") == "riding_trend")
    new_fmt = sum(1 for c in candidates if c.get("trend_angle") == "new_trend_format")
    pillars_seen = sorted({c.get("pillar", "everyday_twist_fable") for c in candidates})
    domains_seen = sorted({c.get("domain", "general") for c in candidates})
    emit_event(
        "scout",
        "completed",
        f"v6.0 saved {len(candidates)} candidates ({riding} riding, {new_fmt} new format) across {len(domains_seen)} domains.",
        run_id=run_id,
        meta={"candidate_count": len(candidates), "pillars": pillars_seen, "domains": domains_seen},
    )
    print(f"[scout] v6.0 saved {len(candidates[:35])} candidates across {pillars_seen} (domains: {domains_seen})")
    return payload


if __name__ == "__main__":
    run_studio_task(OUTPUT_DIR, run_scout)
