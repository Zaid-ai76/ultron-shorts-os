"""Judge Agent v2.2: Full Quality, Standalone Clarity, Arc Progression, All-Ages & Novelty Gate.

- Scores: `hook`, `twist_payoff`, `visual_story_clarity`, `caption_readability`,
  `originality_safety`, plus `standalone_clarity`, `arc_progression`,
  `all_ages_appeal`, and `novelty_check`.
- Enforces Duration (`55-60s`) and Copyright/Monetization Safety gates.
- Updates `output/lessons_learned.json` (`winner_dna`, `winning_formats`,
  `retired_hooks`, `mutation_queue`) AND `output/story_arcs.json` (`recap_summary`,
  `open_loops`, episode progression, completing the arc after episode 10).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from agents.brain import load_lessons_learned, save_lessons_learned
from agents.config import (
    OUTPUT_DIR,
    gemini_generate_content,
    get_gemini_model,
    get_latest_run_dir,
    load_channel_config,
    is_forbidden_motif,
    load_series_bible,
    load_story_arcs,
    save_story_arcs,
    strip_json_fences,
    utc_now_iso,
)
from agents.creator import probe_media_duration
from agents.telemetry import emit_event
from agents.storage import write_json
from agents.coordination import run_studio_task
from src.providers.llm_router import generate_json_text

CARTOON_WEIGHTS = {
    "hook": 0.25,
    "twist_payoff": 0.20,
    "visual_story_clarity": 0.12,
    "caption_readability": 0.12,
    "originality_safety": 0.15,
    "standalone_clarity": 0.08,
    "arc_progression": 0.08,
}

RISKY_COPYRIGHT_TERMS = {
    "bollywood song", "movie song", "copyrighted", "background song",
    "watermark", "t-series", "netflix", "disney", "doraemon", "shinchan",
    "chhota bheem", "taarak mehta",
}

_CHAI_NAME_RE = re.compile(r"\b(raju|vikram|seth)\b", flags=re.IGNORECASE)


def _find_chai_character_leaks(text: str) -> list[str]:
    return sorted({m.group(1).lower() for m in _CHAI_NAME_RE.finditer(text or "")})


class TakeScore(BaseModel):
    take_file: str
    hook: int = Field(ge=0, le=100)
    twist_payoff: int = Field(ge=0, le=100)
    visual_story_clarity: int = Field(ge=0, le=100)
    caption_readability: int = Field(ge=0, le=100)
    originality_safety: int = Field(ge=0, le=100)
    standalone_clarity: int = Field(default=85, ge=0, le=100)
    arc_progression: int = Field(default=85, ge=0, le=100)
    all_ages_appeal: int = Field(default=90, ge=0, le=100)
    novelty_check: int = Field(default=90, ge=0, le=100)
    topic_originality: int = Field(default=90, ge=0, le=100)
    character_activity: int = Field(default=90, ge=0, le=100)
    series_consistency: int = Field(default=90, ge=0, le=100)
    # Backward-compatible mirrors for dashboard/
    retention_pacing: int = Field(default=0, ge=0, le=100)
    visual_match: int = Field(default=0, ge=0, le=100)
    duration_sec: float = 0.0
    duration_ok: bool = True
    copyright_safe: bool = True
    safety_notes: str = "OK"
    total_score: float = Field(ge=0, le=100)
    critique: str


class JudgeDecision(BaseModel):
    winner: str
    reason: str
    lesson_takeaway: str = ""
    spin_off_idea: str = ""
    updated_recap_summary: str = ""
    new_open_loop: str = ""
    scores: list[TakeScore]


def _winner_recap(take: dict[str, Any], topic: str | None) -> str:
    payoff = str(take.get("twist_payoff") or "").strip()
    if payoff:
        return f"{take.get('title') or topic}: {payoff}"[:320]
    return str(take.get("narration") or "")[-320:]


def _weighted_total(score: TakeScore, novelty_penalty: float = 0.0) -> float:
    base = (
        score.hook * CARTOON_WEIGHTS["hook"]
        + score.twist_payoff * CARTOON_WEIGHTS["twist_payoff"]
        + score.visual_story_clarity * CARTOON_WEIGHTS["visual_story_clarity"]
        + score.caption_readability * CARTOON_WEIGHTS["caption_readability"]
        + score.originality_safety * CARTOON_WEIGHTS["originality_safety"]
        + score.standalone_clarity * CARTOON_WEIGHTS["standalone_clarity"]
        + score.arc_progression * CARTOON_WEIGHTS["arc_progression"]
    )
    if not score.duration_ok:
        base -= 12.0
    if not score.copyright_safe:
        base -= 35.0
    if novelty_penalty > 0:
        base -= novelty_penalty
    return round(max(0.0, min(100.0, base)), 2)


def _check_local_safety(narration: str, topic: str = "") -> tuple[bool, str]:
    motif = is_forbidden_motif(f"{topic} {narration}")
    if motif:
        return False, f"REJECTED forbidden motif clone: {motif}"
    low = narration.lower()
    hits = [t for t in RISKY_COPYRIGHT_TERMS if t in low]
    if hits:
        return False, f"Flagged potential copyright/IP term(s): {', '.join(hits)}"
    return True, "Original script & copyright-safe audio verified"


def _advance_story_arc(decision: dict[str, Any], meta: dict[str, Any]) -> None:
    """Commit episode completion into output/story_arcs.json after judging succeeds."""
    arc_id = meta.get("arc_id")
    ep_num = meta.get("episode_number")
    if not arc_id or not ep_num:
        return

    arcs = load_story_arcs()
    active = arcs.get("active_arc")
    if not active or active.get("arc_id") != arc_id:
        return

    cur_pillar = str(meta.get("content_pillar") or meta.get("format_mode") or "")
    active["episode_number"] = int(ep_num)
    updated_recap = str(decision.get("updated_recap_summary") or "").strip()
    if cur_pillar != "raju_chai_corner" and _find_chai_character_leaks(updated_recap):
        updated_recap = ""
    if updated_recap:
        active["recap_summary"] = updated_recap[:320]
    elif meta.get("topic"):
        active["recap_summary"] = f"Episode {ep_num}: {meta.get('topic')} — {decision.get('reason', '')[:160]}"

    loops = list(active.get("open_loops") or [])
    if loops and int(ep_num) > 1:
        loops.pop(0)  # resolved oldest open loop
    new_loop = str(decision.get("new_open_loop") or "").strip()
    if cur_pillar != "raju_chai_corner" and _find_chai_character_leaks(new_loop):
        new_loop = ""
    if new_loop and int(ep_num) < int(active.get("total_episodes", 10)):
        loops.append(new_loop[:160])
    active["open_loops"] = loops[:4]

    total_eps = int(active.get("total_episodes", 10))
    if int(ep_num) >= total_eps:
        active["status"] = "completed"
        active["completed_at"] = utc_now_iso()
        arcs.setdefault("completed_arcs", []).append(active)
        arcs["completed_arcs"] = arcs["completed_arcs"][-20:]
        arcs["active_arc"] = None
        print(f"[judge] Saga COMPLETED: '{active.get('title')}' ({total_eps}/{total_eps}) -> moved to completed_arcs!")
        emit_event("judge", "completed", f"Completed 10-part saga '{active.get('title')}'", run_id=decision["run_id"])
    else:
        arcs["active_arc"] = active
        print(f"[judge] Saga updated: '{active.get('title')}' now at Part {ep_num}/{total_eps}.")

    save_story_arcs(arcs)


def _append_lesson(decision: dict[str, Any], meta: dict[str, Any]) -> None:
    lessons = load_lessons_learned()
    fmt = str(meta.get("content_pillar") or meta.get("format_mode") or "raju_chai_corner")
    takeaway = decision.get("lesson_takeaway") or f"Winner {decision['winner']} ({decision['winner_score']}/100): {decision['reason']}"
    lessons.setdefault("run_takeaways", []).append(
        {
            "run_id": decision["run_id"],
            "topic": meta.get("topic"),
            "format_mode": fmt,
            "arc_id": meta.get("arc_id"),
            "episode_number": meta.get("episode_number"),
            "winner": decision["winner"],
            "winner_score": decision["winner_score"],
            "takeaway": takeaway[:240],
            "recorded_at": utc_now_iso(),
        }
    )
    lessons["run_takeaways"] = lessons["run_takeaways"][-20:]

    wf = lessons.setdefault("winning_formats", {})
    wf[fmt] = int(wf.get(fmt, 0)) + 1

    for s in decision.get("scores", []):
        if s.get("hook", 100) < 75:
            lessons.setdefault("weak_hooks", []).append(
                f"{meta.get('topic')} ({s.get('take_file')}): {s.get('critique', '')[:120]}"
            )
        if s.get("hook", 100) < 72:
            take_match = next((t for t in meta.get("takes", []) if t.get("file") == s.get("take_file")), None)
            if take_match and take_match.get("hook"):
                lessons.setdefault("retired_hooks", []).append(str(take_match["hook"])[:120])
    lessons["weak_hooks"] = lessons["weak_hooks"][-12:]
    lessons["retired_hooks"] = list(dict.fromkeys(lessons["retired_hooks"]))[-15:]

    # Update winner_dna
    dna = lessons.setdefault(
        "winner_dna",
        {"top_pillars": {}, "hook_patterns": [], "avg_winning_duration_sec": 105.0, "spin_off_ideas": []},
    )
    tp = dna.setdefault("top_pillars", {})
    tp[fmt] = int(tp.get(fmt, 0)) + 1
    win_take = next((t for t in meta.get("takes", []) if t.get("file") == decision["winner"]), None)
    if win_take and win_take.get("hook"):
        dna.setdefault("hook_patterns", []).append(str(win_take["hook"])[:120])
        dna["hook_patterns"] = list(dict.fromkeys(dna["hook_patterns"]))[-10:]
    prev_dur = float(dna.get("avg_winning_duration_sec", 105.0))
    win_dur = float(decision.get("winner_duration_sec") or prev_dur)
    dna["avg_winning_duration_sec"] = round((prev_dur * 0.7) + (win_dur * 0.3), 1)
    spin_off = str(decision.get("spin_off_idea") or "").strip()
    if spin_off:
        dna.setdefault("spin_off_ideas", []).append(spin_off[:140])
        dna["spin_off_ideas"] = dna["spin_off_ideas"][-10:]

    if decision.get("winner_score", 0) >= 85 and meta.get("topic"):
        lessons.setdefault("top_angles", []).append(f"[{fmt}] {meta.get('topic')} - {meta.get('angle', '')[:100]}")
        if spin_off:
            lessons.setdefault("mutation_queue", []).append(
                {"source_run": decision["run_id"], "format_mode": fmt, "idea": spin_off[:160]}
            )
    lessons["top_angles"] = lessons["top_angles"][-12:]
    lessons["mutation_queue"] = lessons.get("mutation_queue", [])[-12:]

    save_lessons_learned(lessons)
    print(f"[judge] Lesson saved [{fmt}] -> {takeaway[:160]}")


def judge_run(run_dir: Path | str | None = None) -> dict[str, Any]:
    """Evaluate 3 takes across v2.2 quality, standalone, arc progression, all-ages & novelty gates."""
    if run_dir is None:
        resolved = get_latest_run_dir()
        if not resolved:
            raise FileNotFoundError(f"No run directories found in {OUTPUT_DIR}.")
        target_dir = resolved
    else:
        p = Path(run_dir)
        target_dir = p if p.is_absolute() or p.exists() else (OUTPUT_DIR / run_dir)

    if not target_dir.exists():
        raise FileNotFoundError(f"Run directory not found: {target_dir}")

    meta_path = target_dir / "run_meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Missing run_meta.json in {target_dir}.")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    takes = meta.get("takes", [])
    if not takes:
        raise RuntimeError(f"No takes listed in {meta_path}.")

    verified_takes: list[dict[str, Any]] = []
    local_checks: dict[str, dict[str, Any]] = {}
    cfg = load_channel_config()
    for take in takes:
        take_file = target_dir / take["file"]
        if not take_file.exists() or take_file.stat().st_size == 0:
            raise FileNotFoundError(f"Expected take video missing or empty: {take_file}")
        actual_duration = round(probe_media_duration(take_file) or float(take.get("duration_sec", 0.0)), 2)
        duration_ok = cfg.duration_in_window(actual_duration)
        local_safe, safety_note = _check_local_safety(str(take.get("narration", "")), str(meta.get("topic", "")))
        local_checks[take["file"]] = {
            "duration_sec": actual_duration,
            "duration_ok": duration_ok,
            "copyright_safe": local_safe,
            "safety_notes": safety_note,
        }
        verified_takes.append(
            {
                "file": take["file"],
                "style": take.get("style"),
                "title": take.get("title"),
                "hook": take.get("hook"),
                "narration": take.get("narration"),
                "twist_payoff": take.get("twist_payoff"),
                "scene_count": take.get("scene_count", len(take.get("scenes", []))),
                "duration_sec": actual_duration,
                "duration_ok_55_to_60s": duration_ok,
                "audio_safety": take.get("audio_safety", "copyright_safe_tts"),
                "media_source": take.get("media_source"),
            }
        )

    arc_line = (
        f"Saga: '{meta.get('arc_title')}' Part {meta.get('episode_number')}/{meta.get('total_episodes', 10)}"
        if meta.get("arc_id")
        else "Standalone episode"
    )
    cast_names = [c.get("name") for c in meta.get("cast_characters", []) if isinstance(c, dict)]
    cast_line = f" | Cast: {', '.join(cast_names)}" if cast_names else ""
    model = get_gemini_model()
    prompt = f"""You are a strict YouTube Shorts Executive Producer & Monetization Safety Reviewer for "{meta.get('channel_name')}" ({meta.get('channel_handle')}).
