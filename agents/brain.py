"""Brain Agent v2.2: Human-Style Two-Stage Brain (Spark -> Taste Filter) + 10-Part Sagas.

Stage 1 (Spark):
  Generates 5 raw curiosity/tension sparks blending live trends, `lessons_learned.json`
  (`winner_dna` + weak criteria + viewer performance), and `story_arcs.json`.

Stage 2 (Taste Filter & Arc Decision):
  - If an `active_arc` exists with `episode_number < 10`, advances to `episode_number + 1`,
    resolving 1 open loop, introducing a fresh mini-twist, and requiring a 3-second
    standalone cold-open recap hook for first-time viewers.
  - Otherwise picks the strongest new spark, selects a `pillar` NOT used in the last
    2 arcs/runs, and starts a fresh 10-part saga (`episode 1/10`).
"""

from __future__ import annotations

import json
import os
import random
import re
from datetime import datetime, timezone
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
    load_story_arcs,
    load_story_bible,
    save_story_arcs,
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

TOTAL_ARC_EPISODES = 10

FALLBACK_BY_PILLAR: dict[str, tuple[str, str, list[str]]] = {
    "everyday_twist_fable": (
        "The Borrowed Umbrella Chronicles",
        "A mysterious yellow umbrella keeps passing from family to family with hidden kindness notes.",
        ["Who wrote the first yellow-umbrella note?", "Why does the last owner refuse to claim it?"],
    ),
    "what_if_scenario": (
        "The One-Hour Pause Experiment",
        "What if every clock in the city froze for one peaceful hour every day at 4 PM?",
        ["Who triggered the first 4 PM pause?", "Can one kid keep moving while time stops?"],
    ),
    "micro_documentary": (
        "Secret Origins Of Everyday Things",
        "Each episode uncovers a jaw-dropping real origin behind an object sitting right in your home.",
        ["Which everyday item was actually invented by accident?", "What common myth hides its real inventor?"],
    ),
    "clue_mystery_riddle": (
        "The Clocktower Riddle Trail",
        "Three curious friends follow clever clues left behind by a playful retired watchmaker.",
        ["What does the brass key in the station clock open?", "Why are all clues pointing back to Episode 1?"],
    ),
    "heartwarming_moment": (
        "Notes Inside Library Books",
        "A retired teacher slips encouraging little letters inside library books, sparking a town-wide chain.",
        ["Who started replying to the hidden letters?", "Will the two strangers finally meet?"],
    ),
    "raju_chai_corner": (
        "The 100-Rupee Smart Challenge",
        "Friendly weekly brain-teasers at Raju Chai Corner where Raju, Vikram, and Seth try outsmarting each other.",
        ["Who secretly solved Seth's unbeaten riddle?", "What prize is locked inside the brass tin?"],
    ),
}


class BrainBrief(BaseModel):
    topic: str
    angle: str
    trend_angle: str = "new_trend_format"
    format_mode: str = "everyday_twist_fable"
    content_pillar: str = "everyday_twist_fable"
    audience_profile: str = "universal_all_ages_family_safe"
    source: str = "two_stage_brain"
    # 10-part saga fields
    arc_id: str | None = None
    arc_title: str | None = None
    arc_premise: str | None = None
    episode_number: int = 1
    total_episodes: int = TOTAL_ARC_EPISODES
    open_loops: list[str] = Field(default_factory=list)
    loop_to_resolve: str = ""
    recap_summary: str = ""
    standalone_recap_hook: str = ""
    sparks: list[str] = Field(default_factory=list)
    # Length & pacing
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


def _generate_arc_id() -> str:
    return datetime.now(timezone.utc).strftime("arc_%Y%m%d_%H%M%S")


def load_lessons_learned() -> dict[str, Any]:
    """Load persisted self-learning memory including winner_dna and viewer_performance."""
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
        "viewer_performance": {},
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
    blocked_pillars: list[str],
) -> str:
    """Pick a pillar strictly NOT used in the last 2 arcs/runs using configured weights."""
    blocked = set(blocked_pillars[:2])
    eligible = [(pid, w) for pid, w in pillars if pid not in blocked]
    if not eligible:
        eligible = pillars
    ids = [pid for pid, _ in eligible]
    weights = [max(0.01, w) for _, w in eligible]
    return random.choices(ids, weights=weights, k=1)[0]


def refresh_lessons_from_history() -> dict[str, Any]:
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
        return list(json.loads(TRENDS_PATH.read_text(encoding="utf-8")).get("candidates", []))[:limit]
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


