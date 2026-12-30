"""Brain Agent v2.1: Multi-format rotation, wildcard experimental take, and self-learning memory.

Rotates across all 5 universes in `story_bible.json` (`raju_chai_corner`, `twist_micro_drama`,
`myth_vs_reality`, `street_debate`, `what_if_scenario`), avoiding the last 10 topics/formats,
maintaining `output/lessons_learned.json` (`winning_formats`, `retired_hooks`, `mutation_queue`),
and reserving Take 3 as an experimental `"wildcard_experimental"` concept.
"""

from __future__ import annotations

import json
import os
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

DEFAULT_FORMATS = [
    "raju_chai_corner",
    "twist_micro_drama",
    "myth_vs_reality",
    "street_debate",
    "what_if_scenario",
]

FALLBACK_BY_FORMAT: dict[str, tuple[str, str]] = {
    "raju_chai_corner": (
        "Ek Cup Chai Ka 100 Rupee Bet",
        "Vikram challenges Raju to double a 100-rupee bill using chai-stall math, and Seth tries stealing the trick.",
    ),
    "twist_micro_drama": (
        "The Lost Envelope On The Night Metro",
        "A tired commuter finds a sealed envelope with a note saying 'Open at your stop' — leading to an emotional twist.",
    ),
    "myth_vs_reality": (
        "3 Daily Phone Myths You Still Believe",
        "Exposing everyday charging, Wi-Fi, and screen-brightness myths with crisp Hinglish comparisons.",
    ),
    "street_debate": (
        "Salary Job vs Freelance: Who Wins In 2027?",
        "Two friends clash with sharp real-world logic before flipping the verdict on both sides.",
    ),
    "what_if_scenario": (
        "What If Everyone's Honesty Score Floated Above Them?",
        "One morning every person wakes up with a live honesty meter — chaos turns into a hilarious twist.",
    ),
}


class BrainBrief(BaseModel):
    topic: str
    angle: str
    trend_angle: str = "new_trend_format"
    format_mode: str = "twist_micro_drama"
    source: str = "gemini_brain"
    target_duration_sec: int = 105
    target_scene_count: int = 12
    target_word_count: int = 265
    preferred_style: str = "twist_and_payoff"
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
    """Load persisted self-learning memory from output/lessons_learned.json."""
    defaults: dict[str, Any] = {
        "updated_at": utc_now_iso(),
        "lowest_scoring_criteria": {},
        "weak_hooks": [],
        "retired_hooks": [],
        "repeated_topics": [],
        "winning_formats": {},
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
        return loaded
    except Exception:
        return defaults


def save_lessons_learned(data: dict[str, Any]) -> dict[str, Any]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = utc_now_iso()
    LESSONS_LEARNED_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _collect_run_history(limit: int = 10) -> tuple[list[str], list[str], dict[str, int], dict[str, list[float]]]:
    """Return (recent_topics, recent_formats, winning_style_counts, criterion_scores_map)."""
    recent_topics: list[str] = []
    recent_formats: list[str] = []
    style_wins: dict[str, int] = {}
    crit_scores: dict[str, list[float]] = {
        "hook": [],
        "twist_payoff": [],
        "visual_story_clarity": [],
        "caption_readability": [],
        "originality_safety": [],
    }
    if not OUTPUT_DIR.exists():
        return recent_topics, recent_formats, style_wins, crit_scores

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
            fmt = str(meta.get("format_mode") or ("raju_chai_corner" if meta.get("visual_mode") == "animated_story" else "")).strip()
            if fmt:
                recent_formats.append(fmt)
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
    return recent_topics, recent_formats, style_wins, crit_scores


def refresh_lessons_from_history() -> dict[str, Any]:
    """Update output/lessons_learned.json from past run decisions."""
    lessons = load_lessons_learned()
    recent_topics, recent_formats, style_wins, crit_scores = _collect_run_history(limit=10)

    avg_by_crit = {k: round(sum(v) / len(v), 1) for k, v in crit_scores.items() if v}
    lessons["lowest_scoring_criteria"] = dict(sorted(avg_by_crit.items(), key=lambda kv: kv[1]))
    lessons["repeated_topics"] = recent_topics[:10]
    lessons["recent_formats"] = recent_formats[:10]
    if style_wins:
        lessons["winning_styles"] = style_wins
    return save_lessons_learned(lessons)


def _choose_rotated_format(available_formats: list[str], recent_formats: list[str]) -> str:
    """Pick the least-recently-used format so the channel never gets stuck on one universe."""
    # Prefer formats completely absent from the last few runs
    last_window = recent_formats[:3]
    for fmt in available_formats:
        if fmt not in last_window:
            return fmt
    # Otherwise pick the least frequent format in the last 10 runs
    counts = {fmt: recent_formats.count(fmt) for fmt in available_formats}
    return min(available_formats, key=lambda f: counts[f])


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
    recent_formats: list[str],
    preferred_style: str,
    chosen_format: str,
    lessons: dict[str, Any],
) -> BrainBrief:
    if explicit_topic and explicit_topic.strip():
        topic = explicit_topic.strip()
        angle = f"Original 95-125s {chosen_format} story with mid-story re-hook and loop ending."
        source = "explicit"
        trend_angle = "riding_trend"
    else:
        fb_topic, fb_angle = FALLBACK_BY_FORMAT.get(chosen_format, FALLBACK_BY_FORMAT["twist_micro_drama"])
        if _is_too_similar(fb_topic, recent_topics):
            for fmt, (t, a) in FALLBACK_BY_FORMAT.items():
                if not _is_too_similar(t, recent_topics):
                    chosen_format, fb_topic, fb_angle = fmt, t, a
                    break
        topic, angle = fb_topic, fb_angle
        source = "original_fallback"
        trend_angle = "new_trend_format"

    applied = [f"Rotated format_mode to '{chosen_format}' (avoiding recent repeats)."]
    if lessons.get("lowest_scoring_criteria"):
        weakest = next(iter(lessons["lowest_scoring_criteria"].keys()))
        applied.append(f"Boost weakest criterion: {weakest}")

    return BrainBrief(
        topic=topic,
        angle=angle,
        trend_angle=trend_angle,
        format_mode=chosen_format,
        source=source,
        preferred_style=preferred_style,
        featured_characters=["raju", "vikram", "seth"],
        avoid_topics=recent_topics[:10],
        avoid_formats=recent_formats[:3],
        retired_hooks=lessons.get("retired_hooks", [])[-8:],
        lessons_applied=applied,
        take_directives={
            "hook_first_fast": "3-second curiosity hook, brisk escalation, ~45s mid-story re-hook, twist payoff.",
            "story_arc_build": "Full 12-scene emotional/comedic arc inside this format with sharp pacing.",
            "wildcard_experimental": "WILDCARD: bold unexpected format bend, reverse-chronology or POV flip, high novelty.",
        },
    )


