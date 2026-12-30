"""Brain Agent v2.1 (All-Ages Pillar Edition): weighted rotation, family-safe filter & winner_dna.

- Picks a `content_pillar` from `channel_config.json` that was NOT used in the last 2 runs.
- Enforces `universal_all_ages_family_safe` storytelling (simple clear Hindi/Hinglish/English).
- Plans 3 genuinely distinct takes: `proven_format`, `perspective_twist`, `experimental_wildcard`.
- Maintains `winner_dna` inside `output/lessons_learned.json` (top pillars, hook patterns, pacing, spin-offs).
"""

from __future__ import annotations

import json
import os
import random
import re
from typing import Any

from pydantic import BaseModel, Field

from agents.config import (
    ANALYTICS_SNAPSHOT_PATH,
    LESSONS_LEARNED_PATH,
    OUTPUT_DIR,
    TRENDS_PATH,
    ChannelConfig,
    gemini_generate_content,
    get_gemini_model,
    load_channel_config,
    load_story_bible,
    strip_json_fences,
    utc_now_iso,
)
from agents.telemetry import emit_event

DEFAULT_PILLARS = [
    ("everyday_twist_fable", 0.20),
    ("what_if_scenario", 0.20),
    ("micro_documentary", 0.20),
    ("clue_mystery_riddle", 0.15),
    ("heartwarming_moment", 0.15),
    ("raju_chai_corner", 0.10),
]

FALLBACK_BY_PILLAR: dict[str, tuple[str, str]] = {
    "everyday_twist_fable": (
        "The Borrowed Umbrella That Saved Two Families",
        "A small everyday promise turns into a surprising chain of honesty and a heartwarming twist.",
    ),
    "what_if_scenario": (
        "What If Every Clock Stopped For One Hour Daily?",
        "Imagine the whole world pausing every afternoon — fun chaos leads to a clever family lesson.",
    ),
    "micro_documentary": (
        "How One Simple Paperclip Changed Every Office Forever",
        "A brisk 105-second origin story packed with curiosity hooks and an unexpected real-world twist.",
    ),
    "clue_mystery_riddle": (
        "The Missing Train Ticket: Can You Spot The Clue?",
        "Three family-friendly clues unfold step by step so kids, parents, and grandparents all guess together.",
    ),
    "heartwarming_moment": (
        "The Grandpa Who Left A Note In Every Library Book",
        "An uplifting cross-generational kindness mystery that turns a quiet town into a big smile.",
    ),
    "raju_chai_corner": (
        "Ek Cup Chai Ka Honest Math Challenge",
        "Raju, Vikram, and Seth turn a simple 100-rupee bill riddle into playful family-friendly humor.",
    ),
}


class BrainBrief(BaseModel):
    topic: str
    angle: str
    trend_angle: str = "new_trend_format"
    format_mode: str = "everyday_twist_fable"
    content_pillar: str = "everyday_twist_fable"
    audience_profile: str = "universal_all_ages_family_safe"
    source: str = "gemini_brain"
    target_duration_sec: int = 105
    target_scene_count: int = 12
    target_word_count: int = 265
    preferred_style: str = "proven_format"
    featured_characters: list[str] = Field(default_factory=lambda: ["raju", "vikram", "seth"])
    avoid_topics: list[str] = Field(default_factory=list)
    avoid_formats: list[str] = Field(default_factory=list)
    retired_hooks: list[str] = Field(default_factory=list)
    lessons_applied: list[str] = Field(default_factory=list)
    take_directives: dict[str, str] = Field(default_factory=dict)
    generated_at: str = Field(default_factory=utc_now_iso)


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}


def _is_too_similar(candidate: str, recent_topics: list[str]) -> bool:
    c_tokens = _tokenize(candidate)
    if not c_tokens:
        return False
    for prev in recent_topics:
        p_tokens = _tokenize(prev)
        if not p_tokens:
            continue
        overlap = len(c_tokens & p_tokens) / max(1, min(len(c_tokens), len(p_tokens)))
        if overlap >= 0.65:
            return True
    return False


def load_lessons_learned() -> dict[str, Any]:
    """Load persisted self-learning memory including winner_dna."""
    defaults: dict[str, Any] = {
        "updated_at": utc_now_iso(),
        "lowest_scoring_criteria": {},
        "weak_hooks": [],
        "retired_hooks": [],
        "repeated_topics": [],
        "winning_formats": {},
        "winner_dna": {
            "top_pillars": {},
            "hook_patterns": [],
            "avg_winning_duration_sec": 105.0,
            "spin_off_ideas": [],
        },
        "top_angles": [],
        "mutation_queue": [],
        "run_takeaways": [],
    }
    if not LESSONS_LEARNED_PATH.exists():
        return defaults
    try:
        loaded = json.loads(LESSONS_LEARNED_PATH.read_text(encoding="utf-8"))
        for k, v in defaults.items():
            loaded.setdefault(k, v)
        if isinstance(loaded.get("winner_dna"), dict):
            for wk, wv in defaults["winner_dna"].items():
                loaded["winner_dna"].setdefault(wk, wv)
        return loaded
    except Exception:
        return defaults