def _stage1_sparks_offline(
    chosen_pillar: str,
    trends: list[dict[str, Any]],
    lessons: dict[str, Any],
) -> list[str]:
    fb_title, fb_premise, _ = FALLBACK_BY_PILLAR.get(chosen_pillar, FALLBACK_BY_PILLAR["everyday_twist_fable"])
    sparks = [
        f"{fb_title}: {fb_premise}",
        f"Spin-off twist inside {chosen_pillar}: a quiet clue everyone missed in the first 5 seconds.",
        f"Cross-generational angle: a grandparent teaches a clever shortcut that beats modern tech.",
    ]
    for t in trends[:2]:
        sparks.append(f"Trend-inspired ({t.get('trend_angle', 'riding_trend')}): {t.get('title')} reimagined for all ages.")
    return sparks[:5]


def _stage1_generate_sparks(
    cfg: ChannelConfig,
    chosen_pillar: str,
    active_arc: dict[str, Any] | None,
    trends: list[dict[str, Any]],
    lessons: dict[str, Any],
    analytics_hint: str,
    recent_topics: list[str],
) -> list[str]:
    """Stage 1 (Spark): brainstorm 5 raw curiosity/tension sparks before filtering."""
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return _stage1_sparks_offline(chosen_pillar, trends, lessons)

    arc_context = (
        f"ACTIVE SAGA: '{active_arc['title']}' (Ep {active_arc['episode_number']}/{active_arc['total_episodes']}). "
        f"Open loops: {active_arc.get('open_loops', [])}. Recap: {active_arc.get('recap_summary', '')}"
        if active_arc
        else f"NO active saga — starting a brand-new 10-part saga in pillar `{chosen_pillar}`."
    )
    prompt = f"""STAGE 1 — RAW CREATIVE SPARKS for "{cfg.channel_name}" ({cfg.channel_handle}).
Audience: {cfg.audience_profile} (kids, teens, parents, grandparents — zero profanity/dark themes).
{arc_context}
Winner DNA: {json.dumps(lessons.get('winner_dna', {}))}
Weak criteria to fix: {json.dumps(lessons.get('lowest_scoring_criteria', {}))}
Viewer performance: {analytics_hint}
Avoid repeating: {json.dumps(recent_topics[:8])}
Trend signals: {json.dumps([t.get('title') for t in trends[:6]])}

Brainstorm EXACTLY 5 sharp, high-curiosity story sparks (each 1 sentence, family-safe).
Return ONLY valid JSON: {{"sparks": ["spark 1", "spark 2", "spark 3", "spark 4", "spark 5"]}}"""

    try:
        raw = gemini_generate_content(prompt, model=get_gemini_model())
        parsed = json.loads(strip_json_fences(raw))
        sparks = [str(s).strip() for s in parsed.get("sparks", []) if str(s).strip()][:5]
        if len(sparks) >= 3:
            return sparks
    except Exception as exc:
        print(f"[brain] Stage 1 spark fallback: {exc}")
    return _stage1_sparks_offline(chosen_pillar, trends, lessons)


def _ensure_new_arc_in_store(
    arcs_data: dict[str, Any],
    arc_id: str,
    title: str,
    premise: str,
    pillar: str,
    open_loops: list[str],
    recap_summary: str,
) -> dict[str, Any]:
    new_arc = {
        "arc_id": arc_id,
        "title": title,
        "premise": premise,
        "pillar": pillar,
        "characters": ["raju", "vikram", "seth"],
        "episode_number": 0,  # judge.py advances to 1 once Episode 1 is scored & approved
        "total_episodes": TOTAL_ARC_EPISODES,
        "open_loops": open_loops[:4],
        "recap_summary": recap_summary,
        "status": "active",
        "created_at": utc_now_iso(),
    }
    arcs_data["active_arc"] = new_arc
    save_story_arcs(arcs_data)
    return new_arc


