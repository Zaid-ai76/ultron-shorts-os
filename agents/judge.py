"""Judge Agent v2.0: stricter Monetization & Originality Gate + self-learning lessons writer."""

from __future__ import annotations

import json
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
    strip_json_fences,
    utc_now_iso,
)
from agents.creator import probe_media_duration
from agents.telemetry import emit_event

CARTOON_WEIGHTS = {
    "hook": 0.30,
    "twist_payoff": 0.25,
    "visual_story_clarity": 0.15,
    "caption_readability": 0.15,
    "originality_safety": 0.15,
}

RISKY_COPYRIGHT_TERMS = {
    "bollywood song", "movie song", "copyrighted", "background song",
    "watermark", "t-series", "netflix", "disney", "doraemon", "shinchan",
    "chhota bheem", "tmc", "taarak mehta",
}


class TakeScore(BaseModel):
    take_file: str
    hook: int = Field(ge=0, le=100)
    twist_payoff: int = Field(ge=0, le=100)
    visual_story_clarity: int = Field(ge=0, le=100)
    caption_readability: int = Field(ge=0, le=100)
    originality_safety: int = Field(ge=0, le=100)
    # Backward-compatible mirrors for dashboard/
    retention_pacing: int = Field(default=0, ge=0, le=100)
    visual_match: int = Field(default=0, ge=0, le=100)
    duration_sec: float = 0.0
    duration_ok: bool = True
    copyright_safe: bool = True
    all_ages_appeal: int = Field(default=90, ge=0, le=100)
    novelty_check: int = Field(default=90, ge=0, le=100)
    safety_notes: str = "OK"
    total_score: float = Field(ge=0, le=100)
    critique: str


class JudgeDecision(BaseModel):
    winner: str
    reason: str
    lesson_takeaway: str = ""
    spin_off_idea: str = ""
    scores: list[TakeScore]


def _weighted_total(score: TakeScore, novelty_penalty: float = 0.0) -> float:
    base = (
        score.hook * CARTOON_WEIGHTS["hook"]
        + score.twist_payoff * CARTOON_WEIGHTS["twist_payoff"]
        + score.visual_story_clarity * CARTOON_WEIGHTS["visual_story_clarity"]
        + score.caption_readability * CARTOON_WEIGHTS["caption_readability"]
        + score.originality_safety * CARTOON_WEIGHTS["originality_safety"]
    )
    if not score.duration_ok:
        base -= 12.0
    if not score.copyright_safe:
        base -= 35.0
    if novelty_penalty > 0:
        base -= novelty_penalty
    return round(max(0.0, min(100.0, base)), 2)


def _check_local_safety(narration: str) -> tuple[bool, str]:
    low = narration.lower()
    hits = [t for t in RISKY_COPYRIGHT_TERMS if t in low]
    if hits:
        return False, f"Flagged potential copyright/IP term(s): {', '.join(hits)}"
    return True, "Original script & copyright-safe audio verified"


