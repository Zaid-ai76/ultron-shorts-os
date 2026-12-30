"""Brain Agent v2.0: 95-125s story showrunner with self-learning from past runs.

Maintains `output/lessons_learned.json` recording lowest-scoring Judge criteria,
weak hooks, repeated topics, and top-performing angles, and feeds those lessons
into every new Gemini prompt. Targets 10-14 distinct scenes (~230-300 Hinglish words)
so every Short lands strictly between 90s and 180s.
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

FALLBACK_PREMISES = [
    ("Ek Cup Chai Ka 100 Rupee Bet", "Vikram challenges Raju to double a 100-rupee bill using only chai-stall math, and Seth tries stealing the trick."),
    ("Seth Ji Ka Secret Udhaar Register", "Raju exposes Seth's secret diary of free biscuits with a courtroom-style comedy twist at the tea stall."),
    ("Free Wi-Fi Password Challenge", "Raju puts a sneaky Hinglish riddle as the Wi-Fi password; Vikram thinks he cracked it until the final punchline flips everything."),
    ("Double Refund Garam Chai Twist", "Seth complains his chai isn't hot enough for a free refill, triggering a hilarious escalation across the whole market."),
]


class BrainBrief(BaseModel):
    topic: str
    angle: str
    trend_angle: str = "new_trend_format"
    source: str = "gemini_brain"
    target_duration_sec: int = 105
    target_scene_count: int = 12
    target_word_count: int = 265
    preferred_style: str = "twist_and_payoff"
    featured_characters: list[str] = Field(default_factory=lambda: ["raju", "vikram", "seth"])
    avoid_topics: list[str] = Field(default_factory=list)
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
    if not LESSONS_LEARNED_PATH.exists():
        return {
            "updated_at": utc_now_iso(),
            "lowest_scoring_criteria": {},
            "weak_hooks": [],
            "repeated_topics": [],
            "top_angles": [],
            "run_takeaways": [],
        }
    try:
        return json.loads(LESSONS_LEARNED_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {
            "updated_at": utc_now_iso(),
            "lowest_scoring_criteria": {},
            "weak_hooks": [],
            "repeated_topics": [],
            "top_angles": [],
            "run_takeaways": [],
        }


def save_lessons_learned(data: dict[str, Any]) -> dict[str, Any]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = utc_now_iso()
    LESSONS_LEARNED_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _collect_run_history(limit: int = 15) -> tuple[list[str], dict[str, int], dict[str, list[float]]]:
    """Return (recent_topics, winning_style_counts, criterion_scores_map) from past runs."""
    recent_topics: list[str] = []
    style_wins: dict[str, int] = {}
    crit_scores: dict[str, list[float]] = {
        "hook": [],
        "twist_payoff": [],
        "visual_story_clarity": [],
        "caption_readability": [],
        "originality_safety": [],
    }
    if not OUTPUT_DIR.exists():
        return recent_topics, style_wins, crit_scores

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
    return recent_topics, style_wins, crit_scores


def refresh_lessons_from_history() -> dict[str, Any]:
    """Update output/lessons_learned.json from past run decisions and analytics."""
    lessons = load_lessons_learned()
    recent_topics, style_wins, crit_scores = _collect_run_history()

    avg_by_crit = {
        k: round(sum(v) / len(v), 1) for k, v in crit_scores.items() if v
    }
    lessons["lowest_scoring_criteria"] = dict(
        sorted(avg_by_crit.items(), key=lambda kv: kv[1])
    )
    lessons["repeated_topics"] = recent_topics[:12]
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
    preferred_style: str,
    lessons: dict[str, Any],
) -> BrainBrief:
    if explicit_topic and explicit_topic.strip():
        topic = explicit_topic.strip()
        angle = "Original 95-125s Hinglish comedy story with rising conflict, mid-story re-hook, and twist payoff."
        source = "explicit"
        trend_angle = "riding_trend"
    else:
        chosen = next(
            ((t, a) for t, a in FALLBACK_PREMISES if not _is_too_similar(t, recent_topics)),
            FALLBACK_PREMISES[0],
        )
        topic, angle = chosen
        source = "original_fallback"
        trend_angle = "new_trend_format"

    applied = []
    if lessons.get("lowest_scoring_criteria"):
        weakest = next(iter(lessons["lowest_scoring_criteria"].keys()))
        applied.append(f"Boost weakest past criterion: {weakest}")
    applied.append("Maintain 95-125s duration (>= 90s) across 10-14 distinct scenes with ~45s re-hook.")

    return BrainBrief(
        topic=topic,
        angle=angle,
        trend_angle=trend_angle,
        source=source,
        preferred_style=preferred_style,
        featured_characters=["raju", "vikram", "seth"],
        avoid_topics=recent_topics[:10],
        lessons_applied=applied,
        take_directives={
            "hook_first_fast": "3-second bold claim/bet hook, rising conflict, crisp ~45s mid-story re-hook, punchline twist & loop ending.",
            "story_arc_build": "Full 12-scene chai-corner escalation between Raju, Vikram, and Seth with dramatic turns and satisfying reversal.",
            "twist_and_payoff": "Clever double-bluff setup, false victory at ~45s, shocking final-beat reversal that loops back to scene 1.",
        },
    )


def select_brief(
    topic: str | None = None,
    cfg: ChannelConfig | None = None,
    run_id: str | None = None,
) -> BrainBrief:
    """Select a fresh 95-125s story topic and self-improved 3-take brief."""
    cfg = cfg or load_channel_config()
    story_bible = load_story_bible()
    lessons = refresh_lessons_from_history()
    recent_topics, style_wins, _ = _collect_run_history()
    trends = _load_trends_summary()
    analytics_hint = _load_analytics_hint()

    preferred_style = (
        max(style_wins.items(), key=lambda kv: kv[1])[0]
        if style_wins
        else "twist_and_payoff"
    )

    emit_event(
        "brain",
        "started",
        f"Building 95-125s brief (avoiding {len(recent_topics)} recent topics, top style: {preferred_style})",
        run_id=run_id,
    )

    if not os.getenv("GEMINI_API_KEY", "").strip():
        brief = _fallback_brief(topic, recent_topics, preferred_style, lessons)
        emit_event("brain", "completed", f"Selected topic (offline fallback): {brief.topic}", run_id=run_id)
        return brief

    chars = [f"{c['id']} ({c['name']})" for c in story_bible.get("characters", [])]
    topic_rule = (
        f'Keep this exact topic premise: "{topic.strip()}".'
        if topic and topic.strip()
        else (
            "Pick ONE fresh, hilarious, family-friendly street-corner story premise inspired by "
            "either a riding_trend or a new_trend_format below. NEVER repeat or closely resemble `avoid_topics`."
        )
    )

    prompt = f"""You are the self-learning Brain/Showrunner for YouTube Shorts channel "{cfg.channel_name}" ({cfg.channel_handle}).