def save_lessons_learned(data: dict[str, Any]) -> dict[str, Any]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = utc_now_iso()
    LESSONS_LEARNED_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _collect_run_history(limit: int = 10) -> tuple[list[str], list[str], dict[str, int], dict[str, list[float]]]:
    """Return (recent_topics, recent_pillars, winning_style_counts, criterion_scores_map)."""
    recent_topics: list[str] = []
    recent_pillars: list[str] = []
    style_wins: dict[str, int] = {}
    crit_scores: dict[str, list[float]] = {
        "hook": [],
        "twist_payoff": [],
        "visual_story_clarity": [],
        "caption_readability": [],
        "originality_safety": [],
    }
    if not OUTPUT_DIR.exists():
        return recent_topics, recent_pillars, style_wins, crit_scores

    run_dirs = sorted(
        [p for p in OUTPUT_DIR.iterdir() if p.is_dir() and p.name.startswith("run_")],
        key=lambda p: p.name,
        reverse=True,
    )[:limit]

    for rdir in run_dirs:
        meta_path = rdir / "run_meta.json"
        dec_path = rdir / "decision.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            topic = str(meta.get("topic", "")).strip()
            if topic:
                recent_topics.append(topic)
            pillar = str(
                meta.get("content_pillar")
                or meta.get("format_mode")
                or ("raju_chai_corner" if meta.get("visual_mode") == "animated_story" else "")
            ).strip()
            if pillar:
                recent_pillars.append(pillar)
            winner_file = meta.get("winner")
            if dec_path.exists():
                dec = json.loads(dec_path.read_text(encoding="utf-8"))
                winner_file = dec.get("winner") or winner_file
                for s in dec.get("scores", []):
                    for k in crit_scores:
                        val = s.get(k)
                        if val is None and k == "twist_payoff":
                            val = s.get("retention_pacing")
                        if val is None and k == "visual_story_clarity":
                            val = s.get("visual_match")
                        if isinstance(val, (int, float)):
                            crit_scores[k].append(float(val))
            if winner_file:
                for t in meta.get("takes", []):
                    if t.get("file") == winner_file and t.get("style"):
                        st = str(t["style"])
                        style_wins[st] = style_wins.get(st, 0) + 1
                        break
        except Exception:
            continue
    return recent_topics, recent_pillars, style_wins, crit_scores


def _get_pillars_with_weights(cfg: ChannelConfig) -> list[tuple[str, float]]:
    if cfg.content_pillars:
        return [(p.id, float(p.weight)) for p in cfg.content_pillars]
    return list(DEFAULT_PILLARS)


def _choose_weighted_pillar(
    pillars: list[tuple[str, float]],
    recent_pillars: list[str],
) -> str:
    """Pick a pillar strictly NOT used in the last 2 runs using configured rotation weights."""
    blocked = set(recent_pillars[:2])
    eligible = [(pid, w) for pid, w in pillars if pid not in blocked]
    if not eligible:
        eligible = pillars
    ids = [pid for pid, _ in eligible]
    weights = [max(0.01, w) for _, w in eligible]
    return random.choices(ids, weights=weights, k=1)[0]


def refresh_lessons_from_history() -> dict[str, Any]:
    """Update output/lessons_learned.json from past run decisions."""
    lessons = load_lessons_learned()
    recent_topics, recent_pillars, style_wins, crit_scores = _collect_run_history(limit=10)

    avg_by_crit = {k: round(sum(v) / len(v), 1) for k, v in crit_scores.items() if v}
    lessons["lowest_scoring_criteria"] = dict(sorted(avg_by_crit.items(), key=lambda kv: kv[1]))
    lessons["repeated_topics"] = recent_topics[:10]
    lessons["recent_formats"] = recent_pillars[:10]
    if style_wins:
        lessons["winning_styles"] = style_wins
    return save_lessons_learned(lessons)


def _load_trends_summary(limit: int = 8) -> list[dict[str, Any]]:
    if not TRENDS_PATH.exists():
        return []
    try:
        data = json.loads(TRENDS_PATH.read_text(encoding="utf-8"))
        return list(data.get("candidates", []))[:limit]
    except Exception:
        return []