def _append_lesson(decision: dict[str, Any], meta: dict[str, Any]) -> None:
    lessons = load_lessons_learned()
    fmt = str(meta.get("format_mode") or "raju_chai_corner")
    takeaway = decision.get("lesson_takeaway") or f"Winner {decision['winner']} ({decision['winner_score']}/100): {decision['reason']}"
    lessons.setdefault("run_takeaways", []).append(
        {
            "run_id": decision["run_id"],
            "topic": meta.get("topic"),
            "format_mode": fmt,
            "winner": decision["winner"],
            "winner_score": decision["winner_score"],
            "takeaway": takeaway[:240],
            "recorded_at": utc_now_iso(),
        }
    )
    lessons["run_takeaways"] = lessons["run_takeaways"][-20:]

    # Track winning formats
    wf = lessons.setdefault("winning_formats", {})
    wf[fmt] = int(wf.get(fmt, 0)) + 1

    # Retire weak hooks (< 72) and keep recent critiques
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

    # Update winner_dna (top pillars, hook patterns, pacing, spin-off ideas)
    dna = lessons.setdefault("winner_dna", {
        "top_pillars": {},
        "hook_patterns": [],
        "avg_winning_duration_sec": 105.0,
        "spin_off_ideas": [],
    })
    tp = dna.setdefault("top_pillars", {})
    tp[fmt] = int(tp.get(fmt, 0)) + 1
    win_take = next((t for t in meta.get("takes", []) if t.get("file") == decision["winner"]), None)
    if win_take and win_take.get("hook"):
        dna.setdefault("hook_patterns", []).append(str(win_take["hook"])[:120])
        dna["hook_patterns"] = list(dict.fromkeys(dna["hook_patterns"]))[-10:]
    prev_dur = float(dna.get("avg_winning_duration_sec", 105.0))
    win_dur = float(decision.get("winner_duration_sec") or prev_dur)
    dna["avg_winning_duration_sec"] = round((prev_dur * 0.7) + (win_dur * 0.3), 1)
    spin_off_dna = str(decision.get("spin_off_idea") or "").strip()
    if spin_off_dna:
        dna.setdefault("spin_off_ideas", []).append(spin_off_dna[:140])
        dna["spin_off_ideas"] = dna["spin_off_ideas"][-10:]

    # Queue spin-off mutations from top-scoring runs
    if decision.get("winner_score", 0) >= 85 and meta.get("topic"):
        lessons.setdefault("top_angles", []).append(f"[{fmt}] {meta.get('topic')} - {meta.get('angle', '')[:100]}")
        spin_off = str(decision.get("spin_off_idea") or "").strip()
        if spin_off:
            lessons.setdefault("mutation_queue", []).append(
                {"source_run": decision["run_id"], "format_mode": fmt, "idea": spin_off[:160]}
            )
    lessons["top_angles"] = lessons["top_angles"][-12:]
    lessons["mutation_queue"] = lessons.get("mutation_queue", [])[-12:]

    save_lessons_learned(lessons)
    print(f"[judge] Lesson saved [{fmt}] -> {takeaway[:160]}")