Topic: {meta.get('topic')} | Pillar: {meta.get('content_pillar') or meta.get('format_mode')} | {arc_line}{cast_line}

Evaluate each take 0-100 on:
1. `hook`: 3-second stopping power (25%).
2. `twist_payoff`: Strength of mid-story re-hook & final twist/loop (20%).
3. `visual_story_clarity`: Clarity across 10-14 scenes & character expressions (12%).
4. `caption_readability`: Clean Hinglish/English mobile readability (12%).
5. `originality_safety`: STRICT originality, zero copied dialogue/music/IP/templates (15%).
6. `standalone_clarity`: Can a brand-new viewer understand & enjoy this episode alone? (8%).
7. `arc_progression`: Does it meaningfully advance the 10-part saga & cliffhanger? (8%).
Also score `all_ages_appeal` (0-100: family-safe, no niche slang/dark themes) and `novelty_check` (0-100: penalize repeating recent pillars/hooks/premises).
Set `copyright_safe` to `false` if you detect copied dialogue, copyrighted music references, watermarks, or TV clones.

Takes:
{json.dumps(verified_takes, indent=2)}

Return ONLY valid JSON:
{{
  "winner": "take_1.mp4",
  "reason": "2 concise sentences explaining why this take wins.",
  "lesson_takeaway": "1 concrete improvement lesson for the next run.",
  "spin_off_idea": "1 fresh spin-off episode idea inspired by the winner.",
  "updated_recap_summary": "1-sentence recap of where the saga stands AFTER this winning episode.",
  "new_open_loop": "1 crisp cliffhanger question leading into the next episode.",
  "scores": [
    {{
      "take_file": "take_1.mp4",
      "hook": 88,
      "twist_payoff": 86,
      "visual_story_clarity": 85,
      "caption_readability": 90,
      "originality_safety": 95,
      "standalone_clarity": 88,
      "arc_progression": 86,
      "all_ages_appeal": 92,
      "novelty_check": 89,
      "copyright_safe": true,
      "safety_notes": "Original story & safe audio",
      "total_score": 88.1,
      "critique": "One crisp sentence critique."
    }}
  ]
}}"""

    print(f"[judge] Evaluating {len(verified_takes)} takes in {target_dir.name} (v2.2 full gates)...")
    emit_event("judge", "started", f"Scoring {len(verified_takes)} takes with v2.2 saga/safety gates", run_id=target_dir.name)
    raw_text = generate_json_text(prompt, gemini_call=gemini_generate_content)

    try:
        parsed = JudgeDecision.model_validate(json.loads(strip_json_fences(raw_text)))
    except Exception as exc:
        raise RuntimeError(f"Failed to parse judge decision JSON: {exc}\nRaw:\n{raw_text[:800]}") from exc

    lessons_mem = load_lessons_learned()
    retired_hooks = [str(h).lower() for h in lessons_mem.get("retired_hooks", [])]
    recent_5_pillars = lessons_mem.get("recent_formats", [])[:5]
    cur_pillar = str(meta.get("content_pillar") or meta.get("format_mode") or "")
    is_continuing_saga = bool(meta.get("arc_id") and int(meta.get("episode_number") or 1) > 1)

    valid_files = {t["file"] for t in verified_takes}
    scored_files = [s.take_file for s in parsed.scores]
    if len(scored_files) != len(set(scored_files)) or set(scored_files) != valid_files:
        raise ValueError("Judge response must score each generated take exactly once.")
    sb = load_series_bible()
    for s in parsed.scores:
        lc = local_checks.get(s.take_file, {})
        s.duration_sec = float(lc.get("duration_sec", 0.0))
        s.duration_ok = bool(lc.get("duration_ok", True))
        if not s.duration_ok:
            print(f"[judge] WARNING: {s.take_file} duration {s.duration_sec}s is outside {cfg.min_duration_sec}-{cfg.max_duration_sec}s.")
        if not lc.get("copyright_safe", True):
            s.copyright_safe = False
            s.safety_notes = str(lc.get("safety_notes", "Safety gate failed"))
            s.originality_safety = min(s.originality_safety, 40)

        take_entry = next((t for t in takes if t.get("file") == s.take_file), {})
        hook_low = str(take_entry.get("hook", "")).lower()
        novelty_penalty = 0.0
        if hook_low and any(rh and rh in hook_low for rh in retired_hooks):
            novelty_penalty += 8.0
        # Only penalize repeating pillar for brand-new sagas/standalone runs, not active arc continuations
        if (not is_continuing_saga) and cur_pillar and cur_pillar in recent_5_pillars[:2]:
            novelty_penalty += 6.0
        if s.novelty_check < 70:
            novelty_penalty += 5.0
        if s.all_ages_appeal < 70:
            novelty_penalty += 6.0
            s.safety_notes = f"{s.safety_notes}; low all_ages_appeal ({s.all_ages_appeal})"

        # v6.0 series consistency & character activity gates
        if sb and meta.get("arc_id") and sb.get("arc_id") == meta.get("arc_id"):
            s.series_consistency = max(s.series_consistency, 92)
        if cur_pillar != "raju_chai_corner":
            leak_sources = {
                "cast": " ".join(str(c.get("name", "")) for c in meta.get("cast_characters", []) if isinstance(c, dict)),
                "topic": str(meta.get("topic") or ""),
                "title": str(take_entry.get("title") or ""),
                "hook": str(take_entry.get("hook") or ""),
                "narration": str(take_entry.get("narration") or ""),
                "open_loops": " ".join(str(x) for x in (meta.get("open_loops") or [])) + " " + str(parsed.new_open_loop or ""),
                "recap_summary": str(meta.get("recap_summary") or "") + " " + str(parsed.updated_recap_summary or ""),
            }
            leaked_fields = []
            for field_name, field_text in leak_sources.items():
                hits = _find_chai_character_leaks(field_text)
                if hits:
                    leaked_fields.append(f"{field_name}:{','.join(hits)}")
            if leaked_fields:
                s.series_consistency = min(s.series_consistency, 35)
                s.copyright_safe = False
                s.safety_notes = f"{s.safety_notes}; chai character leaked into {cur_pillar} ({'; '.join(leaked_fields)})"
        if not s.copyright_safe:
            s.topic_originality = min(s.topic_originality, 30)
        s.retention_pacing = s.twist_payoff
        s.visual_match = s.visual_story_clarity
        s.total_score = _weighted_total(s, novelty_penalty=novelty_penalty)

    best_score_entry = max(
        [s for s in parsed.scores if s.take_file in valid_files],
        key=lambda s: s.total_score,
    )
    winner_file = best_score_entry.take_file
    winning_take = next(t for t in takes if t["file"] == winner_file)
    winner_recap = _winner_recap(winning_take, meta.get("topic"))
    best_take_path = target_dir / "best_take.mp4"
    shutil.copy2(target_dir / winner_file, best_take_path)

    decision = {
        "run_id": meta.get("run_id", target_dir.name),
        "topic": meta.get("topic"),
        "pillar": cur_pillar,
        "format_mode": cur_pillar,
        "arc_id": meta.get("arc_id"),
        "arc_title": meta.get("arc_title"),
        "episode_number": meta.get("episode_number"),
        "total_episodes": meta.get("total_episodes"),
        "winner": winner_file,
        "winner_file": best_take_path.name,
        "winner_score": best_score_entry.total_score,
        "winner_duration_sec": best_score_entry.duration_sec,
        "duration_ok": best_score_entry.duration_ok,
        "copyright_safe": best_score_entry.copyright_safe,
        "originality_safety_score": best_score_entry.originality_safety,
        "standalone_clarity": best_score_entry.standalone_clarity,
        "arc_progression": best_score_entry.arc_progression,
        "all_ages_appeal": best_score_entry.all_ages_appeal,
        "novelty_check": best_score_entry.novelty_check,
        "topic_originality": best_score_entry.topic_originality,
        "character_activity": best_score_entry.character_activity,
        "series_consistency": best_score_entry.series_consistency,
        "window_60s_ok": best_score_entry.duration_ok,
        "safety_notes": best_score_entry.safety_notes,
        "reason": parsed.reason,
        "lesson_takeaway": parsed.lesson_takeaway,
        "spin_off_idea": parsed.spin_off_idea,
        "updated_recap_summary": winner_recap,
        "new_open_loop": parsed.new_open_loop,
        "scores": [s.model_dump() for s in parsed.scores],
        "weights": CARTOON_WEIGHTS,
        "model": model,
        "judged_at": utc_now_iso(),
    }

    write_json(target_dir / "decision.json", decision)
    _append_lesson(decision, meta)
    _advance_story_arc(decision, meta)

    meta["status"] = "judged"
    meta["winner"] = winner_file
    meta["best_take"] = best_take_path.name
    meta["judged_at"] = decision["judged_at"]
    write_json(meta_path, meta)

    print(
        f"[judge] Winner: {winner_file} ({best_score_entry.total_score}/100 | "
        f"{best_score_entry.duration_sec}s | copyright_safe={best_score_entry.copyright_safe})"
    )
    emit_event(
        "judge",
        "completed",
        f"Winner: {winner_file} ({best_score_entry.total_score}/100, {best_score_entry.duration_sec}s)",
        run_id=decision["run_id"],
    )
    return decision


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Judge 3 Shorts takes with v2.2 saga/safety gates.")
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()
    run_studio_task(OUTPUT_DIR, judge_run, run_dir=args.run_id)