def _fallback_brief(
    explicit_topic: str | None,
    active_arc: dict[str, Any] | None,
    next_ep: int,
    chosen_pillar: str,
    recent_topics: list[str],
    blocked_pillars: list[str],
    sparks: list[str],
    cfg: ChannelConfig,
    lessons: dict[str, Any],
    arcs_data: dict[str, Any],
) -> BrainBrief:
    if active_arc:
        arc_id = active_arc["arc_id"]
        arc_title = active_arc["title"]
        arc_premise = active_arc["premise"]
        open_loops = list(active_arc.get("open_loops", []))
        loop_to_resolve = open_loops[0] if open_loops else "Reveal a hidden clue from last episode"
        recap_summary = active_arc.get("recap_summary") or arc_premise
        topic = explicit_topic.strip() if (explicit_topic and explicit_topic.strip()) else f"{arc_title}: Episode {next_ep} Twist"
        recap_hook = (
            f"Pichle part mein {recap_summary[:65]} — ab dekho naya twist!"
            if next_ep > 1
            else ""
        )
        angle = f"Advances {arc_title} to Part {next_ep}/{TOTAL_ARC_EPISODES} while staying 100% enjoyable standalone."
        source = "explicit" if (explicit_topic and explicit_topic.strip()) else "saga_continuation"
        trend_angle = "new_trend_format"
    else:
        fb_title, fb_premise, fb_loops = FALLBACK_BY_PILLAR.get(
            chosen_pillar, FALLBACK_BY_PILLAR["everyday_twist_fable"]
        )
        arc_title = explicit_topic.strip() if (explicit_topic and explicit_topic.strip()) else fb_title
        arc_premise = fb_premise
        arc_id = _generate_arc_id()
        open_loops = fb_loops
        loop_to_resolve = ""
        recap_summary = fb_premise
        recap_hook = ""
        topic = arc_title
        angle = f"Launches a fresh 10-part all-ages saga in pillar '{chosen_pillar}'."
        source = "explicit" if (explicit_topic and explicit_topic.strip()) else "saga_launch_fallback"
        trend_angle = "new_trend_format"
        _ensure_new_arc_in_store(arcs_data, arc_id, arc_title, arc_premise, chosen_pillar, open_loops, recap_summary)

    return BrainBrief(
        topic=topic,
        angle=angle,
        trend_angle=trend_angle,
        format_mode=chosen_pillar,
        content_pillar=chosen_pillar,
        audience_profile=cfg.audience_profile,
        source=source,
        arc_id=arc_id,
        arc_title=arc_title,
        arc_premise=arc_premise,
        episode_number=next_ep,
        total_episodes=TOTAL_ARC_EPISODES,
        open_loops=open_loops,
        loop_to_resolve=loop_to_resolve,
        recap_summary=recap_summary,
        standalone_recap_hook=recap_hook,
        sparks=sparks,
        avoid_topics=recent_topics[:10],
        avoid_formats=blocked_pillars[:2],
        retired_hooks=lessons.get("retired_hooks", [])[-8:],
        lessons_applied=[
            f"Two-stage Brain selected [{chosen_pillar}] Part {next_ep}/{TOTAL_ARC_EPISODES}.",
            "Enforced universal all-ages family-safe tone & 95-125s pacing.",
        ],
        take_directives={
            "proven_format": (
                f"3s standalone recap hook + resolve '{loop_to_resolve}' + fresh cliffhanger."
                if next_ep > 1
                else "3s curiosity hook + rising stakes + satisfying Episode 1 mini-payoff & cliffhanger."
            ),
            "perspective_twist": "Retell the exact same episode conflict from an unexpected alternate POV.",
            "experimental_wildcard": "Bold experimental structure (countdown clues, reverse reveal, or viewer-guess pause).",
        },
    )


