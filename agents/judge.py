"""Judge Agent: evaluates 3 2D animated story Shorts takes and promotes the winner to best_take.mp4."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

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


class TakeScore(BaseModel):
    take_file: str
    hook: int = Field(ge=0, le=100)
    twist_payoff: int = Field(ge=0, le=100)
    visual_story_clarity: int = Field(ge=0, le=100)
    caption_readability: int = Field(ge=0, le=100)
    originality_safety: int = Field(ge=0, le=100)
    # Backward-compatible mirrors so existing dashboard/ keeps working identically.
    retention_pacing: int = Field(default=0, ge=0, le=100)
    visual_match: int = Field(default=0, ge=0, le=100)
    total_score: float = Field(ge=0, le=100)
    critique: str


class JudgeDecision(BaseModel):
    winner: str
    reason: str
    scores: list[TakeScore]


def _weighted_total(score: TakeScore) -> float:
    return round(
        score.hook * CARTOON_WEIGHTS["hook"]
        + score.twist_payoff * CARTOON_WEIGHTS["twist_payoff"]
        + score.visual_story_clarity * CARTOON_WEIGHTS["visual_story_clarity"]
        + score.caption_readability * CARTOON_WEIGHTS["caption_readability"]
        + score.originality_safety * CARTOON_WEIGHTS["originality_safety"],
        2,
    )


def judge_run(run_dir: Path | str | None = None) -> dict[str, Any]:
    """Evaluate take_1.mp4, take_2.mp4, take_3.mp4 and copy the winner to best_take.mp4."""
    if run_dir is None:
        resolved = get_latest_run_dir()
        if not resolved:
            raise FileNotFoundError(f"No run directories found in {OUTPUT_DIR}. Run creator first.")
        target_dir = resolved
    else:
        p = Path(run_dir)
        target_dir = p if p.is_absolute() or p.exists() else (OUTPUT_DIR / run_dir)

    if not target_dir.exists():
        raise FileNotFoundError(f"Run directory not found: {target_dir}")

    meta_path = target_dir / "run_meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Missing run_meta.json in {target_dir}. Run creator first.")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    takes = meta.get("takes", [])
    if not takes:
        raise RuntimeError(f"No takes listed in {meta_path}.")

    verified_takes: list[dict[str, Any]] = []
    for take in takes:
        take_file = target_dir / take["file"]
        if not take_file.exists() or take_file.stat().st_size == 0:
            raise FileNotFoundError(f"Expected take video is missing or empty: {take_file}")
        actual_duration = probe_media_duration(take_file) or take.get("duration_sec", 0.0)
        words_per_sec = round(take.get("word_count", 0) / max(1.0, actual_duration), 2)
        verified_takes.append(
            {
                "file": take["file"],
                "style": take.get("style"),
                "title": take.get("title"),
                "hook": take.get("hook"),
                "narration": take.get("narration"),
                "twist_payoff": take.get("twist_payoff"),
                "scene_count": take.get("scene_count", len(take.get("scenes", []))),
                "scenes": [
                    {
                        "scene_number": s.get("scene_number"),
                        "character_name": s.get("character_name"),
                        "expression": s.get("expression"),
                        "camera_motion": s.get("camera_motion"),
                        "is_punchline": s.get("is_punchline", False),
                    }
                    for s in take.get("scenes", [])
                ],
                "duration_sec": round(actual_duration, 2),
                "words_per_sec": words_per_sec,
                "caption_cues": take.get("caption_cues"),
                "media_source": take.get("media_source"),
                "file_size_mb": round(take_file.stat().st_size / (1024 * 1024), 2),
            }
        )

    model = get_gemini_model()

    prompt = f"""You are a ruthless YouTube Shorts Executive Producer judging 3 2D animated cartoon story takes for channel "{meta.get('channel_name')}" ({meta.get('channel_handle')}).
Topic: {meta.get('topic')}
Angle: {meta.get('angle')}

Evaluate each take from 0 to 100 using these cartoon-story criteria:
1. `hook`: Stopping power in the first 2 seconds (weight 30%).
2. `twist_payoff`: Strength, surprise, and satisfaction of the ending twist/punchline (weight 25%).
3. `visual_story_clarity`: How clearly the 3-4 scene beats, character expressions, and camera motions tell the story visually (weight 15%).
4. `caption_readability`: Clean Hinglish/English chunk density and mobile readability (weight 15%).
5. `originality_safety`: Original characters/comedy, copyright-safe, family-friendly & monetization-safe (weight 15%).

Takes to evaluate:
{json.dumps(verified_takes, indent=2)}

Return ONLY valid JSON matching this schema:
{{
  "winner": "take_1.mp4",
  "reason": "2-3 concise sentences explaining why this cartoon story take wins over the others.",
  "scores": [
    {{
      "take_file": "take_1.mp4",
      "hook": 90,
      "twist_payoff": 88,
      "visual_story_clarity": 85,
      "caption_readability": 92,
      "originality_safety": 95,
      "total_score": 89.65,
      "critique": "One crisp sentence critique."
    }}
  ]
}}"""

    print(f"[judge] Evaluating {len(verified_takes)} cartoon takes in {target_dir.name} with {model}...")
    emit_event("judge", "started", f"Scoring {len(verified_takes)} takes with {model}", run_id=target_dir.name)
    raw_text = gemini_generate_content(prompt, model=model)

    try:
        parsed = JudgeDecision.model_validate(json.loads(strip_json_fences(raw_text)))
    except Exception as exc:
        raise RuntimeError(f"Failed to parse judge decision JSON: {exc}\nRaw output:\n{raw_text[:800]}") from exc

    valid_files = {t["file"] for t in verified_takes}
    for s in parsed.scores:
        # Mirror new cartoon criteria into legacy keys so dashboard/ keeps working identically.
        s.retention_pacing = s.twist_payoff
        s.visual_match = s.visual_story_clarity
        s.total_score = _weighted_total(s)

    best_score_entry = max(
        [s for s in parsed.scores if s.take_file in valid_files],
        key=lambda s: s.total_score,
    )
    winner_file = best_score_entry.take_file
    winner_path = target_dir / winner_file
    best_take_path = target_dir / "best_take.mp4"
    shutil.copy2(winner_path, best_take_path)

    decision = {
        "run_id": meta.get("run_id", target_dir.name),
        "topic": meta.get("topic"),
        "winner": winner_file,
        "winner_file": best_take_path.name,
        "winner_score": best_score_entry.total_score,
        "reason": parsed.reason,
        "scores": [s.model_dump() for s in parsed.scores],
        "weights": CARTOON_WEIGHTS,
        "model": model,
        "judged_at": utc_now_iso(),
    }

    (target_dir / "decision.json").write_text(json.dumps(decision, indent=2), encoding="utf-8")

    meta["status"] = "judged"
    meta["winner"] = winner_file
    meta["best_take"] = best_take_path.name
    meta["judged_at"] = decision["judged_at"]
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"[judge] Winner: {winner_file} ({best_score_entry.total_score}/100) -> copied to {best_take_path.name}")
    emit_event(
        "judge",
        "completed",
        f"Winner: {winner_file} ({best_score_entry.total_score}/100)",
        run_id=decision["run_id"],
        meta={"winner": winner_file, "winner_score": best_score_entry.total_score},
    )
    return decision


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Judge 3 cartoon Shorts takes and copy winner to best_take.mp4.")
    parser.add_argument("--run-id", type=str, default=None, help="Run ID or path under output/.")
    args = parser.parse_args()
    judge_run(run_dir=args.run_id)