def _load_analytics_hint() -> str:
    if not ANALYTICS_SNAPSHOT_PATH.exists():
        return "No analytics snapshot yet."
    try:
        snap = json.loads(ANALYTICS_SNAPSHOT_PATH.read_text(encoding="utf-8"))
        shorts = sorted(snap.get("recent_shorts", []), key=lambda s: int(s.get("views", 0)), reverse=True)
        if not shorts:
            return "Analytics snapshot present, no Shorts stats yet."
        top = shorts[0]
        return f"Top recent Short: '{top.get('title')}' ({top.get('views', 0)} views, {top.get('likes', 0)} likes)."
    except Exception:
        return "Analytics snapshot unreadable."


def _fallback_brief(
    explicit_topic: str | None,
    recent_topics: list[str],
    recent_pillars: list[str],
    chosen_pillar: str,
    cfg: ChannelConfig,
    lessons: dict[str, Any],
) -> BrainBrief:
    if explicit_topic and explicit_topic.strip():
        topic = explicit_topic.strip()
        angle = f"All-ages family-safe 95-125s {chosen_pillar} story with warm twist and loop ending."
        source = "explicit"
        trend_angle = "riding_trend"
    else:
        fb_topic, fb_angle = FALLBACK_BY_PILLAR.get(chosen_pillar, FALLBACK_BY_PILLAR["everyday_twist_fable"])
        if _is_too_similar(fb_topic, recent_topics):
            for pid, (t, a) in FALLBACK_BY_PILLAR.items():
                if pid not in recent_pillars[:2] and not _is_too_similar(t, recent_topics):
                    chosen_pillar, fb_topic, fb_angle = pid, t, a
                    break
        topic, angle = fb_topic, fb_angle
        source = "original_fallback"
        trend_angle = "new_trend_format"

    return BrainBrief(
        topic=topic,
        angle=angle,
        trend_angle=trend_angle,
        format_mode=chosen_pillar,
        content_pillar=chosen_pillar,
        audience_profile=cfg.audience_profile,
        source=source,
        preferred_style="proven_format",
        featured_characters=["raju", "vikram", "seth"],
        avoid_topics=recent_topics[:10],
        avoid_formats=recent_pillars[:2],
        retired_hooks=lessons.get("retired_hooks", [])[-8:],
        lessons_applied=[
            f"Picked pillar '{chosen_pillar}' (not used in last 2 runs).",
            "Enforced universal all-ages family-safe tone & 95-125s duration.",
        ],
        take_directives={
            "proven_format": "Classic 3s hook -> rising curiosity -> ~45s re-hook -> warm twist & loop ending.",
            "perspective_twist": "Retell the exact premise from an unexpected character/object point of view.",
            "experimental_wildcard": "Bold experimental structure (countdown clues, reverse reveal, or viewer-guess pauses).",
        },
    )


