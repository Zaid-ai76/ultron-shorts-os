"""Creator Agent v5.0: Procedural Animated Movie Engine + Dynamic Cast + Fast Parallel edge-tts.

Features:
- Uses dynamic cast from `output/story_arcs.json` / `brief['cast_characters']` (Raju/Vikram/Seth
  are strictly reserved for `raju_chai_corner`).
- Generates all scene voiceovers concurrently via `asyncio.gather` using `edge-tts` neural voices
  with per-character `rate` and `pitch` presets (3 retries w/ backoff before `pyttsx3` fallback).
- Pipes raw RGB24 frames directly into FFmpeg `stdin` at 12 unique animation fps (encoded to
  24 fps H.264 `yuv420p` `-preset veryfast -crf 23 -movflags +faststart`) in parallel via
  `ThreadPoolExecutor`.
- Audio-synced 3-state lip-sync (`closed` / `half_open` / `wide_open`) via FFmpeg PCM + `numpy`,
  natural blinking (2.5-4.0s), breathing bob, talking bounce/tilt, gesture swing, walk-in entrance,
  cached pillar-specific backgrounds with living particles/clouds/stars/steam, dynamic camera
  zoom/pan + dramatic shake, pop-in synced subtitles, and `PART X/10` series badge.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import subprocess
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

from agents.brain import assign_voice_profile, build_dynamic_cast, get_chai_pillar_cast
from agents.config import (
    OUTPUT_DIR,
    ChannelConfig,
    gemini_generate_content,
    generate_run_id,
    get_gemini_model,
    get_visual_mode,
    load_channel_config,
    load_series_bible,
    load_story_bible,
    require_ffmpeg,
    require_ffprobe,
    strip_json_fences,
    utc_now_iso,
)
from agents.telemetry import emit_event
from agents.storage import write_json
from agents.coordination import run_studio_task
from src.script.hook_linter import lint_script
from src.providers.llm_router import generate_json_text
from src.production.render_engine import get_production_profile
from src.production.visual_planner import plan_visuals
from src.quality.character_qa import check_character_consistency
from src.quality.visual_qa import check_scene_outputs
from src.production.scene_checkpoint import (
    can_reuse_scene,
    mark_scene,
    prepare_checkpoint,
    scene_entry,
    scene_fingerprint,
)

ANIM_FPS = 12
OUT_FPS = 24

TAKE_STYLES = [
    (
        "proven_format",
        "Classic 3-second curiosity hook, brisk conflict escalation, mid-story re-hook around ~45s, satisfying twist & loop ending.",
    ),
    (
        "perspective_twist",
        "Tell the SAME premise from an unexpected alternate point of view or side character's perspective for fresh surprise.",
    ),
    (
        "experimental_wildcard",
        "EXPERIMENTAL WILDCARD: Break the usual pattern! Try reverse-chronology, clue countdown, rapid Q&A twist, or interactive viewer pause.",
    ),
]


class SceneBeat(BaseModel):
    scene_number: int = Field(ge=1, le=20)
    character_id: str = "narrator"
    character_name: str = "Narrator"
    expression: str = "happy"
    voiceover: str
    visual_prompt: str = ""
    camera_motion: str = "zoom_in"
    weather: str = "day"
    ui_overlay: str = "callout"
    ui_label: str = ""
    highlight_word: str = ""
    is_punchline: bool = False
    is_guest_entrance: bool = False
    duration_seconds: float | None = None
    environment: str = ""
    emotional_tone: str = ""
    animation_style: str = ""
    sound_effects: list[str] = Field(default_factory=list)
    transition: str = "match_cut"


class TakeScript(BaseModel):
    take_number: int = Field(ge=1, le=5)
    style: str
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)
    hook: str
    narration: str
    twist_payoff: str = ""
    pacing_note: str = ""
    scenes: list[SceneBeat] = Field(default_factory=list)


class CreativePackage(BaseModel):
    topic: str
    angle: str
    takes: list[TakeScript]


# ---------------------------------------------------------------------------
# Helpers: text cleanup, color, fonts, probing
# ---------------------------------------------------------------------------

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)


def clean_tts_text(text: str) -> str:
    """Strip markdown, bracketed stage directions, emojis, and raw symbols before TTS."""
    s = re.sub(r"\[[^\]]*\]", " ", text)
    s = re.sub(r"\([^)]*\)", " ", s)
    s = _EMOJI_RE.sub(" ", s)
    s = re.sub(r"[*_`#~<>|]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (245, 158, 11)) -> tuple[int, int, int]:
    cleaned = str(hex_color).strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def _blend(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont = ImageFont.load_default()
    for path in candidates:
        if Path(path).exists():
            try:
                font = ImageFont.truetype(path, size=size)
                break
            except Exception:
                continue
    _FONT_CACHE[key] = font
    return font


def probe_media_duration(media_path: Path) -> float:
    """Return media duration in seconds using ffprobe."""
    ffprobe = require_ffprobe()
    if not ffprobe or not media_path.exists():
        return 0.0
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(media_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        return max(0.0, float(result.stdout.strip()))
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Script generation (uses dynamic cast, zero Raju/Vikram/Seth outside chai!)
# ---------------------------------------------------------------------------

def _pick_story_package(
    cfg: ChannelConfig,
    story_bible: dict[str, Any],
    topic: str | None,
    cast_characters: list[dict[str, Any]],
    brief: dict[str, Any] | None = None,
) -> CreativePackage:
    model = get_gemini_model()
    format_mode = str((brief or {}).get("content_pillar") or (brief or {}).get("format_mode") or "everyday_twist_fable").strip()
    format_info = story_bible.get("formats", {}).get(format_mode, {})
    format_label = format_info.get("label", format_mode)
    format_desc = format_info.get("description", "Engaging original 2D animated Hindi/Hinglish Short.")

    chars_summary = "\n".join(
        f"- id=`{c['id']}` | {c['name']} ({c['age_group']} {c['gender']}, {c['role']}, personality: {c.get('personality', 'friendly')})"
        for c in cast_characters
    )
    guest = (brief or {}).get("new_guest_character")
    guest_note = (
        f"\nNEW GUEST ENTRANCE THIS EPISODE: Give `{guest['id']}` ({guest['name']}, {guest['role']}) a dramatic entrance scene with `\"is_guest_entrance\": true`!"
        if guest and isinstance(guest, dict)
        else ""
    )

    directives = (brief or {}).get("take_directives") or {}
    lessons_applied = (brief or {}).get("lessons_applied") or []
    target_seconds = min(cfg.max_duration_sec, cfg.min_duration_sec + 2)
    target_scenes = max(4, min(20, round(target_seconds / 8)))
    target_words = round(target_seconds * 2.7)
    style_lines = "\n".join(
        f"- Take {idx + 1} (`{sid}`): {desc}"
        + (f" Brain direction: {directives[sid]}" if sid in directives else "")
        for idx, (sid, desc) in enumerate(TAKE_STYLES[: cfg.takes_per_short])
    )
    resolved_topic = (topic or "").strip() or str((brief or {}).get("topic", "")).strip()
    arc_title = str((brief or {}).get("arc_title") or "").strip()
    ep_num = int((brief or {}).get("episode_number") or 0)
    total_eps = int((brief or {}).get("total_episodes") or 10)
    recap = str((brief or {}).get("recap_summary") or "").strip()
    loop_to_resolve = str((brief or {}).get("loop_to_resolve") or "").strip()
    recap_hook = str((brief or {}).get("standalone_recap_hook") or "").strip()

    saga_block = ""
    if arc_title and ep_num > 0:
        saga_block = (
            f"\n10-PART SAGA CONTEXT:\n"
            f"- Series: '{arc_title}' (Part {ep_num}/{total_eps})\n"
            f"- Recap: {recap}\n"
            + (f"- Open loop to resolve: {loop_to_resolve}\n" if loop_to_resolve else "")
            + (
            f"- STANDALONE COLD-OPEN RULE (Ep 2..10): Start Scene 1 with a 3-second recap hook (hint: '{recap_hook}').\n"
                if 1 < ep_num < total_eps
                else ""
            )
        )

    lessons_block = (
        "\nSELF-IMPROVEMENT LESSONS:\n" + "\n".join(f"- {l}" for l in lessons_applied)
        if lessons_applied
        else ""
    )

    non_chai_warning = (
        ""
        if format_mode == "raju_chai_corner"
        else "\nIMPORTANT: Do NOT mention Raju, Vikram, Seth, or any tea stall! Use ONLY the cast listed above."
    )

    prompt = f"""You are the head cartoon writer for YouTube Shorts channel "{cfg.channel_name}" ({cfg.channel_handle}).
AUDIENCE: {cfg.audience_profile} (clear simple Hindi/Hinglish/English, ALL AGES, zero profanity/dark themes).
CONTENT PILLAR: `{format_mode}` ({format_label}) - {format_desc}
Topic: "{resolved_topic}"
{saga_block}
CAST CHARACTERS (use ONLY these `character_id` values):
{chars_summary}
{guest_note}
{non_chai_warning}
{lessons_block}

STRICT LENGTH & STRUCTURE:
- Target duration: approximately {target_seconds} seconds (strictly >= {cfg.min_duration_sec}s, <= {cfg.max_duration_sec}s).
    - Aim for {target_scenes} scenes and approximately {target_words} spoken words per take.
    - HARD WORD COUNT: keep the complete spoken narration between 140 and 150 words (never over 150).
    - Include a clear turn/payoff using one of these exact words: "but", "until", "then", or "finally".