Characters available: {', '.join(chars)}.
TARGET FORMAT: **95–125 seconds** (strictly >= 90s, <= 180s), **10–14 distinct scenes**, ~230–300 spoken Hindi/Hinglish words.
Structure required: 3-second hook -> rising conflict -> mid-story re-hook at ~45s -> twist/payoff -> loop-friendly ending.

SELF-LEARNING LESSONS FROM PAST RUNS (YOU MUST FIX THESE WEAKNESSES):
{json.dumps({
    "lowest_scoring_criteria": lessons.get("lowest_scoring_criteria", {}),
    "recent_takeaways": lessons.get("run_takeaways", [])[-6:],
    "weak_hooks": lessons.get("weak_hooks", [])[-4:],
    "top_angles": lessons.get("top_angles", [])[-4:],
}, indent=2)}

Past winning style counts: {json.dumps(style_wins)}. Preferred style: `{preferred_style}`.
Analytics signal: {analytics_hint}
Recent topics to AVOID repeating: {json.dumps(recent_topics[:12])}
Top Scout candidates: {json.dumps([{"title": t.get("title"), "trend_angle": t.get("trend_angle", "riding_trend")} for t in trends[:8]])}

Task:
{topic_rule}

Return ONLY valid JSON matching this schema:
{{
  "topic": "Short catchy original Hinglish/English title (3-8 words)",
  "angle": "1 sentence on why this stops viewers and holds retention past 90s",
  "trend_angle": "riding_trend or new_trend_format",
  "source": "{'explicit' if topic and topic.strip() else 'gemini_brain'}",
  "target_duration_sec": 105,
  "target_scene_count": 12,
  "target_word_count": 265,
  "preferred_style": "{preferred_style}",
  "featured_characters": ["raju", "vikram", "seth"],
  "avoid_topics": {json.dumps(recent_topics[:8])},
  "lessons_applied": ["1-2 concrete fixes applied from lessons_learned"],
  "take_directives": {{
    "hook_first_fast": "Specific 1-sentence brief for Take 1 (10-14 scenes, ~250 words, mid re-hook)",
    "story_arc_build": "Specific 1-sentence brief for Take 2 (10-14 scenes, ~265 words, mid re-hook)",
    "twist_and_payoff": "Specific 1-sentence brief for Take 3 (10-14 scenes, ~280 words, loop ending)"
  }}
}}"""

    try:
        raw = gemini_generate_content(prompt, model=get_gemini_model())
        brief = BrainBrief.model_validate(json.loads(strip_json_fences(raw)))
        brief.target_duration_sec = max(95, min(125, brief.target_duration_sec))
        brief.target_scene_count = max(10, min(14, brief.target_scene_count))
        brief.target_word_count = max(230, min(300, brief.target_word_count))

        if not (topic and topic.strip()) and _is_too_similar(brief.topic, recent_topics):
            print(f"[brain] Proposed topic '{brief.topic}' was too close to recent runs; using fresh fallback.")
            brief = _fallback_brief(None, recent_topics, preferred_style, lessons)

        emit_event(
            "brain",
            "completed",
            f"Picked 95-125s topic: '{brief.topic}' ({brief.trend_angle}, {brief.target_scene_count} scenes)",
            run_id=run_id,
            meta={"topic": brief.topic, "trend_angle": brief.trend_angle, "target_duration_sec": brief.target_duration_sec},
        )
        print(f"[brain] Brief ready: '{brief.topic}' ({brief.trend_angle}, target {brief.target_duration_sec}s)")
        return brief
    except Exception as exc:
        print(f"[brain] Gemini brief failed ({exc}); using deterministic fallback.")
        brief = _fallback_brief(topic, recent_topics, preferred_style, lessons)
        emit_event("brain", "warning", f"Fallback brief used after error: {exc}", run_id=run_id)
        return brief


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Pick the next 95-125s story topic and 3-take brief.")
    parser.add_argument("--topic", type=str, default=None)
    args = parser.parse_args()
    print(select_brief(topic=args.topic).model_dump_json(indent=2))