def select_brief(
    topic: str | None = None,
    cfg: ChannelConfig | None = None,
    run_id: str | None = None,
) -> BrainBrief:
    """Select an all-ages family-safe pillar (not used in last 2 runs) & 3 distinct take directives."""
    cfg = cfg or load_channel_config()
    story_bible = load_story_bible()
    formats_cfg = story_bible.get("formats", {})
    pillars = _get_pillars_with_weights(cfg)

    lessons = refresh_lessons_from_history()
    recent_topics, recent_pillars, style_wins, _ = _collect_run_history(limit=10)
    trends = _load_trends_summary()
    analytics_hint = _load_analytics_hint()

    chosen_pillar = _choose_weighted_pillar(pillars, recent_pillars)
    emit_event(
        "brain",
        "started",
        f"Rotating all-ages pillar -> {chosen_pillar} (blocked last 2: {recent_pillars[:2]})",
        run_id=run_id,
    )

    if not os.getenv("GEMINI_API_KEY", "").strip():
        brief = _fallback_brief(topic, recent_topics, recent_pillars, chosen_pillar, cfg, lessons)
        emit_event("brain", "completed", f"Selected [{brief.content_pillar}] '{brief.topic}' (fallback)", run_id=run_id)
        return brief

    topic_rule = (
        f'Keep this exact topic premise: "{topic.strip()}".'
        if topic and topic.strip()
        else (
            f"Blend a live trend OR invent an original trend-starter idea strictly fitting pillar `{chosen_pillar}` "
            f"({formats_cfg.get(chosen_pillar, {}).get('description', '')}). NEVER repeat `avoid_topics` or `retired_hooks`."
        )
    )

    prompt = f"""You are the self-learning Brain/Showrunner for YouTube Shorts channel "{cfg.channel_name}" ({cfg.channel_handle}).
AUDIENCE PROFILE: `{cfg.audience_profile}` — Kids, teens, parents, and grandparents watching together!
STRICT FAMILY-SAFE RULES:
- Simple, clear Hindi/Hinglish/English that every generation understands instantly.
- ZERO profanity, ZERO graphic/dark/adult themes, ZERO overly niche slang, ZERO politics/hate.
- Relatable human emotions: curiosity, cleverness, surprise, warmth, and clean humor.

SELECTED CONTENT PILLAR (guaranteed NOT used in last 2 runs): `{chosen_pillar}`
Pillar description: {formats_cfg.get(chosen_pillar, {}).get('description', '')}

TARGET LENGTH: **95–125 seconds** (strictly >= 90s, <= 180s), **10–14 scenes**, ~230–300 spoken words.
3 GENUINELY DISTINCT TAKES REQUIRED:
- Take 1: `proven_format` (classic hook -> buildup -> ~45s re-hook -> satisfying twist)
- Take 2: `perspective_twist` (same premise from a surprising alternate POV)
- Take 3: `experimental_wildcard` (bold fresh structure: riddle countdown, reverse reveal, or interactive pause)

WINNER DNA & SELF-LEARNING MEMORY:
{json.dumps({
    "winner_dna": lessons.get("winner_dna", {}),
    "lowest_scoring_criteria": lessons.get("lowest_scoring_criteria", {}),
    "retired_hooks": lessons.get("retired_hooks", [])[-6:],
    "recent_takeaways": lessons.get("run_takeaways", [])[-5:],
}, indent=2)}

Analytics signal: {analytics_hint}
Recent topics to AVOID repeating (last 10): {json.dumps(recent_topics[:10])}
Recent pillars blocked (last 2): {json.dumps(recent_pillars[:2])}
Live Scout trends (blend ONLY if family-safe & natural): {json.dumps([{"title": t.get("title"), "trend_angle": t.get("trend_angle")} for t in trends[:8]])}

Task:
{topic_rule}

Return ONLY valid JSON:
{{
  "topic": "Short catchy all-ages Hinglish/English title (3-8 words)",
  "angle": "1 sentence on why every generation will watch past 90s",
  "trend_angle": "riding_trend or new_trend_format",
  "format_mode": "{chosen_pillar}",
  "content_pillar": "{chosen_pillar}",
  "audience_profile": "{cfg.audience_profile}",
  "source": "{'explicit' if topic and topic.strip() else 'gemini_brain'}",
  "target_duration_sec": 105,
  "target_scene_count": 12,
  "target_word_count": 265,
  "preferred_style": "proven_format",
  "featured_characters": ["raju", "vikram", "seth"],
  "avoid_topics": {json.dumps(recent_topics[:10])},
  "avoid_formats": {json.dumps(recent_pillars[:2])},
  "retired_hooks": {json.dumps(lessons.get("retired_hooks", [])[-6:])},
  "lessons_applied": ["1-2 concrete improvements from winner_dna"],
  "take_directives": {{
    "proven_format": "Specific 1-sentence brief for Take 1",
    "perspective_twist": "Specific 1-sentence brief for Take 2",
    "experimental_wildcard": "Specific BOLD experimental brief for Take 3"
  }}
}}"""

    try:
        raw = gemini_generate_content(prompt, model=get_gemini_model())
        brief = BrainBrief.model_validate(json.loads(strip_json_fences(raw)))
        brief.content_pillar = chosen_pillar
        brief.format_mode = chosen_pillar
        brief.audience_profile = cfg.audience_profile
        brief.target_duration_sec = max(95, min(125, brief.target_duration_sec))
        brief.target_scene_count = max(10, min(14, brief.target_scene_count))
        brief.target_word_count = max(230, min(300, brief.target_word_count))

        if not (topic and topic.strip()) and _is_too_similar(brief.topic, recent_topics):
            print(f"[brain] Proposed topic '{brief.topic}' was too close to recent runs; using fresh fallback.")
            brief = _fallback_brief(None, recent_topics, recent_pillars, chosen_pillar, cfg, lessons)

        emit_event(
            "brain",
            "completed",
            f"Picked all-ages pillar [{brief.content_pillar}] '{brief.topic}'",
            run_id=run_id,
            meta={"topic": brief.topic, "content_pillar": brief.content_pillar, "trend_angle": brief.trend_angle},
        )
        print(f"[brain] Brief ready: [{brief.content_pillar}] '{brief.topic}' (audience={brief.audience_profile})")
        return brief
    except Exception as exc:
        print(f"[brain] Gemini brief failed ({exc}); using deterministic fallback.")
        brief = _fallback_brief(topic, recent_topics, recent_pillars, chosen_pillar, cfg, lessons)
        emit_event("brain", "warning", f"Fallback brief used after error: {exc}", run_id=run_id)
        return brief


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Pick all-ages content pillar & 3-take brief.")
    parser.add_argument("--topic", type=str, default=None)
    args = parser.parse_args()
    print(select_brief(topic=args.topic).model_dump_json(indent=2))