def select_brief(
    topic: str | None = None,
    cfg: ChannelConfig | None = None,
    run_id: str | None = None,
) -> BrainBrief:
    """Pick a rotated format_mode, fresh 95-125s topic, and 3-take brief (Take 3 = wildcard)."""
    cfg = cfg or load_channel_config()
    story_bible = load_story_bible()
    formats_cfg = story_bible.get("formats", {})
    available_formats = list(formats_cfg.keys()) or DEFAULT_FORMATS

    lessons = refresh_lessons_from_history()
    recent_topics, recent_formats, style_wins, _ = _collect_run_history(limit=10)
    trends = _load_trends_summary()
    analytics_hint = _load_analytics_hint()

    chosen_format = _choose_rotated_format(available_formats, recent_formats)
    preferred_style = (
        max(style_wins.items(), key=lambda kv: kv[1])[0]
        if style_wins
        else "story_arc_build"
    )

    emit_event(
        "brain",
        "started",
        f"Rotating format -> {chosen_format} (avoiding last {len(recent_topics)} topics/formats)",
        run_id=run_id,
    )

    if not os.getenv("GEMINI_API_KEY", "").strip():
        brief = _fallback_brief(topic, recent_topics, recent_formats, preferred_style, chosen_format, lessons)
        emit_event("brain", "completed", f"Selected [{brief.format_mode}] '{brief.topic}' (fallback)", run_id=run_id)
        return brief

    topic_rule = (
        f'Keep this exact topic premise: "{topic.strip()}".'
        if topic and topic.strip()
        else (
            f"Pick ONE fresh, original, non-repetitive premise strictly fitting format `{chosen_format}` "
            f"({formats_cfg.get(chosen_format, {}).get('description', '')}). "
            f"NEVER repeat or closely resemble `avoid_topics` or reuse `retired_hooks`."
        )
    )

    prompt = f"""You are the self-learning Brain/Showrunner for YouTube Shorts channel "{cfg.channel_name}" ({cfg.channel_handle}).
TARGET FORMAT MODE: `{chosen_format}` — {formats_cfg.get(chosen_format, {}).get('label', chosen_format)}
Format description: {formats_cfg.get(chosen_format, {}).get('description', '')}
Available universes (for awareness): {', '.join(available_formats)}

TARGET LENGTH: **95–125 seconds** (strictly >= 90s, <= 180s), **10–14 scenes**, ~230–300 Hinglish words.
IMPORTANT: Reserve Take 3 (`wildcard_experimental`) as a BOLD EXPERIMENTAL concept (POV flip, reverse story, rapid Q&A twist, or unexpected tone shift).

SELF-LEARNING MEMORY (FIX WEAKNESSES & RETIRE STALE HOOKS):
{json.dumps({
    "lowest_scoring_criteria": lessons.get("lowest_scoring_criteria", {}),
    "winning_formats": lessons.get("winning_formats", {}),
    "retired_hooks": lessons.get("retired_hooks", [])[-6:],
    "mutation_queue": lessons.get("mutation_queue", [])[-4:],
    "recent_takeaways": lessons.get("run_takeaways", [])[-5:],
}, indent=2)}

Analytics signal: {analytics_hint}
Recent topics to AVOID repeating (last 10): {json.dumps(recent_topics[:10])}
Recent formats used (avoid repeating): {json.dumps(recent_formats[:5])}
Scout candidates: {json.dumps([{"title": t.get("title"), "trend_angle": t.get("trend_angle"), "format_mode": t.get("format_mode")} for t in trends[:8]])}

Task:
{topic_rule}

Return ONLY valid JSON:
{{
  "topic": "Short catchy original Hinglish/English title (3-8 words)",
  "angle": "1 sentence on why this holds retention past 90s",
  "trend_angle": "riding_trend or new_trend_format",
  "format_mode": "{chosen_format}",
  "source": "{'explicit' if topic and topic.strip() else 'gemini_brain'}",
  "target_duration_sec": 105,
  "target_scene_count": 12,
  "target_word_count": 265,
  "preferred_style": "{preferred_style}",
  "featured_characters": ["raju", "vikram", "seth"],
  "avoid_topics": {json.dumps(recent_topics[:10])},
  "avoid_formats": {json.dumps(recent_formats[:3])},
  "retired_hooks": {json.dumps(lessons.get("retired_hooks", [])[-6:])},
  "lessons_applied": ["1-2 concrete fixes applied from lessons_learned"],
  "take_directives": {{
    "hook_first_fast": "Specific 1-sentence brief for Take 1",
    "story_arc_build": "Specific 1-sentence brief for Take 2",
    "wildcard_experimental": "Specific BOLD experimental twist for Take 3"
  }}
}}"""

    try:
        raw = gemini_generate_content(prompt, model=get_gemini_model())
        brief = BrainBrief.model_validate(json.loads(strip_json_fences(raw)))
        brief.format_mode = brief.format_mode if brief.format_mode in available_formats else chosen_format
        brief.target_duration_sec = max(95, min(125, brief.target_duration_sec))
        brief.target_scene_count = max(10, min(14, brief.target_scene_count))
        brief.target_word_count = max(230, min(300, brief.target_word_count))

        if not (topic and topic.strip()) and _is_too_similar(brief.topic, recent_topics):
            print(f"[brain] Proposed topic '{brief.topic}' was too close to recent runs; using fresh fallback.")
            brief = _fallback_brief(None, recent_topics, recent_formats, preferred_style, chosen_format, lessons)

        emit_event(
            "brain",
            "completed",
            f"Picked [{brief.format_mode}] '{brief.topic}' (Take 3 = wildcard)",
            run_id=run_id,
            meta={"topic": brief.topic, "format_mode": brief.format_mode, "trend_angle": brief.trend_angle},
        )
        print(f"[brain] Brief ready: [{brief.format_mode}] '{brief.topic}' ({brief.trend_angle}, Take 3 = wildcard)")
        return brief
    except Exception as exc:
        print(f"[brain] Gemini brief failed ({exc}); using deterministic fallback.")
        brief = _fallback_brief(topic, recent_topics, recent_formats, preferred_style, chosen_format, lessons)
        emit_event("brain", "warning", f"Fallback brief used after error: {exc}", run_id=run_id)
        return brief


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Pick rotated format_mode & 95-125s story brief.")
    parser.add_argument("--topic", type=str, default=None)
    args = parser.parse_args()
    print(select_brief(topic=args.topic).model_dump_json(indent=2))
