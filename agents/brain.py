"""Brain Agent: picks the best next story topic and 3-take creative brief.

Uses `story_bible.json`, `output/trends.json`, `output/analytics_snapshot.json`,
and past winning runs in `output/run_*/` to avoid repeating recent topics and
steer hooks/twists toward what performed best.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from pydantic import BaseModel, Field

from agents.config import (
    ANALYTICS_SNAPSHOT_PATH,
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
    ("Half Cup Full Smartness", "Vikram asks for half-cup chai at half price; Raju flips the rule with a hilarious math twist."),
    ("VIP Chair Tax at Chai Corner", "Seth tries reserving the best plastic chair for free; Raju turns it into a viral 'VIP tax' joke."),
    ("Password For Free Biscuit", "Raju adds a clever Wi-Fi password challenge for a free biscuit and Seth falls right into it."),
    ("Double Refund Challenge", "Vikram complains his chai isn't hot enough to get a free refill; Raju proves him wrong with one witty move."),
]


class BrainBrief(BaseModel):
    topic: str
    angle: str
    source: str = "gemini_brain"
    preferred_style: str = "twist_and_payoff"
    featured_characters: list[str] = Field(default_factory=lambda: ["raju", "vikram", "seth"])
    avoid_topics: list[str] = Field(default_factory=list)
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


def _collect_run_history(limit: int = 12) -> tuple[list[str], dict[str, int]]:
    """Return (recent_topics, winning_style_counts) from past runs under output/."""
    recent_topics: list[str] = []
    style_wins: dict[str, int] = {}
    if not OUTPUT_DIR.exists():
        return recent_topics, style_wins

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
            if winner_file:
                for t in meta.get("takes", []):
                    if t.get("file") == winner_file and t.get("style"):
                        st = str(t["style"])
                        style_wins[st] = style_wins.get(st, 0) + 1
                        break
        except Exception:
            continue
    return recent_topics, style_wins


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
) -> BrainBrief:
    if explicit_topic and explicit_topic.strip():
        topic = explicit_topic.strip()
        angle = "Original 2D Hinglish comedy angle tailored for Raju Chai Corner."
        source = "explicit"
    else:
        chosen = next(
            ((t, a) for t, a in FALLBACK_PREMISES if not _is_too_similar(t, recent_topics)),
            FALLBACK_PREMISES[0],
        )
        topic, angle = chosen
        source = "original_fallback"

    return BrainBrief(
        topic=topic,
        angle=angle,
        source=source,
        preferred_style=preferred_style,
        featured_characters=["raju", "vikram", "seth"],
        avoid_topics=recent_topics[:8],
        take_directives={
            "hook_first_fast": "Open with a bold 2-second claim/price shock; rapid banter and snappy punchline.",
            "story_arc_build": "Build playful rivalry between Vikram and Raju with Seth reacting dramatically.",
            "twist_and_payoff": "Set up a clever trick that backfires with a surprising last-second reversal.",
        },
    )


def select_brief(
    topic: str | None = None,
    cfg: ChannelConfig | None = None,
    run_id: str | None = None,
) -> BrainBrief:
    """Select the next non-duplicate story topic and 3-take creative brief."""
    cfg = cfg or load_channel_config()
    story_bible = load_story_bible()
    recent_topics, style_wins = _collect_run_history()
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
        f"Selecting story brief (avoiding {len(recent_topics)} recent topics, top style: {preferred_style})",
        run_id=run_id,
    )

    if not os.getenv("GEMINI_API_KEY", "").strip():
        brief = _fallback_brief(topic, recent_topics, preferred_style)
        emit_event("brain", "completed", f"Selected topic (offline fallback): {brief.topic}", run_id=run_id)
        return brief

    chars = [f"{c['id']} ({c['name']})" for c in story_bible.get("characters", [])]
    topic_rule = (
        f'Keep this exact topic premise: "{topic.strip()}".'
        if topic and topic.strip()
        else (
            "Pick ONE fresh, hilarious, family-friendly street-corner story premise inspired by the "
            "trends below (if relevant) or original everyday Indian humor. Do NOT repeat or closely "
            "resemble any topic in `avoid_topics`."
        )
    )

    prompt = f"""You are the creative Brain/Showrunner for YouTube Shorts channel "{cfg.channel_name}" ({cfg.channel_handle}).
Characters available: {', '.join(chars)}.
Past winning style counts from Judge: {json.dumps(style_wins)}. Preferred style: `{preferred_style}`.
Analytics signal: {analytics_hint}
Recent topics to AVOID repeating: {json.dumps(recent_topics[:10])}
Top Scout trend signals (use only if naturally funny & safe): {json.dumps([t.get('title') for t in trends[:6]])}

Task:
{topic_rule}

Return ONLY valid JSON matching this schema:
{{
  "topic": "Short catchy original Hinglish/English title (3-7 words)",
  "angle": "1 sentence on why this stops viewers from scrolling",
  "source": "{'explicit' if topic and topic.strip() else 'gemini_brain'}",
  "preferred_style": "{preferred_style}",
  "featured_characters": ["raju", "vikram", "seth"],
  "avoid_topics": {json.dumps(recent_topics[:6])},
  "take_directives": {{
    "hook_first_fast": "Specific 1-sentence brief for Take 1",
    "story_arc_build": "Specific 1-sentence brief for Take 2",
    "twist_and_payoff": "Specific 1-sentence brief for Take 3"
  }}
}}"""

    try:
        raw = gemini_generate_content(prompt, model=get_gemini_model())
        brief = BrainBrief.model_validate(json.loads(strip_json_fences(raw)))
        if not (topic and topic.strip()) and _is_too_similar(brief.topic, recent_topics):
            print(f"[brain] Proposed topic '{brief.topic}' was too close to recent runs; using fresh fallback.")
            brief = _fallback_brief(None, recent_topics, preferred_style)
        emit_event(
            "brain",
            "completed",
            f"Picked topic: '{brief.topic}' (style hint: {brief.preferred_style})",
            run_id=run_id,
            meta={"topic": brief.topic, "source": brief.source, "preferred_style": brief.preferred_style},
        )
        print(f"[brain] Brief ready: '{brief.topic}' (preferred style: {brief.preferred_style})")
        return brief
    except Exception as exc:
        print(f"[brain] Gemini brief failed ({exc}); using deterministic fallback.")
        brief = _fallback_brief(topic, recent_topics, preferred_style)
        emit_event("brain", "warning", f"Fallback brief used after error: {exc}", run_id=run_id)
        return brief


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Pick the next story topic and 3-take brief.")
    parser.add_argument("--topic", type=str, default=None)
    args = parser.parse_args()
    print(select_brief(topic=args.topic).model_dump_json(indent=2))