- Keep `voiceover` strictly in clean Latin-script Hinglish/English (no Devanagari, no emojis, no markdown, no stage directions).
- Allowed expressions: `happy`, `surprised`, `angry`, `thinking`, `smug`, `sad`.
- Allowed `camera_motion`: `zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `punch_zoom`.

Generate {cfg.takes_per_short} DISTINCT takes:
{style_lines}

Return ONLY valid JSON:
{{
  "topic": "{resolved_topic}",
  "angle": "1 sentence on why viewers watch the full 60-second Short",
  "takes": [
    {{
      "take_number": 1,
      "style": "proven_format",
      "title": "Curiosity hook title under 65 chars #Shorts",
      "description": "2-line hook description with hashtags",
      "tags": ["shorts", "hindistories", "storytime", "clipsofstory"],
      "hook": "Opening 3-second spoken line",
      "narration": "Full spoken Hinglish narration across all scenes",
      "twist_payoff": "1-sentence twist summary",
      "pacing_note": "Brief pacing note",
      "scenes": [
        {{
          "scene_number": 1,
          "character_id": "{cast_characters[0]['id']}",
          "character_name": "{cast_characters[0]['name']}",
          "expression": "surprised",
          "voiceover": "Hinglish spoken line for this scene (16-21 words)",
          "visual_prompt": "Brief visual action description",
          "camera_motion": "zoom_in",
          "duration_seconds": 8,
          "environment": "Specific place and atmosphere",
          "emotional_tone": "curious",
          "animation_style": "2d",
          "sound_effects": ["soft_whoosh"],
          "transition": "match_cut",
          "is_punchline": false,
          "is_guest_entrance": false
        }}
      ]
    }}
  ]
}}"""

    raw_text = generate_json_text(prompt, gemini_call=gemini_generate_content)
    try:
        pkg = CreativePackage.model_validate(json.loads(strip_json_fences(raw_text)))
    except Exception as exc:
        raise RuntimeError(f"Failed to parse Gemini story JSON: {exc}\nRaw:\n{raw_text[:800]}") from exc

    pkg.takes = pkg.takes[: cfg.takes_per_short]
    if len(pkg.takes) != cfg.takes_per_short:
        raise ValueError(f"Expected {cfg.takes_per_short} takes, received {len(pkg.takes)}.")
    char_map = {c["id"]: c for c in cast_characters}
    char_ids = list(char_map.keys())
    motions = ["zoom_in", "pan_right", "zoom_out", "pan_left"]
    for take_index, take in enumerate(pkg.takes, start=1):
        take.take_number = take_index
        if len(take.scenes) < 4:
            spoken = " ".join(s.voiceover.strip() for s in take.scenes if s.voiceover.strip())
            words = (spoken or take.narration).split()
            parts = min(12, max(10, len(words) // 22))
            chunk_len = max(1, math.ceil(len(words) / parts))
            rebuilt: list[SceneBeat] = []
            for p_idx in range(parts):
                cid = char_ids[p_idx % len(char_ids)]
                seg = " ".join(words[p_idx * chunk_len : (p_idx + 1) * chunk_len]).strip()
                if not seg:
                    continue
                is_last = p_idx == parts - 1
                rebuilt.append(
                    SceneBeat(
                        scene_number=p_idx + 1,
                        character_id=cid,
                        character_name=char_map[cid]["name"],
                        expression="surprised" if is_last else "happy",
                        voiceover=seg,
                        camera_motion="punch_zoom" if is_last else motions[p_idx % len(motions)],
                        is_punchline=is_last,
                    )
                )
            take.scenes = rebuilt
        else:
            for s_idx, s in enumerate(take.scenes):
                s.scene_number = s_idx + 1
                if s.character_id not in char_map:
                    s.character_id = char_ids[s_idx % len(char_ids)]
                s.character_name = char_map[s.character_id]["name"]
                if guest and s.character_id == guest.get("id"):
                    s.is_guest_entrance = True
            take.scenes[-1].is_punchline = True
            take.scenes[-1].camera_motion = "punch_zoom"
        if not take.scenes or not any(s.voiceover.strip() for s in take.scenes):
            raise ValueError(f"Take {take_index} has no spoken scenes.")
        take.narration = " ".join(s.voiceover.strip() for s in take.scenes if s.voiceover.strip())
    return pkg


# ---------------------------------------------------------------------------
# Parallel Neural TTS (`edge-tts` with rate/pitch + 3 retries -> `pyttsx3`)
# ---------------------------------------------------------------------------

def _resolve_character_voice(char: dict[str, Any], locked_narrator: dict[str, str] | None = None) -> dict[str, str]:
    role_low = f"{char.get('role', '')} {char.get('name', '')}".lower()
    if locked_narrator and ("narrator" in role_low or "host" in role_low):
        return {
            "voice": str(locked_narrator.get("voice") or "hi-IN-MadhurNeural"),
            "rate": str(locked_narrator.get("rate") or "+2%"),
            "pitch": str(locked_narrator.get("pitch") or "+0Hz"),
        }
    vp = char.get("voice_profile")
    if isinstance(vp, dict) and vp.get("voice"):
        return {
            "voice": str(vp["voice"]),
            "rate": str(vp.get("rate") or "+2%"),
            "pitch": str(vp.get("pitch") or "+0Hz"),
        }
    auto = assign_voice_profile(
        gender=str(char.get("gender") or "male"),
        age_group=str(char.get("age_group") or "adult"),
        role=str(char.get("role") or ""),
        personality=str(char.get("personality") or ""),
    )
    return auto.model_dump()


async def _edge_tts_one(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    out_mp3: Path,
    max_attempts: int = 3,
) -> str:
    from src.providers.tts_router import edge_tts_once

    return await edge_tts_once(text, voice, rate, pitch, out_mp3, max_attempts=max_attempts)


def _pyttsx3_fallback(text: str, out_mp3: Path, ffmpeg_path: str) -> str:
    import pyttsx3

    wav_path = out_mp3.with_suffix(".wav")
    engine = pyttsx3.init()
    engine.save_to_file(clean_tts_text(text) or "Kahani.", str(wav_path))
    engine.runAndWait()
    if not wav_path.exists() or wav_path.stat().st_size < 500:
        raise RuntimeError("pyttsx3 fallback produced empty audio")
    subprocess.run(
        [ffmpeg_path, "-y", "-i", str(wav_path), "-codec:a", "libmp3lame", "-qscale:a", "3", str(out_mp3)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    wav_path.unlink(missing_ok=True)
    return "pyttsx3:system"


async def _synthesize_scenes_parallel_async(
    tasks_spec: list[tuple[SceneBeat, dict[str, Any], Path]],
    ffmpeg_path: str,
    locked_narrator: dict[str, str] | None = None,
    concurrency: int = 4,
) -> list[dict[str, Any]]:
    sem = asyncio.Semaphore(concurrency)

    async def _worker(beat: SceneBeat, char: dict[str, Any], out_mp3: Path) -> dict[str, Any]:
        vp = _resolve_character_voice(char, locked_narrator=locked_narrator)
        async with sem:
            try:
                engine_info = await _edge_tts_one(
                    beat.voiceover, vp["voice"], vp["rate"], vp["pitch"], out_mp3, max_attempts=3
                )
            except Exception as err:
                print(f"[tts] Scene {beat.scene_number} ({char['name']}) edge-tts failed ({err}); falling back to pyttsx3.")
                engine_info = _pyttsx3_fallback(beat.voiceover, out_mp3, ffmpeg_path)

        dur = probe_media_duration(out_mp3)
        if dur <= 0.4:
            dur = max(2.2, len(clean_tts_text(beat.voiceover).split()) / 2.5)
        return {
            "scene_number": beat.scene_number,
            "character_id": char["id"],
            "character_name": char["name"],
            "engine": engine_info,
            "voice": vp["voice"],
            "rate": vp["rate"],
            "pitch": vp["pitch"],
            "duration_sec": round(dur, 3),
            "mp3_path": out_mp3,
        }

    return await asyncio.gather(*[_worker(b, c, p) for b, c, p in tasks_spec])


def synthesize_scenes_parallel(
    scenes: list[SceneBeat],
    cast_map: dict[str, dict[str, Any]],
    out_dir: Path,
    take_number: int,
    ffmpeg_path: str,
    locked_narrator: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Concurrently generate voiceover MP3s for all scenes using `asyncio.gather`."""
    default_char = next(iter(cast_map.values()))
    tasks_spec = [
        (beat, cast_map.get(beat.character_id, default_char), out_dir / f"_vo_{take_number}_{beat.scene_number}.mp3")
        for beat in scenes
    ]
    reusable: list[dict[str, Any]] = []
    pending: list[tuple[SceneBeat, dict[str, Any], Path]] = []
    for beat, char, path in tasks_spec:
        checkpoint_entry = scene_entry(out_dir, take_number, beat.scene_number)
        fingerprint_matches = checkpoint_entry.get("fingerprint") == scene_fingerprint(beat.model_dump(), char)
        if path.exists() and path.stat().st_size > 0 and fingerprint_matches and checkpoint_entry.get("status") in {"voice_approved", "approved"}:
            reusable.append({
                "scene_number": beat.scene_number,
                "character_id": char["id"],
                "character_name": char["name"],
                "engine": "checkpoint:existing",
                "voice": _resolve_character_voice(char, locked_narrator=locked_narrator)["voice"],
                "rate": _resolve_character_voice(char, locked_narrator=locked_narrator)["rate"],
                "pitch": _resolve_character_voice(char, locked_narrator=locked_narrator)["pitch"],
                "duration_sec": round(max(0.4, probe_media_duration(path)), 3),
                "mp3_path": path,
            })
        else:
            pending.append((beat, char, path))
    generated = asyncio.run(_synthesize_scenes_parallel_async(pending, ffmpeg_path, locked_narrator=locked_narrator)) if pending else []
    results = reusable + generated
    results.sort(key=lambda item: item["scene_number"])
    for r in results:
        print(f"[tts] Scene {r['scene_number']:>2} | {r['character_name']:<16} -> {r['engine']} ({r['duration_sec']:.2f}s)")
    return results


# ---------------------------------------------------------------------------
# Audio-synced RMS amplitude envelope for 3-state lip-sync
# ---------------------------------------------------------------------------

def compute_lip_sync_states(
    ffmpeg_path: str,
    mp3_path: Path,
    num_frames: int,
    anim_fps: int = ANIM_FPS,
    sample_rate: int = 8000,
) -> list[str]:
    """Decode scene MP3 to s16le PCM and return per-frame mouth state: closed|half_open|wide_open."""
    if num_frames <= 0:
        return []
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-v", "error", "-i", str(mp3_path), "-f", "s16le", "-ac", "1", "-ar", str(sample_rate), "-"],
            capture_output=True,
            check=True,
        )
        pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32)
        if pcm.size == 0:
            return ["closed"] * num_frames
    except Exception:
        return ["half_open" if i % 3 == 0 else "closed" for i in range(num_frames)]

    samples_per_frame = max(1, sample_rate // anim_fps)
    rms = np.zeros(num_frames, dtype=np.float32)
    for i in range(num_frames):
        start = i * samples_per_frame
        end = start + samples_per_frame
        chunk = pcm[start:end]
        if chunk.size > 0:
            rms[i] = float(np.sqrt(np.mean(chunk * chunk)))

    ref = float(np.percentile(rms[rms > 1.0], 90)) if np.any(rms > 1.0) else 1.0
    ref = max(ref, 1.0)
    states: list[str] = []
    for val in rms:
        norm = val / ref
        if norm < 0.18:
            states.append("closed")
        elif norm < 0.52:
            states.append("half_open")
        else:
            states.append("wide_open")
    return states


# ---------------------------------------------------------------------------
# Procedural Layered Background Cache + Living Per-Frame Motion
# ---------------------------------------------------------------------------

def _build_static_background(
    width: int,
    height: int,
    format_mode: str,
    scene_num: int,
    is_punchline: bool,
    story_bible: dict[str, Any],
) -> Image.Image:
    palette = story_bible.get("visual_style", {}).get("palette", {})
    ink = _hex_to_rgb(palette.get("espresso_ink", "#291811"))
    cream = _hex_to_rgb(palette.get("warm_cream", "#FFF7ED"))
    saffron = _hex_to_rgb(palette.get("saffron_gold", "#F59E0B"))
    amber = _hex_to_rgb(palette.get("chai_amber", "#D97706"))
    terracotta = _hex_to_rgb(palette.get("terracotta", "#EA580C"))
    night = _hex_to_rgb(palette.get("night_twist_indigo", "#312E81"))
    sky_teal = _hex_to_rgb(palette.get("sky_teal", "#0EA5E9"))

    img = Image.new("RGB", (width, height), cream)
    draw = ImageDraw.Draw(img)

    if format_mode == "raju_chai_corner":
        top_c, bot_c = (night, terracotta) if is_punchline else (cream, _blend(saffron, cream, 0.25))
        for y in range(0, height, 4):
            draw.rectangle([0, y, width, y + 4], fill=_blend(top_c, bot_c, y / height))
        bldg_cols = [_blend(amber, cream, 0.42), _blend(terracotta, cream, 0.48), _blend(sky_teal, cream, 0.52)]
        for i, (bx, by, bw) in enumerate([(0, 810, 210), (195, 760, 240), (420, 840, 210), (615, 745, 250), (850, 795, 230)]):
            draw.rectangle([bx, by, bx + bw, 1260], fill=bldg_cols[i % 3], outline=ink, width=4)
        # Striped scalloped awning
        for idx, x in enumerate(range(0, width + 120, 120)):
            col = (terracotta if is_punchline else saffron) if idx % 2 == 0 else cream
            draw.rectangle([x, 0, x + 120, 180], fill=col, outline=ink, width=4)
            draw.pieslice([x, 130, x + 120, 230], 0, 180, fill=col, outline=ink, width=4)
        # Wooden counter + kettle + tumbler
        draw.rectangle([0, 1260, width, height], fill=(146, 64, 14), outline=ink, width=8)
        draw.rectangle([0, 1260, width, 1305], fill=(180, 83, 9), outline=ink, width=6)
        draw.ellipse([95, 1148, 225, 1260], fill=(217, 119, 6), outline=ink, width=6)
        draw.polygon([(215, 1190), (275, 1154), (268, 1185), (220, 1222)], fill=(217, 119, 6), outline=ink)
        draw.polygon([(875, 1160), (955, 1160), (945, 1260), (885, 1260)], fill=(254, 243, 199), outline=ink)
    elif format_mode == "what_if_scenario":
        for y in range(0, height, 4):
            draw.rectangle([0, y, width, y + 4], fill=_blend((15, 23, 42), (14, 116, 144), y / height))
        for gx in range(0, width, 108):
            draw.line([(gx, 0), (gx, height)], fill=(30, 64, 100), width=2)
        for gy in range(0, height, 108):
            draw.line([(0, gy), (width, gy)], fill=(30, 64, 100), width=2)
        for r in (480, 360, 240):
            draw.ellipse([width // 2 - r, 740 - r, width // 2 + r, 740 + r], outline=(56, 189, 248), width=4)
        draw.rectangle([0, 0, width, 138], fill=(9, 14, 28))
        draw.text((width // 2, 69), "WHAT IF...?", font=_load_font(46, bold=True), fill=(56, 189, 248), anchor="mm")
        draw.rectangle([0, 1260, width, height], fill=(15, 23, 42), outline=(30, 64, 100), width=4)
    elif format_mode == "micro_documentary":
        parch_top, parch_bot = (245, 232, 199), (217, 191, 142)
        sepia = (92, 61, 30)
        for y in range(0, height, 4):
            draw.rectangle([0, y, width, y + 4], fill=_blend(parch_top, parch_bot, y / height))
        for gx in range(90, width, 150):
            draw.line([(gx, 140), (gx, 1260)], fill=(180, 150, 105), width=2)
        for gy in range(220, 1260, 150):
            draw.line([(0, gy), (width, gy)], fill=(180, 150, 105), width=2)
        rx, ry = width - 140, 380
        draw.ellipse([rx - 70, ry - 70, rx + 70, ry + 70], outline=sepia, width=5)
        draw.polygon([(rx, ry - 62), (rx + 15, ry), (rx, ry + 62), (rx - 15, ry)], fill=sepia)
        draw.polygon([(rx - 62, ry), (rx, ry - 15), (rx + 62, ry), (rx, ry + 15)], fill=(180, 83, 9))
        draw.rectangle([0, 0, width, 138], fill=sepia)
        draw.text((width // 2, 69), "MICRO DOCUMENTARY", font=_load_font(40, bold=True), fill=parch_top, anchor="mm")
        draw.rectangle([0, 1260, width, height], fill=(70, 46, 22))
    elif format_mode == "clue_mystery_riddle":
        for y in range(0, height, 4):
            draw.rectangle([0, y, width, y + 4], fill=_blend((15, 23, 42), (30, 41, 59), y / height))
        draw.polygon([(width // 2 - 120, 0), (width // 2 + 120, 0), (width - 70, 1260), (70, 1260)], fill=(45, 58, 86))
        mx, my = width - 155, 360
        draw.ellipse([mx - 50, my - 50, mx + 50, my + 50], outline=(250, 204, 21), width=9)
        draw.line([(mx + 35, my + 35), (mx + 86, my + 86)], fill=(250, 204, 21), width=11)
        draw.rectangle([0, 0, width, 138], fill=(9, 13, 24))
        draw.text((width // 2, 69), "CLUE  •  MYSTERY  •  RIDDLE", font=_load_font(36, bold=True), fill=(250, 204, 21), anchor="mm")
        draw.rectangle([0, 1260, width, height], fill=(9, 13, 24))
    elif format_mode == "heartwarming_moment":
        for y in range(0, height, 4):
            t = y / height
            col = _blend((254, 215, 170), (249, 115, 22), t) if t < 0.55 else _blend((249, 115, 22), (194, 65, 12), (t - 0.55) / 0.45)
            draw.rectangle([0, y, width, y + 4], fill=col)
        for r in (400, 300, 200):
            draw.ellipse([width // 2 - r, 860 - r, width // 2 + r, 860 + r], fill=_blend((254, 243, 199), (251, 146, 60), r / 520))
        draw.rectangle([0, 0, width, 138], fill=(154, 52, 18))
        draw.text((width // 2, 69), "HEARTWARMING STORY", font=_load_font(38, bold=True), fill=cream, anchor="mm")
        draw.rectangle([0, 1260, width, height], fill=(124, 45, 18))
    else:  # everyday_twist_fable
        for y in range(0, height, 4):
            draw.rectangle([0, y, width, y + 4], fill=_blend((254, 249, 195), (253, 186, 116), y / height))
        draw.ellipse([-180, 930, width // 2 + 180, 1480], fill=(134, 239, 172), outline=ink, width=4)
        draw.ellipse([width // 2 - 140, 890, width + 220, 1480], fill=(74, 222, 128), outline=ink, width=4)
        draw.rectangle([0, 0, width, 138], fill=(120, 53, 15))
        draw.text((width // 2, 69), "EVERYDAY TWIST FABLE", font=_load_font(38, bold=True), fill=(254, 243, 199), anchor="mm")
        draw.rectangle([0, 1260, width, height], fill=(69, 26, 3))

    return img


def _draw_living_atmosphere(
    draw: ImageDraw.ImageDraw,
    width: int,
    t_sec: float,
    format_mode: str,
    scene_num: int,
) -> None:
    """Add drifting clouds/stars, floating dust motes, steam wisps & flickering lights."""
    if format_mode in ("what_if_scenario", "clue_mystery_riddle"):
        for i in range(14):
            sx = (i * 197 + 41) % width
            sy = (i * 131 + 190) % 720
            pulse = 0.5 + 0.5 * math.sin(t_sec * 3.2 + i * 1.1)
            r = 2 + int(pulse * 4)
            col = (254, 240, 138) if format_mode == "clue_mystery_riddle" else (125, 211, 252)
            draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=col)
    elif format_mode == "raju_chai_corner":
        # Flickering fairy lights
        for i, bx in enumerate(range(90, width, 150)):
            by = 212 + int(50 * math.sin(math.pi * bx / width))
            glow = 0.6 + 0.4 * math.sin(t_sec * 5.0 + i * 1.7)
            r_outer = int(16 + glow * 10)
            draw.ellipse([bx - r_outer, by - r_outer, bx + r_outer, by + r_outer], fill=(254, 249, 195))
            draw.ellipse([bx - 10, by - 10, bx + 10, by + 10], fill=(250, 204, 21))
        # Rising steam wisps from kettle & tumbler
        for base_x in (260, 915):
            for k in range(3):
                phase = (t_sec * 1.4 + k * 0.35) % 1.0
                sy = int(1150 - phase * 180)
                sx = int(base_x + math.sin(t_sec * 4.0 + k * 2.0) * 14)
                r = int(8 + phase * 12)
                draw.ellipse([sx - r, sy - r, sx + r, sy + r], outline=(255, 247, 237), width=3)
    else:
        # Drifting soft clouds + floating warm dust/sparkle motes
        for ci, (base_x, cy, r) in enumerate([(180, 320, 74), (760, 390, 62)]):
            cx = int((base_x + t_sec * (24 + ci * 10)) % (width + 220)) - 110
            cloud_col = (255, 250, 240) if format_mode != "micro_documentary" else (238, 224, 192)
            draw.ellipse([cx - r, cy - r // 2, cx + r, cy + r // 2], fill=cloud_col)
            draw.ellipse([cx - r // 2, cy - int(r * 0.72), cx + r // 2, cy + r // 3], fill=cloud_col)
        for i in range(8):
            mx = int((i * 145 + scene_num * 50 + math.sin(t_sec * 1.3 + i) * 28) % width)
            my = int((1180 - ((t_sec * 38 + i * 140) % 900)))
            draw.ellipse([mx - 4, my - 4, mx + 4, my + 4], fill=(254, 243, 199))



# ---------------------------------------------------------------------------
# v6.0 Atmospheric Weather Shifts, Animated UI/Evidence Cards & Keyword Captions
# ---------------------------------------------------------------------------

def _draw_weather_and_lighting(
    draw: ImageDraw.ImageDraw,
    width: int,
    height: int,
    t_sec: float,
    weather: str,
    scene_num: int,
) -> None:
    w = (weather or "day").lower()
    if w == "rain":
        for i in range(28):
            rx = int((i * 83 + scene_num * 37 + t_sec * 160) % (width + 80)) - 40
            ry = int((i * 129 + t_sec * 780) % 1260)
            draw.line([(rx, ry), (rx - 14, ry + 42)], fill=(186, 230, 253), width=3)
    elif w == "snow":
        for i in range(22):
            sx = int((i * 97 + math.sin(t_sec * 1.5 + i) * 32) % width)
            sy = int((i * 113 + t_sec * 130) % 1240)
            r = 4 + (i % 3) * 2
            draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(241, 245, 249))
    elif w == "wind":
        for i in range(9):
            wy = 260 + i * 105
            wx = int((t_sec * (420 + i * 35) + i * 190) % (width + 320)) - 160
            draw.line([(wx, wy), (wx + 120, wy - 6)], fill=(226, 232, 240), width=4)
    elif w == "storm":
        for i in range(34):
            rx = int((i * 79 + t_sec * 240) % (width + 80)) - 40
            ry = int((i * 119 + t_sec * 940) % 1260)
            draw.line([(rx, ry), (rx - 20, ry + 52)], fill=(148, 163, 184), width=3)
        # Brief crisp lightning flash once per ~3.2s
        if (t_sec % 3.2) < 0.09:
            lx = width // 2 + 210
            draw.line([(lx, 120), (lx - 38, 340), (lx + 16, 360), (lx - 52, 610)], fill=(254, 249, 195), width=9)
    elif w == "night_lamp":
        draw.polygon([(140, 210), (310, 210), (470, 1250), (0, 1250)], fill=(254, 240, 138))
        draw.ellipse([160, 186, 290, 250], fill=(254, 249, 195), outline=(30, 41, 59), width=4)
    elif w == "spotlight":
        draw.polygon([(width // 2 - 120, 130), (width // 2 + 120, 130), (width - 110, 1250), (110, 1250)], fill=(254, 243, 199))


def _draw_evidence_ui_overlay(
    draw: ImageDraw.ImageDraw,
    width: int,
    beat: SceneBeat,
    progress: float,
    accent_rgb: tuple[int, int, int],
) -> None:
    """Animated flat-vector evidence card (timeline | meter | map | comparison_bar | callout)."""
    ui = (beat.ui_overlay or "callout").lower()
    p = min(1.0, max(0.15, progress * 1.35))
    ink = (15, 23, 42)
    panel = (17, 24, 39)
    cream = (248, 250, 252)
    lbl_font = _load_font(24, bold=True)

    # Compact upper-left evidence card (keeps character faces unobstructed!)
    x0, y0, x1, y1 = 44, 260, 444, 386
    draw.rounded_rectangle([x0, y0, x1, y1], radius=18, fill=panel, outline=accent_rgb, width=4)

    if ui == "timeline":
        draw.text((x0 + 18, y0 + 18), (beat.ui_label or "TIMELINE").upper()[:20], font=lbl_font, fill=accent_rgb)
        ly = y0 + 78
        draw.line([(x0 + 28, ly), (x1 - 28, ly)], fill=(71, 85, 105), width=6)
        fill_x = int((x0 + 28) + ((x1 - 28) - (x0 + 28)) * p)
        draw.line([(x0 + 28, ly), (fill_x, ly)], fill=accent_rgb, width=6)
        for mx in range(x0 + 28, x1 - 20, 84):
            done = mx <= fill_x
            draw.ellipse([mx - 9, ly - 9, mx + 9, ly + 9], fill=accent_rgb if done else (51, 65, 85), outline=cream, width=2)
    elif ui == "meter":
        draw.text((x0 + 18, y0 + 18), (beat.ui_label or "EVIDENCE LEVEL").upper()[:20], font=lbl_font, fill=accent_rgb)
        draw.rounded_rectangle([x0 + 22, y0 + 68, x1 - 22, y0 + 98], radius=14, fill=(30, 41, 59), outline=ink, width=2)
        fw = int((x1 - x0 - 48) * p)
        draw.rounded_rectangle([x0 + 24, y0 + 70, x0 + 24 + max(18, fw), y0 + 96], radius=12, fill=accent_rgb)
    elif ui == "comparison_bar":
        draw.text((x0 + 18, y0 + 14), (beat.ui_label or "CLUE COMPARE").upper()[:20], font=lbl_font, fill=accent_rgb)
        w1 = int(280 * min(1.0, p * 0.65))
        w2 = int(280 * min(1.0, p * 0.95))
        draw.rounded_rectangle([x0 + 22, y0 + 54, x0 + 22 + max(24, w1), y0 + 76], radius=8, fill=(56, 189, 248))
        draw.rounded_rectangle([x0 + 22, y0 + 88, x0 + 22 + max(24, w2), y0 + 110], radius=8, fill=accent_rgb)
    elif ui == "map":
        draw.text((x0 + 18, y0 + 16), (beat.ui_label or "LOCATION TRACE").upper()[:20], font=lbl_font, fill=accent_rgb)
        pts = [(x0 + 40, y0 + 94), (x0 + 160, y0 + 68), (x0 + 275, y0 + 96), (x0 + 356, y0 + 64)]
        draw.line(pts, fill=(71, 85, 105), width=5)
        idx_cur = min(len(pts) - 1, int(p * (len(pts) - 0.01)))
        px, py = pts[idx_cur]
        pr = 12 + int(abs(math.sin(progress * 12)) * 5)
        draw.ellipse([px - pr, py - pr, px + pr, py + pr], outline=accent_rgb, width=3)
        draw.ellipse([px - 7, py - 7, px + 7, py + 7], fill=accent_rgb)
    else:
        draw.text((x0 + 18, y0 + 18), (beat.ui_label or f"CLUE #{beat.scene_number}").upper()[:20], font=lbl_font, fill=accent_rgb)
        draw.text((x0 + 18, y0 + 64), f"BEAT {beat.scene_number}  •  ACTIVE", font=_load_font(26, bold=True), fill=cream)


def _draw_highlighted_caption(
    draw: ImageDraw.ImageDraw,
    width: int,
    chunk_text: str,
    highlight_word: str,
    sub_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    accent_rgb: tuple[int, int, int],
) -> None:
    """Bottom-centered Hindi/Hinglish caption with crisp keyword highlighting."""
    cream = (255, 247, 237)
    ink = (15, 23, 42)
    draw.rounded_rectangle([46, 1348, width - 46, 1656], radius=30, fill=(10, 12, 18))
    draw.rounded_rectangle([46, 1348, width - 46, 1656], radius=30, outline=accent_rgb, width=4)

    words = chunk_text.split()
    if not words:
        return
    hw = (highlight_word or "").strip().lower().strip(".,!?")
    if not hw:
        # Highlight the punchiest/longest word automatically
        hw = max(words, key=lambda w: len(re.sub(r"[^a-zA-Z0-9]", "", w))).lower().strip(".,!?")

    # Group into up to 2 centered lines
    lines: list[list[str]] = []
    cur: list[str] = []
    for w in words:
        if len(" ".join([*cur, w])) > 18 and cur:
            lines.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(cur)
    lines = lines[:2]

    line_h = 74
    y_start = 1502 - ((len(lines) - 1) * line_h) // 2
    for li, lwords in enumerate(lines):
        full_line = " ".join(lwords)
        total_w = draw.textlength(full_line, font=sub_font)
        x_cur = (width - total_w) / 2.0
        y_pos = y_start + li * line_h
        for wi, w in enumerate(lwords):
            clean_w = w.lower().strip(".,!?")
            col = accent_rgb if clean_w == hw else cream
            draw.text((x_cur, y_pos), w, font=sub_font, fill=col, anchor="lm", stroke_width=4, stroke_fill=ink)
            piece = w + (" " if wi < len(lwords) - 1 else "")
            x_cur += draw.textlength(piece, font=sub_font)

# ---------------------------------------------------------------------------
# Procedural Character Renderer (dynamic attributes + lip-sync + blink + motion)
# ---------------------------------------------------------------------------

def _draw_procedural_character(
    draw: ImageDraw.ImageDraw,
    char: dict[str, Any],
    cx: int,
    base_y: int,
    expression: str,
    mouth_state: str,
    blinking: bool,
    t_sec: float,
    is_talking: bool,
    is_chai_pillar: bool,
    scale_mult: float = 1.0,
    gaze_dir: int = 0,
) -> None:
    """Draw any character dynamically from story_arcs.json attributes."""
    ink = (30, 20, 16)
    cream = (255, 247, 237)
    skin = _hex_to_rgb(char.get("skin_tone", "#D99A6C"))
    outfit = _hex_to_rgb(char.get("outfit_color", "#2563EB"))
    gender = str(char.get("gender", "male")).lower()
    age_group = str(char.get("age_group", "adult")).lower()
    hair_style = str(char.get("hair_style", "short_wavy")).lower()
    accessory = str(char.get("accessory", "none")).lower()
    char_id = str(char.get("id", "")).lower()

    # Scale proportions cleanly by age group
    scale = (0.84 if age_group == "kid" else (0.98 if age_group == "elder" else 1.0)) * scale_mult
    head_r = int(146 * (1.06 if age_group == "kid" else 1.0) * scale)
    shoulder_w = int(188 * scale)
    body_h = int(385 * scale)

    # Living breathing bob + talking bounce + subtle head tilt
    breath_y = int(math.sin(t_sec * 2.6) * 5)
    talk_y = int(abs(math.sin(t_sec * 12.0)) * -10) if is_talking else 0
    tilt_x = int(math.sin(t_sec * 5.8) * 6) if is_talking else int(math.sin(t_sec * 1.9) * 3)
    cx = cx + int(math.sin(t_sec * 1.4) * (5 if is_talking else 3))

    head_y = base_y - body_h - int(head_r * 0.72) + breath_y + talk_y
    body_top = head_y + int(head_r * 0.84)
    hx = cx + tilt_x

    # Articulated arms with living gesture swing
    swing = math.sin(t_sec * (7.5 if is_talking else 2.0)) * (26 if is_talking else 9)
    l_hand_x, l_hand_y = cx - shoulder_w - 42, body_top + 195 + int(swing)
    r_hand_x, r_hand_y = cx + shoulder_w + 42, body_top + 175 - int(swing)
    draw.line([(cx - shoulder_w + 25, body_top + 70), (l_hand_x, l_hand_y)], fill=outfit, width=int(56 * scale))
    draw.line([(cx + shoulder_w - 25, body_top + 70), (r_hand_x, r_hand_y)], fill=outfit, width=int(56 * scale))
    draw.ellipse([l_hand_x - 32, l_hand_y - 32, l_hand_x + 32, l_hand_y + 32], fill=skin, outline=ink, width=6)
    draw.ellipse([r_hand_x - 32, r_hand_y - 32, r_hand_x + 32, r_hand_y + 32], fill=skin, outline=ink, width=6)

    # Torso
    draw.rounded_rectangle(
        [cx - shoulder_w, body_top, cx + shoulder_w, body_top + body_h],
        radius=int(95 * scale),
        fill=outfit,
        outline=ink,
        width=9,
    )

    # Collar / outfit details
    draw.polygon([(cx - 46, body_top), (cx, body_top + 68), (cx + 46, body_top)], fill=cream, outline=ink)

    # Accessories on torso
    if accessory == "apron":
        apron_col = (245, 158, 11) if (is_chai_pillar and char_id == "raju") else cream
        draw.rounded_rectangle([cx - int(shoulder_w * 0.62), body_top + 48, cx + int(shoulder_w * 0.62), body_top + body_h], radius=24, fill=apron_col, outline=ink, width=7)
    elif accessory == "scarf":
        scarf_col = _blend(outfit, (254, 240, 138), 0.55)
        draw.rounded_rectangle([cx - int(shoulder_w * 0.72), body_top - 8, cx + int(shoulder_w * 0.72), body_top + 56], radius=26, fill=scarf_col, outline=ink, width=7)
        draw.rounded_rectangle([cx + 42, body_top + 38, cx + 102, body_top + 215], radius=16, fill=scarf_col, outline=ink, width=6)
    elif accessory == "badge":
        bx, by = cx + int(shoulder_w * 0.42), body_top + 115
        draw.ellipse([bx - 28, by - 28, bx + 28, by + 28], fill=(250, 204, 21), outline=ink, width=5)
        draw.ellipse([bx - 12, by - 12, bx + 12, by + 12], fill=(217, 119, 6))

    # Neck + Ears + Head
    draw.rectangle([hx - 38, head_y + head_r - 36, hx + 38, body_top + 20], fill=skin, outline=ink, width=7)
    ear_r = int(28 * scale)
    draw.ellipse([hx - head_r - ear_r + 14, head_y - 24, hx - head_r + ear_r + 14, head_y + 38], fill=skin, outline=ink, width=7)
    draw.ellipse([hx + head_r - ear_r - 14, head_y - 24, hx + head_r + ear_r - 14, head_y + 38], fill=skin, outline=ink, width=7)

    # Back hair (ponytail/bun/bob)
    hair_col = (148, 163, 184) if age_group == "elder" else (31, 22, 19)
    if hair_style == "ponytail":
        draw.ellipse([hx + head_r - 24, head_y - 40, hx + head_r + 74, head_y + 135], fill=hair_col, outline=ink, width=7)
    elif hair_style == "bun":
        draw.ellipse([hx - 58, head_y - head_r - 68, hx + 58, head_y - head_r + 22], fill=hair_col, outline=ink, width=7)
    elif hair_style == "bob":
        draw.rounded_rectangle([hx - head_r - 18, head_y - 38, hx + head_r + 18, head_y + head_r - 10], radius=56, fill=hair_col, outline=ink, width=7)

    # Head shape
    draw.ellipse([hx - head_r, head_y - head_r, hx + head_r, head_y + head_r], fill=skin, outline=ink, width=9)

    # Top hair style
    if hair_style == "spiky":
        draw.chord([hx - head_r - 4, head_y - head_r - 18, hx + head_r + 4, head_y + 8], 180, 360, fill=hair_col, outline=ink, width=6)
        for sx in (-82, -28, 28, 82):
            draw.polygon([(hx + sx - 28, head_y - head_r + 28), (hx + sx, head_y - head_r - 46), (hx + sx + 28, head_y - head_r + 28)], fill=hair_col)
    elif hair_style == "curly":
        for ang in range(195, 355, 22):
            rad = math.radians(ang)
            px = hx + int((head_r - 6) * math.cos(rad))
            py = head_y + int((head_r - 8) * math.sin(rad))
            draw.ellipse([px - 42, py - 42, px + 42, py + 42], fill=hair_col, outline=ink, width=4)
    elif hair_style == "bald_sides":
        draw.arc([hx - head_r - 4, head_y - head_r + 26, hx - head_r + 46, head_y + 18], 110, 260, fill=hair_col, width=26)
        draw.arc([hx + head_r - 46, head_y - head_r + 26, hx + head_r + 4, head_y + 18], 280, 70, fill=hair_col, width=26)
    else:
        draw.chord([hx - head_r - 4, head_y - head_r - 18, hx + head_r + 4, head_y + 8], 175, 365, fill=hair_col, outline=ink, width=6)

    # Hat accessory
    if accessory == "hat":
        draw.rounded_rectangle([hx - head_r - 22, head_y - head_r + 4, hx + head_r + 22, head_y - head_r + 36], radius=14, fill=outfit, outline=ink, width=7)
        draw.chord([hx - head_r + 14, head_y - head_r - 84, hx + head_r - 14, head_y - head_r + 36], 180, 360, fill=_blend(outfit, ink, 0.2), outline=ink, width=7)

    # Expression Eyes + Blinking
    expr = expression.lower()
    eye_y = head_y - int(head_r * 0.14)
    lex, rex = hx - int(head_r * 0.36), hx + int(head_r * 0.36)
    is_shock = any(k in expr for k in ("shock", "surpris", "gasp"))
    is_angry = "angry" in expr or "mad" in expr
    is_smug = "smug" in expr or "smirk" in expr
    is_think = "think" in expr or "curious" in expr
    is_sad = "sad" in expr

    if blinking:
        draw.line([lex - 22, eye_y, lex + 22, eye_y], fill=ink, width=8)
        draw.line([rex - 22, eye_y, rex + 22, eye_y], fill=ink, width=8)
    else:
        er = int((28 if is_shock else 23) * scale)
        pr = int((7 if is_shock else 10) * scale)
        px_off = gaze_dir * 6 if gaze_dir != 0 else (5 if is_smug else (-5 if is_think else 0))
        for ex in (lex, rex):
            draw.ellipse([ex - er, eye_y - er, ex + er, eye_y + er], fill=(255, 255, 255), outline=ink, width=5)
            draw.ellipse([ex - pr + px_off, eye_y - pr, ex + pr + px_off, eye_y + pr], fill=ink)
            draw.ellipse([ex - pr + px_off - 3, eye_y - pr - 3, ex - pr + px_off + 4, eye_y - pr + 4], fill=(255, 255, 255))

    # Eyebrows
    if is_angry:
        draw.line([lex - 26, eye_y - 46, lex + 24, eye_y - 26], fill=ink, width=9)
        draw.line([rex - 24, eye_y - 26, rex + 26, eye_y - 46], fill=ink, width=9)
    elif is_sad:
        draw.line([lex - 26, eye_y - 28, lex + 24, eye_y - 46], fill=ink, width=8)
        draw.line([rex - 24, eye_y - 46, rex + 26, eye_y - 28], fill=ink, width=8)
    elif is_shock:
        draw.arc([lex - 28, eye_y - 68, lex + 28, eye_y - 30], 190, 350, fill=ink, width=8)
        draw.arc([rex - 28, eye_y - 68, rex + 28, eye_y - 30], 190, 350, fill=ink, width=8)
    elif is_smug or is_think:
        draw.line([lex - 24, eye_y - 38, lex + 22, eye_y - 28], fill=ink, width=8)
        draw.line([rex - 22, eye_y - 44, rex + 26, eye_y - 52], fill=ink, width=8)
    else:
        draw.arc([lex - 24, eye_y - 50, lex + 24, eye_y - 24], 190, 350, fill=ink, width=7)
        draw.arc([rex - 24, eye_y - 50, rex + 24, eye_y - 24], 190, 350, fill=ink, width=7)

    # Glasses accessory
    if accessory == "glasses":
        gr = int(33 * scale)
        draw.ellipse([lex - gr, eye_y - gr, lex + gr, eye_y + gr], outline=(30, 41, 59), width=6)
        draw.ellipse([rex - gr, eye_y - gr, rex + gr, eye_y + gr], outline=(30, 41, 59), width=6)
        draw.line([lex + gr, eye_y, rex - gr, eye_y], fill=(30, 41, 59), width=6)

    # Nose
    draw.arc([hx - 14, head_y + 2, hx + 14, head_y + 30], 30, 150, fill=ink, width=5)

    # Mustache strictly ONLY for Raju/Seth inside raju_chai_corner
    if is_chai_pillar and char_id == "raju":
        draw.polygon([(hx, head_y + 30), (hx - 44, head_y + 50), (hx, head_y + 40), (hx + 44, head_y + 50)], fill=ink)
    elif is_chai_pillar and char_id == "seth":
        draw.polygon([(hx, head_y + 28), (hx - 62, head_y + 48), (hx, head_y + 40), (hx + 62, head_y + 48)], fill=ink)
    elif gender == "male" and age_group == "elder":
        draw.line([hx - 36, head_y + 38, hx + 36, head_y + 38], fill=(148, 163, 184), width=10)

    # Audio-Synced 3-State Lip-Sync Mouth (`closed` | `half_open` | `wide_open`)
    my = head_y + int(head_r * 0.48)
    if mouth_state == "wide_open":
        draw.ellipse([hx - 32, my - 22, hx + 32, my + 34], fill=(127, 29, 29), outline=ink, width=5)
        draw.rectangle([hx - 20, my - 18, hx + 20, my - 6], fill=(255, 255, 255))
        draw.ellipse([hx - 18, my + 12, hx + 18, my + 30], fill=(248, 113, 113))
    elif mouth_state == "half_open":
        draw.rounded_rectangle([hx - 28, my - 10, hx + 28, my + 18], radius=14, fill=(127, 29, 29), outline=ink, width=5)
        draw.rectangle([hx - 18, my - 6, hx + 18, my + 2], fill=(255, 255, 255))
    else:
        if is_sad or is_angry:
            draw.arc([hx - 28, my - 4, hx + 28, my + 26], 195, 345, fill=ink, width=7)
        else:
            draw.arc([hx - 32, my - 18, hx + 32, my + 18], 12, 168, fill=ink, width=7)


# ---------------------------------------------------------------------------
# Direct Raw-RGB Pipe Scene Renderer (NO temp PNGs!)
# ---------------------------------------------------------------------------

def _render_scene_movie_clip(
    ffmpeg_path: str,
    beat: SceneBeat,
    speaker: dict[str, Any],
    vo_info: dict[str, Any],
    total_scenes: int,
    topic: str,
    format_mode: str,
    story_bible: dict[str, Any],
    width: int,
    height: int,
    out_mp4: Path,
    episode_number: int | None = None,
    total_episodes: int = 10,
    companions: list[dict[str, Any]] | None = None,
    accent_hex: str = "#F59E0B",
    channel_name: str = "CLIPS OF STORY",
) -> dict[str, Any]:
    """Stream animated 12fps RGB24 frames straight to FFmpeg stdin -> 24fps H.264 MP4."""
    duration = float(vo_info["duration_sec"])
    num_frames = max(12, int(round(duration * ANIM_FPS)))
    actual_duration_sec = round(num_frames / ANIM_FPS, 4)
    is_chai_pillar = format_mode == "raju_chai_corner"

    bg_cache = _build_static_background(width, height, format_mode, beat.scene_number, beat.is_punchline, story_bible)
    lip_states = compute_lip_sync_states(ffmpeg_path, vo_info["mp3_path"], num_frames, anim_fps=ANIM_FPS)

    # Pre-split subtitle chunks for crisp pop-in synced captions
    words = clean_tts_text(beat.voiceover).split()
    chunk_size = 5
    chunks = [" ".join(words[i : i + chunk_size]) for i in range(0, len(words), chunk_size)] or [""]

    badge_font = _load_font(31, bold=True)
    sub_font = _load_font(56, bold=True)
    footer_font = _load_font(30, bold=True)
    cream = (255, 247, 237)
    ink = (24, 16, 12)
    accent = _hex_to_rgb(accent_hex, (245, 158, 11))
    short_topic = textwrap.shorten(topic, width=32, placeholder="...")
    footer_label = story_bible.get("formats", {}).get(format_mode, {}).get("label", channel_name).upper()

    # Deterministic blink cycle period (2.5 - 4.0s)
    import zlib

    blink_period = 2.6 + (zlib.crc32(speaker["id"].encode("utf-8")) % 14) * 0.1
    entering_from_left = beat.scene_number % 2 == 1

    cmd = [
        ffmpeg_path, "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}",
        "-r", str(ANIM_FPS),
        "-i", "-",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-r", str(OUT_FPS),
        "-movflags", "+faststart",
        str(out_mp4),
    ]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    try:
        for fi in range(num_frames):
            t_sec = fi / ANIM_FPS
            frame = bg_cache.copy()
            draw = ImageDraw.Draw(frame)

            # 1. Living background + weather/lighting shift
            _draw_living_atmosphere(draw, width, t_sec, format_mode, beat.scene_number)
            _draw_weather_and_lighting(draw, width, height, t_sec, beat.weather, beat.scene_number)

            # 1b. Active Ensemble: render 1-2 live listening companion characters (never frozen!)
            for c_idx, comp in enumerate((companions or [])[:2]):
                comp_x = 185 if c_idx == 0 else width - 185
                comp_gaze = 1 if c_idx == 0 else -1
                comp_blink_p = 2.9 + c_idx * 0.65
                comp_blinking = (t_sec % comp_blink_p) >= (comp_blink_p - 0.14)
                _draw_procedural_character(
                    draw=draw,
                    char=comp,
                    cx=comp_x,
                    base_y=1248,
                    expression="thinking" if beat.expression in ("surprised", "angry") else "happy",
                    mouth_state="closed",
                    blinking=comp_blinking,
                    t_sec=t_sec + c_idx * 1.1,
                    is_talking=False,
                    is_chai_pillar=is_chai_pillar,
                    scale_mult=0.66,
                    gaze_dir=comp_gaze,
                )

            # 2. Slide-in / walk-in entrance during first 0.45s (extra lively on guest entrance!)
            entrance_dur = 0.60 if beat.is_guest_entrance else 0.35
            if t_sec < entrance_dur:
                prog = t_sec / entrance_dur
                eased = 1.0 - (1.0 - prog) ** 3
                start_x = -260 if entering_from_left else width + 260
                cx = int(start_x + (width // 2 - start_x) * eased)
            else:
                cx = width // 2

            # 3. Eye blink + lip-sync + expression
            cycle_pos = t_sec % blink_period
            blinking = cycle_pos >= (blink_period - 0.16)
            mouth_state = lip_states[fi] if fi < len(lip_states) else "closed"
            is_talking = mouth_state != "closed"

            _draw_procedural_character(
                draw=draw,
                char=speaker,
                cx=cx,
                base_y=1270,
                expression=beat.expression,
                mouth_state=mouth_state,
                blinking=blinking,
                t_sec=t_sec,
                is_talking=is_talking,
                is_chai_pillar=is_chai_pillar,
            )

            # 4. Top-bar scene pill & PART X/10 Series Badge
            pill_text = f"SCENE {beat.scene_number}/{total_scenes}  •  {speaker['name'].upper()}"
            draw.rounded_rectangle([46, 168, width - 270 if episode_number else width - 46, 234], radius=33, fill=ink)
            tx = (46 + (width - 270 if episode_number else width - 46)) // 2
            draw.text((tx, 201), pill_text, font=badge_font, fill=cream, anchor="mm")

            if episode_number and episode_number > 0:
                draw.rounded_rectangle([width - 252, 168, width - 40, 234], radius=33, fill=(234, 88, 12), outline=cream, width=4)
                draw.text((width - 146, 201), f"PART {episode_number}/{total_episodes}", font=badge_font, fill=cream, anchor="mm")

            if beat.is_guest_entrance:
                draw.rounded_rectangle([width // 2 - 210, 256, width // 2 + 210, 314], radius=29, fill=(99, 102, 241), outline=cream, width=4)
                draw.text((width // 2, 285), "NEW CHARACTER!", font=badge_font, fill=cream, anchor="mm")

            # 5. Dynamic Movie Camera (subtle zoom/pan + dramatic shake on punchline/surprise/angry)
            progress = fi / max(1, num_frames - 1)
            zoom = 1.0 + (0.09 * progress if beat.camera_motion != "zoom_out" else 0.09 * (1.0 - progress))
            if beat.is_punchline:
                zoom = min(1.16, 1.0 + 0.14 * min(1.0, fi / 8.0))
            if zoom > 1.005:
                cw = int(width / zoom)
                ch = int(height / zoom)
                shake_x, shake_y = 0, 0
                if (beat.is_punchline or beat.expression in ("surprised", "angry")) and fi < 10:
                    amp = int((10 - fi) * 1.4)
                    shake_x = int(math.sin(fi * 3.1) * amp)
                    shake_y = int(math.cos(fi * 2.7) * amp)
                x0 = max(0, min(width - cw, (width - cw) // 2 + shake_x))
                y0 = max(0, min(height - ch, int((height - ch) * 0.42) + shake_y))
                frame = frame.crop((x0, y0, x0 + cw, y0 + ch)).resize((width, height), Image.BILINEAR)
                draw = ImageDraw.Draw(frame)

            # 5b. Animated UI/Evidence overlay card
            _draw_evidence_ui_overlay(draw, width, beat, progress, accent)

            # 6. Bottom-centered Hindi/Hinglish caption with keyword highlighting
            chunk_idx = min(len(chunks) - 1, int(progress * len(chunks)))
            _draw_highlighted_caption(draw, width, chunks[chunk_idx], beat.highlight_word, sub_font, accent)

            draw.text((width // 2, 1785), f"{footer_label}  •  {short_topic}", font=footer_font, fill=(254, 243, 199), anchor="mm")

            proc.stdin.write(frame.tobytes())
    finally:
        if proc.stdin:
            proc.stdin.close()

    stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg rawvideo pipe failed for scene {beat.scene_number}:\n{stderr[-1000:]}")

    return {
        "scene_number": beat.scene_number,
        "mp4_path": out_mp4,
        "duration_sec": actual_duration_sec,
        "num_frames": num_frames,
    }


def _pad_scene_audio_to_wav(
    ffmpeg_path: str,
    src_mp3: Path,
    out_wav: Path,
    target_duration_sec: float,
) -> Path:
    """Normalize a scene voiceover to 44.1kHz mono PCM WAV padded/trimmed to exact scene duration."""
    dur = max(0.5, float(target_duration_sec))
    cmd = [
        ffmpeg_path, "-y",
        "-i", str(src_mp3),
        "-af", f"apad=whole_dur={dur:.4f}",
        "-t", f"{dur:.4f}",
        "-ar", "44100",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size == 0:
        raise RuntimeError(f"FFmpeg audio padding failed for {src_mp3.name}:\n{proc.stderr[-800:]}")
    return out_wav


def _assemble_take_mp4(
    ffmpeg_path: str,
    run_dir: Path,
    scene_mp4s: list[Path],
    scene_wavs: list[Path],
    output_mp4: Path,
    total_duration: float,
    take_number: int,
) -> None:
    """Concat scene clips + duration-locked scene WAVs + subtle copyright-safe pink ambient bed."""
    vlist = run_dir / f"_vlist_{take_number}.txt"
    alist = run_dir / f"_alist_{take_number}.txt"
    vlist.write_text("\n".join(f"file '{p.name}'" for p in scene_mp4s) + "\n", encoding="utf-8")
    alist.write_text("\n".join(f"file '{p.name}'" for p in scene_wavs) + "\n", encoding="utf-8")

    # Single fast mux pass: stream-copy H.264 video, mix aligned PCM VO + subtle ducked ambient bed
    audio_filter = (
        f"anoisesrc=c=pink:r=44100:d={total_duration:.3f}:a=0.015,lowpass=f=420[amb];"
        f"[1:a]atrim=0:{total_duration:.3f},asetpts=PTS-STARTPTS,volume=1.0,asplit=2[vo_sc][vo_mix];"
        f"[amb][vo_sc]sidechaincompress=threshold=0.03:ratio=8:attack=15:release=250[amb_ducked];"
        f"[vo_mix][amb_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
    )
    cmd = [
        ffmpeg_path, "-y",
        "-f", "concat", "-safe", "0", "-i", vlist.name,
        "-f", "concat", "-safe", "0", "-i", alist.name,
        "-filter_complex", audio_filter,
        "-map", "0:v:0",
        "-map", "[aout]",
        "-t", f"{total_duration:.3f}",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        output_mp4.name,
    ]
    proc = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, text=True)
    vlist.unlink(missing_ok=True)
    alist.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg final assembly failed for take_{take_number}.mp4:\n{proc.stderr[-1200:]}")


# ---------------------------------------------------------------------------
# Public Entry Point
# ---------------------------------------------------------------------------

def create_shorts_run(
    topic: str | None = None,
    run_id: str | None = None,
    cfg: ChannelConfig | None = None,
    brief: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate 3 distinct 55-60s procedurally animated movie Shorts takes in parallel."""
    t_start = time.perf_counter()
    cfg = cfg or load_channel_config()
    ffmpeg_path = require_ffmpeg()
    width, height = cfg.parse_resolution()
    visual_mode = get_visual_mode()
    story_bible = load_story_bible()
    series_bible = load_series_bible() or {}
    locked_narrator = (brief or {}).get("narrator_voice") or series_bible.get("narrator_voice")
    locked_accent = str(series_bible.get("caption_style", {}).get("highlight_color") or "#F59E0B")

    format_mode = str((brief or {}).get("content_pillar") or (brief or {}).get("format_mode") or "everyday_twist_fable").strip()
    episode_number = int((brief or {}).get("episode_number") or 0) or None
    total_episodes = int((brief or {}).get("total_episodes") or 10)
    resolved_topic = (topic or "").strip() or str((brief or {}).get("topic", "")).strip()

    # Dynamic cast: strictly Raju/Vikram/Seth ONLY on raju_chai_corner
    cast_characters = list((brief or {}).get("cast_characters") or [])
    if not cast_characters:
        cast_characters = (
            get_chai_pillar_cast()
            if format_mode == "raju_chai_corner"
            else build_dynamic_cast(format_mode, resolved_topic or format_mode, str((brief or {}).get("angle", "")), use_gemini=False)
        )
    cast_map = {c["id"]: c for c in cast_characters}

    actual_run_id = run_id or generate_run_id()
    emit_event("creator", "started", f"v6.0 Movie Engine [{format_mode}] ({len(cast_characters)} cast)", run_id=actual_run_id)
    print(f"[creator] Starting v6.0 run {actual_run_id} [{format_mode}] | cast={[c['name'] for c in cast_characters]}")

    pkg = _pick_story_package(cfg, story_bible, topic, cast_characters, brief=brief)
    run_dir = OUTPUT_DIR / actual_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    render_profile = get_production_profile(getattr(cfg, "production_profile", "balanced"))
    max_workers = min(int(render_profile["max_workers"]), os.cpu_count() or 2)
    takes_meta: list[dict[str, Any]] = []

    for take in pkg.takes:
        take_num = take.take_number
        lint = lint_script(
            f"{take.hook} {take.narration} {take.twist_payoff}",
            minimum_seconds=cfg.min_duration_sec,
            maximum_seconds=cfg.max_duration_sec,
        )
        if not lint["passed"]:
            raise ValueError(f"Take {take_num} failed hook/duration lint: {', '.join(lint['issues'])}")
        character_check = check_character_consistency(
            [scene.model_dump() for scene in take.scenes], cast_characters
        )
        if not character_check["passed"]:
            raise ValueError(f"Take {take_num} failed character consistency: {', '.join(character_check['issues'])}")
        visual_plan = plan_visuals(
            [scene.model_dump() for scene in take.scenes],
            pillar=format_mode,
            animation_style=getattr(cfg, "animation_style", "mixed"),
            production_profile=getattr(cfg, "production_profile", "balanced"),
        )
        prepare_checkpoint(
            run_dir,
            take_num,
            [scene.model_dump() for scene in take.scenes],
            cast_map,
            retry_limit=2,
        )
        print(f"[creator] Parallel TTS for take_{take_num}.mp4 ({len(take.scenes)} scenes)...")
        try:
            vo_results = synthesize_scenes_parallel(take.scenes, cast_map, run_dir, take_num, ffmpeg_path, locked_narrator=locked_narrator)
        except Exception as exc:
            for scene in take.scenes:
                mark_scene(run_dir, take_num, scene.scene_number, "failed", error=f"voice: {exc}")
            raise
        for scene, voice in zip(take.scenes, vo_results):
            mark_scene(run_dir, take_num, scene.scene_number, "voice_approved", artifacts={"audio": str(voice["mp3_path"])})
        audio_total = sum(float(r["duration_sec"]) for r in vo_results)

        # Upgraded 55-60s target window: pad scene durations (matching per-scene silence WAVs added below!)
        if audio_total < cfg.min_duration_sec:
            target_total_duration = min(cfg.max_duration_sec, cfg.min_duration_sec + 2)
            print(f"[creator] Padding {audio_total:.1f}s of audio to {target_total_duration:.0f}s.")
            pad_extra = (target_total_duration - audio_total) / max(1, len(vo_results))
            for r in vo_results:
                r["duration_sec"] = round(float(r["duration_sec"]) + pad_extra, 3)
        elif audio_total > cfg.max_duration_sec:
            raise ValueError(f"Narration is {audio_total:.1f}s, exceeding configured maximum {cfg.max_duration_sec}s. Shorten the script before rendering.")

        print(f"[creator] Parallel rawvideo render ({max_workers} workers) for take_{take_num}.mp4...")
        default_char = cast_characters[0]
        scene_outputs: dict[int, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for i, beat in enumerate(take.scenes):
                scene_path = run_dir / f"_sc_{take_num}_{beat.scene_number}.mp4"
                if not can_reuse_scene(
                    run_dir,
                    take_num,
                    beat.scene_number,
                    scene_fingerprint(beat.model_dump(), cast_map.get(beat.character_id, default_char)),
                    [scene_path, vo_results[i]["mp3_path"]],
                ):
                    mark_scene(run_dir, take_num, beat.scene_number, "rendering")
            futs = {
                pool.submit(
                    _render_scene_movie_clip,
                    ffmpeg_path,
                    beat,
                    cast_map.get(beat.character_id, default_char),
                    vo_results[i],
                    len(take.scenes),
                    pkg.topic,
                    format_mode,
                    story_bible,
                    width,
                    height,
                    run_dir / f"_sc_{take_num}_{beat.scene_number}.mp4",
                    episode_number,
                    total_episodes,
                    [c for cid, c in cast_map.items() if cid != beat.character_id][:2],
                    locked_accent,
                    cfg.channel_name,
                ): beat.scene_number
                for i, beat in enumerate(take.scenes)
                if not can_reuse_scene(
                    run_dir,
                    take_num,
                    beat.scene_number,
                    scene_fingerprint(beat.model_dump(), cast_map.get(beat.character_id, default_char)),
                    [run_dir / f"_sc_{take_num}_{beat.scene_number}.mp4", vo_results[i]["mp3_path"]],
                )
            }
            for i, beat in enumerate(take.scenes):
                scene_path = run_dir / f"_sc_{take_num}_{beat.scene_number}.mp4"
                if can_reuse_scene(
                    run_dir,
                    take_num,
                    beat.scene_number,
                    scene_fingerprint(beat.model_dump(), cast_map.get(beat.character_id, default_char)),
                    [scene_path, vo_results[i]["mp3_path"]],
                ):
                    scene_outputs[beat.scene_number] = {
                        "scene_number": beat.scene_number,
                        "mp4_path": scene_path,
                        "duration_sec": probe_media_duration(scene_path),
                    }
            for fut in as_completed(futs):
                beat = next(item for item in take.scenes if item.scene_number == futs[fut])
                try:
                    res = fut.result()
                except Exception as exc:
                    mark_scene(run_dir, take_num, beat.scene_number, "failed", error=str(exc))
                    raise
                scene_outputs[res["scene_number"]] = res
                mark_scene(
                    run_dir,
                    take_num,
                    beat.scene_number,
                    "approved",
                    artifacts={"video": str(res["mp4_path"]), "audio": str(vo_results[beat.scene_number - 1]["mp3_path"])},
                )

        ordered_mp4s: list[Path] = []
        ordered_mp3s: list[Path] = []
        ordered_wavs: list[Path] = []
        rendered_total_dur = 0.0
        for i, beat in enumerate(take.scenes):
            sc_info = scene_outputs[beat.scene_number]
            sc_dur = float(sc_info["duration_sec"])
            src_mp3 = vo_results[i]["mp3_path"]
            pad_wav = run_dir / f"_vo_pad_{take_num}_{beat.scene_number}.wav"
            _pad_scene_audio_to_wav(ffmpeg_path, src_mp3, pad_wav, sc_dur)
            ordered_mp4s.append(sc_info["mp4_path"])
            ordered_mp3s.append(src_mp3)
            ordered_wavs.append(pad_wav)
            rendered_total_dur += sc_dur

        total_duration = rendered_total_dur
        scene_qa = check_scene_outputs([scene_outputs[beat.scene_number]["mp4_path"] for beat in take.scenes])
        if not scene_qa["passed"]:
            raise ValueError(f"Take {take_num} failed scene QA: {', '.join(scene_qa['issues'])}")
        out_mp4 = run_dir / f"take_{take_num}.mp4"
        _assemble_take_mp4(ffmpeg_path, run_dir, ordered_mp4s, ordered_wavs, out_mp4, total_duration, take_num)

        # Keep scene MP4/MP3 artifacts for checkpoint resume. Temporary pad WAVs
        # are safe to remove because they are deterministically rebuilt.
        for p in ordered_wavs:
            p.unlink(missing_ok=True)

        takes_meta.append(
            {
                "take_number": take_num,
                "file": out_mp4.name,
                "style": take.style,
                "title": take.title,
                "description": take.description,
                "tags": take.tags,
                "hook": take.hook,
                "narration": take.narration,
                "twist_payoff": take.twist_payoff,
                "pacing_note": take.pacing_note,
                "scenes": [s.model_dump() for s in take.scenes],
                "scene_count": len(take.scenes),
                "audio_duration_sec": round(audio_total, 2),
                "duration_sec": round(total_duration, 2),
                "word_count": len(take.narration.split()),
                "tts_source": vo_results[0]["engine"] if vo_results else "edge-tts",
                "voice_log": [{k: v for k, v in r.items() if k != "mp3_path"} for r in vo_results],
                "audio_safety": "copyright_safe_neural_tts_and_synthesized_ambience",
                "media_source": f"procedural_movie_v6:{format_mode}",
                "visual_mode": visual_mode,
                "production_profile": render_profile,
                "visual_plan": visual_plan,
                "character_qa": character_check,
                "scene_qa": scene_qa,
                "file_size_bytes": out_mp4.stat().st_size,
            }
        )

    elapsed = round(time.perf_counter() - t_start, 2)
    run_meta = {
        "run_id": actual_run_id,
        "engine_version": "6.0",
        "channel_name": cfg.channel_name,
        "channel_handle": cfg.channel_handle,
        "channel_id": cfg.channel_id,
        "aspect_ratio": cfg.aspect_ratio,
        "visual_mode": visual_mode,
        "production_profile": render_profile,
        "format_mode": format_mode,
        "content_pillar": format_mode,
        "pillar": format_mode,
        "arc_id": (brief or {}).get("arc_id"),
        "arc_title": (brief or {}).get("arc_title"),
        "episode_number": episode_number,
        "total_episodes": total_episodes if episode_number else None,
        "recap_summary": (brief or {}).get("recap_summary"),
        "open_loops": (brief or {}).get("open_loops", []),
        "cast_characters": cast_characters,
        "audience_profile": cfg.audience_profile,
        "render_elapsed_sec": elapsed,
        "topic": pkg.topic,
        "angle": pkg.angle,
        "created_at": utc_now_iso(),
        "model": get_gemini_model(),
        "status": "generated",
        "takes": takes_meta,
    }
    write_json(run_dir / "run_meta.json", run_meta)
    emit_event("creator", "completed", f"v5.0 rendered {len(takes_meta)} takes in {elapsed}s", run_id=actual_run_id)
    print(f"[creator] Done! Rendered {len(takes_meta)} v5.0 animated movie takes in {elapsed}s -> {run_dir}")
    return run_meta


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate 3 v5.0 animated movie Shorts takes.")
    parser.add_argument("--topic", type=str, default=None)
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()
    run_studio_task(OUTPUT_DIR, create_shorts_run, topic=args.topic, run_id=args.run_id)