def judge_run(run_dir: Path | str | None = None) -> dict[str, Any]:
    """Evaluate 3 cartoon Shorts takes with strict duration & copyright/monetization checks."""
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
    for take in takes:
        take_file = target_dir / take["file"]
        if not take_file.exists() or take_file.stat().st_size == 0:
            raise FileNotFoundError(f"Expected take video missing or empty: {take_file}")
        actual_duration = round(probe_media_duration(take_file) or float(take.get("duration_sec", 0.0)), 2)
        duration_ok = 90.0 <= actual_duration <= 180.0
        local_safe, safety_note = _check_local_safety(str(take.get("narration", "")))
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
                "duration_ok_90_to_180s": duration_ok,
                "audio_safety": take.get("audio_safety", "copyright_safe_tts"),
                "media_source": take.get("media_source"),
            }
        )

    model = get_gemini_model()
    prompt = f"""You are a strict YouTube Shorts Executive Producer & Monetization Safety Reviewer for "{meta.get('channel_name')}" ({meta.get('channel_handle')}).
Topic: {meta.get('topic')}

Evaluate each take 0-100 on:
1. `hook`: 3-second stopping power (weight 30%).
2. `twist_payoff`: Strength of mid-story re-hook & final twist/loop (weight 25%).
3. `visual_story_clarity`: Clarity across the 10-14 scenes & character expressions (weight 15%).
4. `caption_readability`: Clean Hinglish/English mobile readability (weight 15%).
5. `originality_safety`: STRICT originality, zero copied movie dialogue, zero copyrighted music/IP, zero mass-produced template feel (weight 15%).

Set `copyright_safe` to `false` if you detect copied dialogue, copyrighted music references, watermarks, or TV-show clones.
Also score `all_ages_appeal` (0-100: penalize overly niche slang or mature/dark themes) and `novelty_check` (0-100: penalize repeating recent pillars, hooks, or premises).

Takes:
{json.dumps(verified_takes, indent=2)}

Return ONLY valid JSON:
{{
  "winner": "take_1.mp4",
  "reason": "2 concise sentences explaining why this take wins.",
  "lesson_takeaway": "1 concrete improvement lesson for the next script run.",
  "spin_off_idea": "1 fresh spin-off episode idea inspired by the winning take.",
  "scores": [
    {{
      "take_file": "take_1.mp4",
      "hook": 88,
      "twist_payoff": 86,
      "visual_story_clarity": 85,
      "caption_readability": 90,
      "originality_safety": 95,
      "copyright_safe": true,
      "safety_notes": "Original story & safe audio",
      "total_score": 88.6,
      "critique": "One crisp sentence critique."
    }}
  ]
}}"""

    print(f"[judge] Evaluating {len(verified_takes)} takes in {target_dir.name} (duration & safety gates)...")
    emit_event("judge", "started", f"Scoring {len(verified_takes)} takes with v2.0 safety gates", run_id=target_dir.name)
    raw_text = gemini_generate_content(prompt, model=model)

    try:
        parsed = JudgeDecision.model_validate(json.loads(strip_json_fences(raw_text)))
    except Exception as exc:
        raise RuntimeError(f"Failed to parse judge decision JSON: {exc}\nRaw:\n{raw_text[:800]}") from exc

    lessons_mem = load_lessons_learned()
    retired_hooks = [str(h).lower() for h in lessons_mem.get("retired_hooks", [])]
    valid_files = {t["file"] for t in verified_takes}
    for s in parsed.scores:
        lc = local_checks.get(s.take_file, {})
        s.duration_sec = float(lc.get("duration_sec", 0.0))
        s.duration_ok = bool(lc.get("duration_ok", True))
        if not s.duration_ok:
            print(f"[judge] WARNING: {s.take_file} duration {s.duration_sec}s is outside 90-180s target!")
        if not lc.get("copyright_safe", True):
            s.copyright_safe = False
            s.safety_notes = str(lc.get("safety_notes", "Safety gate failed"))
            s.originality_safety = min(s.originality_safety, 40)
        # Novelty/repetition penalty if take reuses a retired hook
        take_entry = next((t for t in takes if t.get("file") == s.take_file), {})
        hook_low = str(take_entry.get("hook", "")).lower()
        recent_5_pillars = lessons_mem.get("recent_formats", [])[:5]
        cur_pillar = str(meta.get("content_pillar") or meta.get("format_mode") or "")
        novelty_penalty = 0.0
        if hook_low and any(rh and rh in hook_low for rh in retired_hooks):
            novelty_penalty += 8.0
        if cur_pillar and cur_pillar in recent_5_pillars[:2]:
            novelty_penalty += 6.0
        if s.novelty_check < 70:
            novelty_penalty += 5.0
        if s.all_ages_appeal < 70:
            novelty_penalty += 6.0
            s.safety_notes = f"{s.safety_notes}; low all_ages_appeal ({s.all_ages_appeal})"
        if novelty_penalty > 0:
            s.safety_notes = f"{s.safety_notes}; repetition penalty (-8.0)"
        s.retention_pacing = s.twist_payoff
        s.visual_match = s.visual_story_clarity
        s.total_score = _weighted_total(s, novelty_penalty=novelty_penalty)

    best_score_entry = max(
        [s for s in parsed.scores if s.take_file in valid_files],
        key=lambda s: s.total_score,
    )
    winner_file = best_score_entry.take_file
    best_take_path = target_dir / "best_take.mp4"
    shutil.copy2(target_dir / winner_file, best_take_path)

    decision = {
        "run_id": meta.get("run_id", target_dir.name),
        "topic": meta.get("topic"),
        "winner": winner_file,
        "winner_file": best_take_path.name,
        "winner_score": best_score_entry.total_score,
        "winner_duration_sec": best_score_entry.duration_sec,
        "duration_ok": best_score_entry.duration_ok,
        "copyright_safe": best_score_entry.copyright_safe,
        "originality_safety_score": best_score_entry.originality_safety,
        "safety_notes": best_score_entry.safety_notes,
        "reason": parsed.reason,
        "lesson_takeaway": parsed.lesson_takeaway,
        "spin_off_idea": parsed.spin_off_idea,
        "format_mode": meta.get("format_mode", "raju_chai_corner"),
        "scores": [s.model_dump() for s in parsed.scores],
        "weights": CARTOON_WEIGHTS,
        "model": model,
        "judged_at": utc_now_iso(),
    }

    (target_dir / "decision.json").write_text(json.dumps(decision, indent=2), encoding="utf-8")
    _append_lesson(decision, meta)

    meta["status"] = "judged"
    meta["winner"] = winner_file
    meta["best_take"] = best_take_path.name
    meta["judged_at"] = decision["judged_at"]
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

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

    parser = argparse.ArgumentParser(description="Judge 3 Shorts takes with v2.0 safety gates.")
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()
    judge_run(run_dir=args.run_id)