def select_brief(
    topic: str | None = None,
    cfg: ChannelConfig | None = None,
    run_id: str | None = None,
) -> BrainBrief:
    """Run v2.2 two-stage Brain (Stage 1 Sparks -> Stage 2 Taste Filter & 10-Part Saga Decision)."""
    cfg = cfg or load_channel_config()
    story_bible = load_story_bible()
    formats_cfg = story_bible.get("formats", {})
    pillars = _get_pillars_with_weights(cfg)

    lessons = refresh_lessons_from_history()
    recent_topics, recent_pillars, _, _ = _collect_run_history(limit=10)
    arcs_data = load_story_arcs()
    trends = _load_trends_summary()
    analytics_hint = _load_analytics_hint()

    # Check if an active saga still has episodes left (< 10)
    active_arc = arcs_data.get("active_arc")
    if active_arc and (
        active_arc.get("status") != "active"
        or int(active_arc.get("episode_number", 0)) >= int(active_arc.get("total_episodes", TOTAL_ARC_EPISODES))
    ):
        active_arc = None

    completed_arc_pillars = [
        str(a.get("pillar", "")) for a in reversed(arcs_data.get("completed_arcs", [])[-2:]) if a.get("pillar")
    ]
    blocked_pillars = list(dict.fromkeys([*recent_pillars[:2], *completed_arc_pillars]))[:2]

    if active_arc:
        chosen_pillar = str(active_arc.get("pillar") or _choose_weighted_pillar(pillars, blocked_pillars))
        next_ep = int(active_arc.get("episode_number", 0)) + 1
    else:
        chosen_pillar = _choose_weighted_pillar(pillars, blocked_pillars)
        next_ep = 1

    emit_event(
        "brain",
        "started",
        f"Stage 1 Spark -> [{chosen_pillar}] Part {next_ep}/{TOTAL_ARC_EPISODES}",
        run_id=run_id,
    )

    # STAGE 1: Generate 5 raw curiosity/tension sparks
    sparks = _stage1_sparks_offline(chosen_pillar, trends, lessons)
    if os.getenv("GEMINI_API_KEY", "").strip():
        sparks = _stage1_generate_sparks(cfg, chosen_pillar, active_arc, trends, lessons, analytics_hint, recent_topics)

    if not os.getenv("GEMINI_API_KEY", "").strip():
        brief = _fallback_brief(
            topic, active_arc, next_ep, chosen_pillar, recent_topics, blocked_pillars, sparks, cfg, lessons, arcs_data
        )
        emit_event("brain", "completed", f"Brief ready [{brief.content_pillar}] Ep {brief.episode_number}/{brief.total_episodes}: '{brief.topic}'", run_id=run_id)
        return brief

    # STAGE 2: Taste Filter & Arc Decision
    if active_arc:
        arc_instruction = (
            f"CONTINUE ACTIVE 10-PART SAGA:\n"
            f"- arc_id: {active_arc['arc_id']}\n"
            f"- title: {active_arc['title']}\n"
            f"- premise: {active_arc['premise']}\n"
            f"- pillar: {chosen_pillar}\n"
            f"- episode_number: {next_ep} of {TOTAL_ARC_EPISODES}\n"
            f"- open_loops: {json.dumps(active_arc.get('open_loops', []))}\n"
            f"- recap_summary: {active_arc.get('recap_summary', '')}\n"
            f"REQUIREMENTS: Resolve 1 open loop, introduce a fresh mini-twist, end with a forward cliffhanger (unless Ep 10 finale!). "
            + (
                "Because this is Episode 2..10, write a punchy 3-second `standalone_recap_hook` so a brand-new viewer immediately understands."
                if next_ep > 1
                else ""
            )
        )
    else:
        arc_instruction = (
            f"LAUNCH A BRAND-NEW 10-PART SAGA in pillar `{chosen_pillar}` "
            f"({formats_cfg.get(chosen_pillar, {}).get('description', '')}). "
            f"Episode 1 of {TOTAL_ARC_EPISODES}. Pick the strongest spark above (do NOT repeat `avoid_topics`)."
        )

    topic_rule = f'Respect explicit topic premise: "{topic.strip()}".' if (topic and topic.strip()) else "Use the best Stage-1 spark."

    prompt = f"""STAGE 2 — TASTE FILTER & ARC DECISION for "{cfg.channel_name}" ({cfg.channel_handle}).
AUDIENCE: `{cfg.audience_profile}` (clear simple Hindi/Hinglish/English, ZERO profanity/dark/mature themes, all generations).
Stage 1 Sparks: {json.dumps(sparks)}
{arc_instruction}
{topic_rule}
Winner DNA: {json.dumps(lessons.get('winner_dna', {}))}
Retired hooks (DO NOT reuse): {json.dumps(lessons.get('retired_hooks', [])[-6:])}
Recent topics to AVOID: {json.dumps(recent_topics[:10])}

Return ONLY valid JSON:
{{
  "topic": "Short catchy episode title (3-8 words)",
  "angle": "1 sentence on why first-time & returning viewers watch past 90s",
  "trend_angle": "riding_trend or new_trend_format",
  "arc_title": "{active_arc['title'] if active_arc else 'Memorable 10-part series name'}",
  "arc_premise": "{active_arc['premise'] if active_arc else '1-2 sentence series premise'}",
  "open_loops": ["open loop 1", "open loop 2"],
  "loop_to_resolve": "The specific open loop resolved in this episode",
  "recap_summary": "1-sentence recap of where the saga stands going into this episode",
  "standalone_recap_hook": "{'Punchy 3-second standalone cold-open recap' if next_ep > 1 else ''}",
  "target_duration_sec": 105,
  "target_scene_count": 12,
  "target_word_count": 265,
  "lessons_applied": ["1-2 concrete improvements applied from winner_dna"],
  "take_directives": {{
    "proven_format": "1-sentence brief for Take 1 (proven hook + ~45s re-hook + payoff)",
    "perspective_twist": "1-sentence brief for Take 2 (alternate POV of same episode)",
    "experimental_wildcard": "1-sentence BOLD experimental brief for Take 3"
  }}
}}"""

    try:
        raw = gemini_generate_content(prompt, model=get_gemini_model())
        parsed = json.loads(strip_json_fences(raw))
        arc_id = active_arc["arc_id"] if active_arc else _generate_arc_id()
        arc_title = (active_arc["title"] if active_arc else str(parsed.get("arc_title") or parsed.get("topic") or "New Saga")).strip()
        arc_premise = (active_arc["premise"] if active_arc else str(parsed.get("arc_premise") or parsed.get("angle") or "")).strip()
        open_loops = [str(x).strip() for x in (parsed.get("open_loops") or []) if str(x).strip()][:4]

        if not active_arc:
            _ensure_new_arc_in_store(
                arcs_data, arc_id, arc_title, arc_premise, chosen_pillar,
                open_loops or ["What happens next in Episode 2?"],
                str(parsed.get("recap_summary") or arc_premise),
            )

        brief = BrainBrief(
            topic=str(parsed.get("topic") or arc_title).strip(),
            angle=str(parsed.get("angle") or arc_premise).strip(),
            trend_angle=str(parsed.get("trend_angle") or "new_trend_format"),
            format_mode=chosen_pillar,
            content_pillar=chosen_pillar,
            audience_profile=cfg.audience_profile,
            source="two_stage_brain",
            arc_id=arc_id,
            arc_title=arc_title,
            arc_premise=arc_premise,
            episode_number=next_ep,
            total_episodes=TOTAL_ARC_EPISODES,
            open_loops=open_loops,
            loop_to_resolve=str(parsed.get("loop_to_resolve") or ""),
            recap_summary=str(parsed.get("recap_summary") or arc_premise),
            standalone_recap_hook=str(parsed.get("standalone_recap_hook") or ""),
            sparks=sparks,
            target_duration_sec=max(95, min(125, int(parsed.get("target_duration_sec") or 105))),
            target_scene_count=max(10, min(14, int(parsed.get("target_scene_count") or 12))),
            target_word_count=max(230, min(300, int(parsed.get("target_word_count") or 265))),
            avoid_topics=recent_topics[:10],
            avoid_formats=blocked_pillars[:2],
            retired_hooks=lessons.get("retired_hooks", [])[-6:],
            lessons_applied=[str(x) for x in parsed.get("lessons_applied", [])][:4],
            take_directives=dict(parsed.get("take_directives") or {}),
        )
        if not active_arc and not (topic and topic.strip()) and _is_too_similar(brief.topic, recent_topics):
            print(f"[brain] Topic '{brief.topic}' too similar to recent runs; switching to fresh fallback.")
            brief = _fallback_brief(
                None, None, 1, chosen_pillar, recent_topics, blocked_pillars, sparks, cfg, lessons, arcs_data
            )

        emit_event(
            "brain",
            "completed",
            f"[{brief.content_pillar}] Part {brief.episode_number}/{brief.total_episodes}: '{brief.topic}'",
            run_id=run_id,
            meta={"arc_id": brief.arc_id, "episode_number": brief.episode_number, "pillar": brief.content_pillar},
        )
        print(f"[brain] Ready: [{brief.content_pillar}] '{brief.arc_title}' Part {brief.episode_number}/{brief.total_episodes} -> '{brief.topic}'")
        return brief
    except Exception as exc:
        print(f"[brain] Stage 2 fallback ({exc})")
        brief = _fallback_brief(
            topic, active_arc, next_ep, chosen_pillar, recent_topics, blocked_pillars, sparks, cfg, lessons, arcs_data
        )
        emit_event("brain", "warning", f"Fallback brief used after error: {exc}", run_id=run_id)
        return brief


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run v2.2 two-stage Brain & 10-part saga planner.")
    parser.add_argument("--topic", type=str, default=None)
    args = parser.parse_args()
    print(select_brief(topic=args.topic).model_dump_json(indent=2))
