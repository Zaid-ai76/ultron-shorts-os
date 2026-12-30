"""Creator Agent v2.0: 95-125s 2D animated story Shorts with upgraded art, xfade & safe audio."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import math
import os
import subprocess
import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field

from agents.config import (
    CACHE_DIR,
    OUTPUT_DIR,
    ChannelConfig,
    call_with_retry,
    gemini_generate_content,
    generate_run_id,
    get_gemini_client,
    get_gemini_model,
    get_visual_mode,
    is_image_gen_enabled,
    load_channel_config,
    load_story_bible,
    require_ffmpeg,
    require_ffprobe,
    strip_json_fences,
    utc_now_iso,
)
from agents.telemetry import emit_event

MIN_SHORT_DURATION_SEC = 90.0
MAX_SHORT_DURATION_SEC = 180.0
XFADE_DURATION_SEC = 0.28

VOICE_PROFILES = [
    {"voice": "hi-IN-MadhurNeural", "rate": "+6%", "accent_ass": "&H0000D7FF"},
    {"voice": "en-IN-PrabhatNeural", "rate": "+2%", "accent_ass": "&H0038BDF8"},
    {"voice": "hi-IN-SwaraNeural", "rate": "+4%", "accent_ass": "&H0066FF99"},
]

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
    character_id: str = "raju"
    character_name: str = "Chaiwala Raju"
    expression: str = "confident_grin"
    voiceover: str
    visual_prompt: str
    camera_motion: str = "zoom_in"
    is_punchline: bool = False


class TakeScript(BaseModel):
    take_number: int = Field(ge=1, le=5)
    style: str
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)
    hook: str
    narration: str
    twist_payoff: str = ""
    pacing_note: str
    scenes: list[SceneBeat] = Field(default_factory=list)


class CreativePackage(BaseModel):
    topic: str
    angle: str
    takes: list[TakeScript]


def _pick_story_package(
    cfg: ChannelConfig,
    story_bible: dict[str, Any],
    topic: str | None,
    brief: dict[str, Any] | None = None,
) -> CreativePackage:
    """Generate 3 distinct 95-125s Hindi/Hinglish 2D cartoon story takes (10-14 scenes each)."""
    model = get_gemini_model()

    chars_summary = "\n".join(
        f"- id=`{c['id']}` | {c['name']} ({c['role']}) | expressions: {', '.join(c['expressions'])}"
        for c in story_bible.get("characters", [])
    )
    rules = story_bible.get("narration_rules", {})
    directives = (brief or {}).get("take_directives") or {}
    lessons_applied = (brief or {}).get("lessons_applied") or []
    target_scenes = int((brief or {}).get("target_scene_count") or 12)
    target_words = int((brief or {}).get("target_word_count") or 265)

    style_lines = "\n".join(
        f"- Take {idx + 1} (`{style_id}`): {desc}"
        + (f" Brain direction: {directives[style_id]}" if style_id in directives else "")
        for idx, (style_id, desc) in enumerate(TAKE_STYLES[: cfg.takes_per_short])
    )
    resolved_topic = (topic or "").strip() or str((brief or {}).get("topic", "")).strip()
    format_mode = str((brief or {}).get("content_pillar") or (brief or {}).get("format_mode") or "everyday_twist_fable").strip()
    format_info = story_bible.get("formats", {}).get(format_mode, {})
    format_label = format_info.get("label", format_mode)
    format_desc = format_info.get("description", "Engaging original 2D animated Hindi/Hinglish Short.")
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
            + (f"- Open loop to resolve this episode: {loop_to_resolve}\n" if loop_to_resolve else "")
            + (
                f"- STANDALONE COLD-OPEN RULE (Ep 2..10): Start Scene 1 with a punchy 3-second recap hook (inspiration: '{recap_hook}') so a brand-new viewer enjoys this Short alone, deliver a mini-payoff, and close with a forward cliffhanger!\n"
                if ep_num > 1 and ep_num < total_eps
                else (
                    "- SERIES FINALE (Ep 10/10): Resolve the remaining mystery warmly with a big satisfying payoff!\n"
                    if ep_num >= total_eps
                    else "- SERIES PREMIERE (Ep 1/10): Hook viewers instantly, give a complete mini-payoff, and leave 1 exciting cliffhanger!\n"
                )
            )
        )
    topic_instruction = (
        f'Build all 3 takes around this exact topic/premise: "{resolved_topic}".'
        if resolved_topic
        else (
            f"Auto-pick a hilarious, relatable, original story premise "
            f"for {cfg.channel_name} ({cfg.channel_handle}) in format `{format_mode}`."
        )
    )
    lessons_block = (
        "\nSELF-IMPROVEMENT LESSONS TO APPLY:\n" + "\n".join(f"- {l}" for l in lessons_applied)
        if lessons_applied
        else ""
    )

    prompt = f"""You are the head cartoon writer for YouTube Shorts channel "{cfg.channel_name}" ({cfg.channel_handle}).
AUDIENCE: {cfg.audience_profile} (clear simple Hindi/Hinglish/English, ALL AGES, zero profanity/dark themes).
CONTENT PILLAR / FORMAT MODE: `{format_mode}` ({format_label}) — {format_desc}
{topic_instruction}
{saga_block}
CHARACTERS (use Raju/Vikram/Seth naturally when fitting the format; for non-chai formats, treat them as versatile recurring actors or narrators — do NOT force a tea stall setting if format is NOT `raju_chai_corner`):
{chars_summary}
{lessons_block}

STRICT LENGTH & STRUCTURE (VERY IMPORTANT):
- Target duration: **95–125 seconds** (strictly >= 90s, <= 180s).
- Write **10 to 14 distinct scenes** (aim for {target_scenes} scenes) and **230–300 spoken words** (aim for ~{target_words} words) per take.
- Required story arc:
  1. Scene 1: 3-second curiosity hook.
  2. Scenes 2–5: rising conflict and funny banter.
  3. Scene 6–7 (~45s mark): dramatic mid-story re-hook / surprise complication.
  4. Scenes 8–11: escalation and clever double-bluff.
  5. Final scene: sharp twist/payoff + loop-friendly closing line (`"is_punchline": true`, `"camera_motion": "punch_zoom"`).

NARRATION & CAPTION RULES:
- Language: {rules.get('language', 'natural Hindi/Hinglish in Latin script')}
- Tone: {rules.get('tone', 'energetic, playful, family-friendly Indian comedy')}
- Safety: Original comedy only. Zero copyrighted music references, zero copied movie dialogue, zero hate/politics.
- Write `narration` and every scene `voiceover` strictly in clean Latin-script Hinglish/English (no Devanagari script, no emojis, no markdown, no stage directions).

Generate {cfg.takes_per_short} DISTINCT takes using these styles:
{style_lines}

Allowed expressions: `confident_grin`, `surprised`, `shocked_eyes`, `smug`, `smirk_wink`, `angry`, `laughing`, `thinking`, `skeptical_squint`, `dramatic_gasp`.
Allowed `camera_motion`: `zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `punch_zoom`.

Return ONLY valid JSON matching this schema:
{{
  "topic": "Short catchy story title",
  "angle": "Why this premise holds retention past 90s",
  "takes": [
    {{
      "take_number": 1,
      "style": "hook_first_fast",
      "title": "Curiosity hook title under 65 chars #Shorts",
      "description": "2-line story hook description with hashtags",
      "tags": ["shorts", "hindistories", "storytime", "clipsofstory", "comedy"],
      "hook": "Exact opening line spoken in first 3 seconds",
      "narration": "Full spoken Hinglish narration across all 10-14 scenes (~230-300 words)",
      "twist_payoff": "1-sentence summary of the ending twist/punchline",
      "pacing_note": "Brief pacing note",
      "scenes": [
        {{
          "scene_number": 1,
          "character_id": "raju",
          "character_name": "Chaiwala Raju",
          "expression": "confident_grin",
          "voiceover": "Hinglish line for this beat (18-26 words)",
          "visual_prompt": "Vivid 2D flat-vector cartoon scene at Raju Chai Corner",
          "camera_motion": "zoom_in",
          "is_punchline": false
        }}
      ]
    }}
  ]
}}"""

    raw_text = gemini_generate_content(prompt, model=model)
    try:
        pkg = CreativePackage.model_validate(json.loads(strip_json_fences(raw_text)))
    except Exception as exc:
        raise RuntimeError(f"Failed to parse Gemini story JSON: {exc}\nRaw output:\n{raw_text[:800]}") from exc

    if len(pkg.takes) < cfg.takes_per_short:
        raise RuntimeError(
            f"Expected {cfg.takes_per_short} takes from Gemini, but received {len(pkg.takes)}."
        )
    pkg.takes = pkg.takes[: cfg.takes_per_short]

    char_map = {c["id"]: c["name"] for c in story_bible.get("characters", [])}
    char_ids = list(char_map.keys()) or ["raju", "vikram", "seth"]
    motions = ["zoom_in", "pan_right", "zoom_out", "pan_left"]

    for idx, take in enumerate(pkg.takes):
        if len(take.scenes) < 6:
            words = take.narration.split()
            parts = min(12, max(10, len(words) // 22))
            chunk_len = max(1, math.ceil(len(words) / parts))
            rebuilt: list[SceneBeat] = []
            for p_idx in range(parts):
                cid = char_ids[(idx + p_idx) % len(char_ids)]
                seg_text = " ".join(words[p_idx * chunk_len : (p_idx + 1) * chunk_len]).strip()
                if not seg_text:
                    continue
                is_last = p_idx == parts - 1
                rebuilt.append(
                    SceneBeat(
                        scene_number=p_idx + 1,
                        character_id=cid,
                        character_name=char_map.get(cid, cid.title()),
                        expression="surprised" if is_last else ("thinking" if p_idx % 3 == 0 else "smug"),
                        voiceover=seg_text,
                        visual_prompt=f"{char_map.get(cid, cid)} reacting at Raju Chai Corner",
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
                s.character_name = char_map.get(s.character_id, s.character_name)
                if not s.camera_motion or s.camera_motion not in {"zoom_in", "zoom_out", "pan_left", "pan_right", "punch_zoom"}:
                    s.camera_motion = motions[s_idx % len(motions)]
            take.scenes[-1].is_punchline = True
            take.scenes[-1].camera_motion = "punch_zoom"
            if not take.narration.strip():
                take.narration = " ".join(s.voiceover.strip() for s in take.scenes)

    return pkg


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (245, 158, 11)) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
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


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _try_gemini_image(
    prompt: str,
    out_png: Path,
    image_state: dict[str, Any],
) -> str | None:
    """Only runs when ENABLE_IMAGE_GEN=true (skips deprecated Imagen calls by default)."""
    if image_state.get("disabled"):
        return None

    image_model = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image").strip()
    cache_key = hashlib.sha256(f"{image_model}|9:16|{prompt}".encode("utf-8")).hexdigest()[:24]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached_file = CACHE_DIR / f"{cache_key}.png"

    if cached_file.exists() and cached_file.stat().st_size > 10_000:
        out_png.write_bytes(cached_file.read_bytes())
        return f"cache:{cache_key}"

    try:
        from google.genai import types

        client = get_gemini_client()
        res = client.models.generate_content(
            model=image_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE"],
                image_config=types.ImageConfig(aspect_ratio="9:16"),
            ),
        )
        for part in getattr(res, "candidates", [None])[0].content.parts:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                img = Image.open(io.BytesIO(inline.data)).convert("RGB")
                img.save(cached_file, format="PNG")
                img.save(out_png, format="PNG")
                return f"gemini_image:{image_model}"
    except Exception as exc:
        if not image_state.get("warned"):
            print(f"[creator] Image generation skipped ({exc}); using upgraded 2D Pillow scenes.")
            image_state["warned"] = True
        image_state["disabled"] = True
    return None


def _draw_layered_background(
    draw: ImageDraw.ImageDraw,
    width: int,
    height: int,
    scene_num: int,
    is_punchline: bool,
    palette: dict[str, str],
) -> None:
    ink = _hex_to_rgb(palette.get("espresso_ink", "#291811"))
    cream = _hex_to_rgb(palette.get("warm_cream", "#FFF7ED"))
    saffron = _hex_to_rgb(palette.get("saffron_gold", "#F59E0B"))
    amber = _hex_to_rgb(palette.get("chai_amber", "#D97706"))
    terracotta = _hex_to_rgb(palette.get("terracotta", "#EA580C"))
    night = _hex_to_rgb(palette.get("night_twist_indigo", "#312E81"))
    sky_teal = _hex_to_rgb(palette.get("sky_teal", "#0EA5E9"))

    # Sky / wall gradient shifts smoothly across story beats
    if is_punchline:
        top_c, bot_c = night, terracotta
    elif scene_num % 3 == 2:
        top_c, bot_c = _blend(sky_teal, cream, 0.55), _blend(saffron, cream, 0.35)
    elif scene_num % 3 == 0:
        top_c, bot_c = _blend(terracotta, cream, 0.62), amber
    else:
        top_c, bot_c = cream, _blend(saffron, cream, 0.25)

    for y in range(0, height, 2):
        c = _blend(top_c, bot_c, y / max(1, height - 1))
        draw.rectangle([0, y, width, y + 2], fill=c)

    # Soft clouds or twist stars
    if is_punchline:
        for i in range(18):
            sx = (i * 197 + 43) % width
            sy = (i * 131 + 210) % 720
            sr = 4 + (i % 3) * 3
            draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(254, 240, 138))
    else:
        for cx_off, cy_off, r in ((190, 420, 72), (255, 405, 58), (850, 470, 68), (920, 455, 52)):
            draw.ellipse([cx_off - r, cy_off - r // 2, cx_off + r, cy_off + r // 2], fill=_blend(cream, top_c, 0.18))

    # Distant colorful Indian market silhouette buildings
    bldg_colors = [
        _blend(amber, cream, 0.42),
        _blend(terracotta, cream, 0.48),
        _blend(sky_teal, cream, 0.52),
    ]
    buildings = [(0, 810, 210), (195, 760, 240), (420, 840, 210), (615, 745, 250), (850, 795, 230)]
    for i, (bx, by, bw) in enumerate(buildings):
        col = _blend(night, bldg_colors[i % 3], 0.45) if is_punchline else bldg_colors[i % 3]
        draw.rectangle([bx, by, bx + bw, 1240], fill=col, outline=ink, width=4)
        for wx in range(bx + 28, bx + bw - 40, 56):
            for wy in range(by + 42, 1140, 82):
                win_c = (254, 240, 138) if (wx + wy + scene_num) % 3 == 0 else _blend(ink, col, 0.65)
                draw.rounded_rectangle([wx, wy, wx + 32, wy + 46], radius=6, fill=win_c, outline=ink, width=2)

    # Festive triangular bunting flags across mid background
    flag_cols = [saffron, terracotta, sky_teal, (16, 185, 129)]
    draw.line([(0, 515), (width, 545)], fill=ink, width=4)
    for i, fx in enumerate(range(15, width, 92)):
        fy = 515 + int(30 * fx / width)
        draw.polygon([(fx, fy), (fx + 74, fy + 2), (fx + 37, fy + 58)], fill=flag_cols[(i + scene_num) % 4], outline=ink)

    # Subtle starburst rays behind hero on hook, re-hook, or punchline
    cx, head_y = width // 2, 745
    if is_punchline or scene_num in (1, 6, 7):
        ray_color = (99, 102, 241) if is_punchline else (254, 243, 199)
        for i in range(12):
            ang = math.radians(i * 30 + scene_num * 9)
            ang2 = math.radians(i * 30 + 13 + scene_num * 9)
            r = 1200
            draw.polygon(
                [
                    (cx, head_y),
                    (cx + int(r * math.cos(ang)), head_y + int(r * math.sin(ang))),
                    (cx + int(r * math.cos(ang2)), head_y + int(r * math.sin(ang2))),
                ],
                fill=ray_color,
            )

    # Striped scalloped chai-stall awning at top
    awning_h = 212
    stripe_w = 120
    for idx, x in enumerate(range(0, width + stripe_w, stripe_w)):
        col = (terracotta if is_punchline else saffron) if idx % 2 == 0 else cream
        draw.rectangle([x, 0, x + stripe_w, awning_h - 32], fill=col, outline=ink, width=4)
        draw.pieslice([x, awning_h - 82, x + stripe_w, awning_h + 18], 0, 180, fill=col, outline=ink, width=4)

    # Warm hanging fairy lights
    draw.arc([-60, awning_h - 10, width + 60, awning_h + 120], 0, 180, fill=ink, width=5)
    for bx in range(90, width, 150):
        by = awning_h + int(55 * math.sin(math.pi * bx / width))
        draw.ellipse([bx - 24, by - 24, bx + 24, by + 24], fill=(254, 249, 195))
        draw.ellipse([bx - 12, by - 12, bx + 12, by + 12], fill=(250, 204, 21), outline=ink, width=3)


def _draw_expression_and_accents(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    expression: str,
    ink: tuple[int, int, int],
    char_id: str,
) -> None:
    expr = expression.lower()
    eye_y = cy - 30
    left_ex, right_ex = cx - 58, cx + 58

    is_angry = "angry" in expr or "mad" in expr or "furious" in expr
    is_shock = any(k in expr for k in ("shock", "gasp", "surpris", "stun"))
    is_smug = any(k in expr for k in ("smug", "smirk", "wink", "clever"))
    is_laugh = any(k in expr for k in ("laugh", "big", "happy", "grin"))
    is_think = any(k in expr for k in ("think", "squint", "curious", "skeptic"))

    # Eyes
    if "wink" in expr:
        draw.arc([left_ex - 26, eye_y - 16, left_ex + 26, eye_y + 20], 180, 360, fill=ink, width=8)
        draw.ellipse([right_ex - 24, eye_y - 24, right_ex + 24, eye_y + 24], fill=(255, 255, 255), outline=ink, width=6)
        draw.ellipse([right_ex - 10, eye_y - 10, right_ex + 10, eye_y + 10], fill=ink)
    elif is_think or is_smug:
        draw.rounded_rectangle([left_ex - 24, eye_y - 12, left_ex + 24, eye_y + 16], radius=9, fill=(255, 255, 255), outline=ink, width=5)
        draw.rounded_rectangle([right_ex - 24, eye_y - 12, right_ex + 24, eye_y + 16], radius=9, fill=(255, 255, 255), outline=ink, width=5)
        offset = 5 if is_smug else -5
        draw.ellipse([left_ex - 7 + offset, eye_y - 6, left_ex + 7 + offset, eye_y + 10], fill=ink)
        draw.ellipse([right_ex - 7 + offset, eye_y - 6, right_ex + 7 + offset, eye_y + 10], fill=ink)
    elif is_shock:
        draw.ellipse([left_ex - 31, eye_y - 35, left_ex + 31, eye_y + 31], fill=(255, 255, 255), outline=ink, width=6)
        draw.ellipse([right_ex - 31, eye_y - 35, right_ex + 31, eye_y + 31], fill=(255, 255, 255), outline=ink, width=6)
        draw.ellipse([left_ex - 8, eye_y - 8, left_ex + 8, eye_y + 8], fill=ink)
        draw.ellipse([right_ex - 8, eye_y - 8, right_ex + 8, eye_y + 8], fill=ink)
    else:
        draw.ellipse([left_ex - 24, eye_y - 24, left_ex + 24, eye_y + 24], fill=(255, 255, 255), outline=ink, width=6)
        draw.ellipse([right_ex - 24, eye_y - 24, right_ex + 24, eye_y + 24], fill=(255, 255, 255), outline=ink, width=6)
        draw.ellipse([left_ex - 10, eye_y - 10, left_ex + 10, eye_y + 10], fill=ink)
        draw.ellipse([right_ex - 10, eye_y - 10, right_ex + 10, eye_y + 10], fill=ink)
        draw.ellipse([left_ex - 14, eye_y - 16, left_ex - 4, eye_y - 6], fill=(255, 255, 255))
        draw.ellipse([right_ex - 14, eye_y - 16, right_ex - 4, eye_y - 6], fill=(255, 255, 255))

    # Eyebrows
    if is_angry:
        draw.line([left_ex - 30, eye_y - 54, left_ex + 26, eye_y - 32], fill=ink, width=10)
        draw.line([right_ex - 26, eye_y - 32, right_ex + 30, eye_y - 54], fill=ink, width=10)
    elif is_shock:
        draw.arc([left_ex - 32, eye_y - 74, left_ex + 32, eye_y - 34], 190, 350, fill=ink, width=9)
        draw.arc([right_ex - 32, eye_y - 74, right_ex + 32, eye_y - 34], 190, 350, fill=ink, width=9)
    elif is_smug or is_think:
        draw.line([left_ex - 28, eye_y - 44, left_ex + 24, eye_y - 32], fill=ink, width=9)
        draw.line([right_ex - 24, eye_y - 48, right_ex + 30, eye_y - 56], fill=ink, width=9)
    else:
        draw.arc([left_ex - 28, eye_y - 56, left_ex + 28, eye_y - 26], 190, 350, fill=ink, width=8)
        draw.arc([right_ex - 28, eye_y - 56, right_ex + 28, eye_y - 26], 190, 350, fill=ink, width=8)

    # Glasses / Tilak
    if char_id == "vikram":
        draw.ellipse([left_ex - 36, eye_y - 36, left_ex + 36, eye_y + 36], outline=(30, 41, 59), width=7)
        draw.ellipse([right_ex - 36, eye_y - 36, right_ex + 36, eye_y + 36], outline=(30, 41, 59), width=7)
        draw.line([left_ex + 36, eye_y, right_ex - 36, eye_y], fill=(30, 41, 59), width=7)
    elif char_id == "seth":
        draw.rounded_rectangle([left_ex - 34, eye_y - 22, left_ex + 34, eye_y + 28], radius=12, outline=ink, width=6)
        draw.rounded_rectangle([right_ex - 34, eye_y - 22, right_ex + 34, eye_y + 28], radius=12, outline=ink, width=6)
        draw.line([left_ex + 34, eye_y + 2, right_ex - 34, eye_y + 2], fill=ink, width=6)
        draw.ellipse([cx - 10, cy - 106, cx + 10, cy - 82], fill=(220, 38, 38), outline=ink, width=2)

    # Nose
    draw.arc([cx - 18, cy - 2, cx + 18, cy + 34], 30, 150, fill=ink, width=6)

    # Mustaches
    if char_id == "raju":
        draw.polygon(
            [(cx, cy + 34), (cx - 48, cy + 56), (cx - 12, cy + 56), (cx, cy + 44), (cx + 12, cy + 56), (cx + 48, cy + 56)],
            fill=ink,
        )
    elif char_id == "seth":
        draw.polygon(
            [(cx, cy + 32), (cx - 68, cy + 48), (cx - 74, cy + 62), (cx - 18, cy + 58), (cx, cy + 44), (cx + 18, cy + 58), (cx + 74, cy + 62), (cx + 68, cy + 48)],
            fill=ink,
        )

    # Mouth
    mouth_y = cy + 72
    if is_shock:
        draw.ellipse([cx - 28, mouth_y - 16, cx + 28, mouth_y + 38], fill=(127, 29, 29), outline=ink, width=6)
        draw.ellipse([cx - 16, mouth_y + 12, cx + 16, mouth_y + 32], fill=(248, 113, 113))
    elif is_angry:
        draw.arc([cx - 38, mouth_y - 4, cx + 38, mouth_y + 38], 195, 345, fill=ink, width=9)
    elif is_laugh and "grin" not in expr:
        draw.chord([cx - 56, mouth_y - 24, cx + 56, mouth_y + 48], 0, 180, fill=(127, 29, 29), outline=ink, width=6)
        draw.rectangle([cx - 42, mouth_y - 10, cx + 42, mouth_y + 6], fill=(255, 255, 255))
    elif is_smug:
        draw.arc([cx - 32, mouth_y - 20, cx + 44, mouth_y + 26], 10, 145, fill=ink, width=8)
    else:
        draw.arc([cx - 42, mouth_y - 26, cx + 42, mouth_y + 28], 10, 170, fill=ink, width=8)

    # Dynamic reaction accents beside the character's head
    accent_font = _load_font(84, bold=True)
    if is_shock:
        draw.text((cx + 215, cy - 155), "!", font=accent_font, fill=(239, 68, 68), anchor="mm", stroke_width=5, stroke_fill=ink)
        draw.ellipse([cx - 195, cy - 115, cx - 168, cy - 72], fill=(56, 189, 248), outline=ink, width=4)
    elif is_think:
        draw.text((cx + 215, cy - 145), "?", font=accent_font, fill=(250, 204, 21), anchor="mm", stroke_width=5, stroke_fill=ink)
    elif is_angry:
        vx, vy = cx + 175, cy - 140
        draw.arc([vx - 26, vy - 26, vx, vy], 270, 360, fill=(220, 38, 38), width=8)
        draw.arc([vx, vy - 26, vx + 26, vy], 180, 270, fill=(220, 38, 38), width=8)
        draw.arc([vx - 26, vy, vx, vy + 26], 0, 90, fill=(220, 38, 38), width=8)
        draw.arc([vx, vy, vx + 26, vy + 26], 90, 180, fill=(220, 38, 38), width=8)
    elif is_smug or is_laugh:
        sx, sy = cx + 210, cy - 135
        draw.polygon([(sx, sy - 34), (sx + 10, sy - 10), (sx + 34, sy), (sx + 10, sy + 10), (sx, sy + 34), (sx - 10, sy + 10), (sx - 34, sy), (sx - 10, sy - 10)], fill=(254, 240, 138), outline=ink)


def _draw_non_chai_background(
    draw: ImageDraw.ImageDraw,
    width: int,
    height: int,
    scene_num: int,
    is_punchline: bool,
    format_mode: str,
    palette: dict[str, str],
) -> None:
    """Render clean 2D format-specific backdrops WITHOUT tea-stall awning or kettle."""
    ink = _hex_to_rgb(palette.get("espresso_ink", "#291811"))
    cream = _hex_to_rgb(palette.get("warm_cream", "#FFF7ED"))
    saffron = _hex_to_rgb(palette.get("saffron_gold", "#F59E0B"))
    terracotta = _hex_to_rgb(palette.get("terracotta", "#EA580C"))
    night = _hex_to_rgb(palette.get("night_twist_indigo", "#312E81"))
    sky_teal = _hex_to_rgb(palette.get("sky_teal", "#0EA5E9"))
    mint = _hex_to_rgb(palette.get("mint_accent", "#10B981"))

    if format_mode == "what_if_scenario":
        # Cosmic/blueprint indigo & teal geometric grid + glowing rings
        for y in range(0, height, 2):
            draw.rectangle([0, y, width, y + 2], fill=_blend((15, 23, 42), (14, 116, 144), y / max(1, height - 1)))
        for gx in range(0, width, 108):
            draw.line([(gx, 0), (gx, height)], fill=(30, 64, 100), width=2)
        for gy in range(0, height, 108):
            draw.line([(0, gy), (width, gy)], fill=(30, 64, 100), width=2)
        cx, cy = width // 2, 740
        for r in (480, 360, 240):
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(56, 189, 248), width=4)
        for i in range(16):
            sx = (i * 193 + scene_num * 37) % width
            sy = (i * 149 + 180) % 680
            draw.ellipse([sx - 4, sy - 4, sx + 4, sy + 4], fill=(254, 240, 138))
        draw.rectangle([0, 0, width, 148], fill=(9, 14, 28))
        draw.text((width // 2, 74), "WHAT IF...?", font=_load_font(48, bold=True), fill=(56, 189, 248), anchor="mm")
    elif format_mode == "micro_documentary":
        # Vintage map / parchment paper theme with sepia border & compass rose
        parch_top, parch_bot = (245, 232, 199), (217, 191, 142)
        sepia = (92, 61, 30)
        for y in range(0, height, 2):
            draw.rectangle([0, y, width, y + 2], fill=_blend(parch_top, parch_bot, y / max(1, height - 1)))
        # Subtle latitude/longitude grid lines
        for gx in range(90, width, 150):
            draw.line([(gx, 140), (gx, 1250)], fill=(180, 150, 105), width=2)
        for gy in range(220, 1250, 150):
            draw.line([(0, gy), (width, gy)], fill=(180, 150, 105), width=2)
        # Compass rose motif upper right
        rx, ry = width - 150, 390
        draw.ellipse([rx - 74, ry - 74, rx + 74, ry + 74], outline=sepia, width=5)
        draw.polygon([(rx, ry - 66), (rx + 16, ry), (rx, ry + 66), (rx - 16, ry)], fill=sepia)
        draw.polygon([(rx - 66, ry), (rx, ry - 16), (rx + 66, ry), (rx, ry + 16)], fill=(180, 83, 9))
        draw.rectangle([28, 28, width - 28, 1226], outline=sepia, width=6)
        draw.rectangle([0, 0, width, 142], fill=sepia)
        draw.text((width // 2, 71), "MICRO DOCUMENTARY", font=_load_font(42, bold=True), fill=parch_top, anchor="mm")
    elif format_mode == "clue_mystery_riddle":
        # Dark-navy spotlight detective theme with magnifying glass & subtle ? clues
        top_c, bot_c = (15, 23, 42), (30, 41, 59)
        for y in range(0, height, 2):
            draw.rectangle([0, y, width, y + 2], fill=_blend(top_c, bot_c, y / max(1, height - 1)))
        draw.polygon([(width // 2 - 120, 0), (width // 2 + 120, 0), (width - 70, 1250), (70, 1250)], fill=(45, 58, 86))
        # Subtle ? marks
        q_font = _load_font(76, bold=True)
        for qx, qy in ((140, 440), (width - 140, 480), (190, 920)):
            draw.text((qx, qy), "?", font=q_font, fill=(71, 85, 105), anchor="mm")
        # Magnifying glass accent
        mx, my = width - 165, 360
        draw.ellipse([mx - 54, my - 54, mx + 54, my + 54], outline=(250, 204, 21), width=10)
        draw.line([(mx + 38, my + 38), (mx + 92, my + 92)], fill=(250, 204, 21), width=12)
        draw.rectangle([0, 0, width, 142], fill=(9, 13, 24))
        draw.text((width // 2, 71), "CLUE  •  MYSTERY  •  RIDDLE", font=_load_font(38, bold=True), fill=(250, 204, 21), anchor="mm")
    elif format_mode == "heartwarming_moment":
        # Warm sunrise coral-peach-amber horizon with radiant morning beams
        for y in range(0, height, 2):
            t = y / max(1, height - 1)
            col = _blend((254, 215, 170), (249, 115, 22), t) if t < 0.55 else _blend((249, 115, 22), (194, 65, 12), (t - 0.55) / 0.45)
            draw.rectangle([0, y, width, y + 2], fill=col)
        # Radiant sun behind hero
        sx, sy = width // 2, 860
        for r in (410, 310, 210):
            draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=_blend((254, 243, 199), (251, 146, 60), r / 520))
        draw.rectangle([0, 0, width, 142], fill=(154, 52, 18))
        draw.text((width // 2, 71), "HEARTWARMING STORY", font=_load_font(40, bold=True), fill=cream, anchor="mm")
    elif format_mode == "everyday_twist_fable":
        # Warm sunlit storybook hills & golden-coral frame
        for y in range(0, height, 2):
            draw.rectangle([0, y, width, y + 2], fill=_blend((254, 249, 195), (253, 186, 116), y / max(1, height - 1)))
        draw.ellipse([-180, 920, width // 2 + 180, 1480], fill=(134, 239, 172), outline=ink, width=4)
        draw.ellipse([width // 2 - 140, 880, width + 220, 1480], fill=(74, 222, 128), outline=ink, width=4)
        draw.rectangle([0, 0, width, 142], fill=(120, 53, 15))
        draw.text((width // 2, 71), "EVERYDAY TWIST FABLE", font=_load_font(40, bold=True), fill=(254, 243, 199), anchor="mm")
    else:
        # Clean generic fallback skyline
        for y in range(0, height, 2):
            draw.rectangle([0, y, width, y + 2], fill=_blend((15, 23, 42), (51, 65, 85), y / max(1, height - 1)))
        draw.rectangle([0, 0, width, 138], fill=(9, 11, 16))
        draw.text((width // 2, 69), "CLIPS OF STORY", font=_load_font(40, bold=True), fill=saffron, anchor="mm")

    # Subtle bottom frame band (keeps safe zone super clean)
    draw.rectangle([0, 1250, width, height], fill=(15, 23, 42), outline=ink, width=6)


def _render_illustrated_fallback_frame(
    beat: SceneBeat,
    total_scenes: int,
    topic: str,
    story_bible: dict[str, Any],
    width: int,
    height: int,
    out_png: Path,
    format_mode: str = "raju_chai_corner",
    episode_number: int | None = None,
    total_episodes: int = 10,
) -> str:
    """Draw a rich 9:16 2D scene card adapted to format_mode (no tea stall on non-chai formats)."""
    palette = story_bible.get("visual_style", {}).get("palette", {})
    ink = _hex_to_rgb(palette.get("espresso_ink", "#291811"))
    cream = _hex_to_rgb(palette.get("warm_cream", "#FFF7ED"))
    terracotta = _hex_to_rgb(palette.get("terracotta", "#EA580C"))
    uses_chai = bool(story_bible.get("formats", {}).get(format_mode, {}).get("uses_chai_props", format_mode == "raju_chai_corner"))

    char_info = next(
        (c for c in story_bible.get("characters", []) if c["id"] == beat.character_id),
        {
            "id": "raju",
            "name": beat.character_name,
            "primary_color": "#F59E0B",
            "secondary_color": "#0EA5E9",
            "skin_tone": "#D99A6C",
        },
    )
    primary = _hex_to_rgb(char_info.get("primary_color", "#F59E0B"))
    secondary = _hex_to_rgb(char_info.get("secondary_color", "#0EA5E9"))
    skin = _hex_to_rgb(char_info.get("skin_tone", "#D99A6C"))

    img = Image.new("RGB", (width, height), cream)
    draw = ImageDraw.Draw(img)
    if uses_chai:
        _draw_layered_background(draw, width, height, beat.scene_number, beat.is_punchline, palette)
    else:
        _draw_non_chai_background(draw, width, height, beat.scene_number, beat.is_punchline, format_mode, palette)

    # Subtle alternating horizontal framing shifts per scene for visual dynamism
    shift_x = ((beat.scene_number % 3) - 1) * 48
    cx = width // 2 + shift_x
    head_y = 748

    # Character torso & outfit
    body_top = head_y + 135
    draw.rounded_rectangle(
        [cx - 210, body_top, cx + 210, body_top + 420],
        radius=120,
        fill=secondary if beat.character_id == "raju" else primary,
        outline=ink,
        width=10,
    )
    if beat.character_id == "raju":
        draw.rounded_rectangle([cx - 135, body_top + 38, cx + 135, body_top + 410], radius=36, fill=primary, outline=ink, width=8)
        if uses_chai:
            draw.rounded_rectangle([cx - 195, body_top - 4, cx - 120, body_top + 190], radius=24, fill=cream, outline=ink, width=7)
    elif beat.character_id == "vikram":
        draw.polygon([(cx - 60, body_top), (cx, body_top + 78), (cx + 60, body_top)], fill=cream, outline=ink)
        draw.line([cx - 140, body_top + 10, cx + 130, body_top + 360], fill=(30, 41, 59), width=26)
    elif beat.character_id == "seth":
        draw.rectangle([cx - 52, body_top + 8, cx + 52, body_top + 390], fill=secondary, outline=ink, width=6)
        for by in range(body_top + 70, body_top + 250, 56):
            draw.ellipse([cx - 8, by - 8, cx + 8, by + 8], fill=ink)

    # Neck, ears, head
    draw.rectangle([cx - 44, head_y + 92, cx + 44, body_top + 28], fill=skin, outline=ink, width=8)
    draw.ellipse([cx - 178, head_y - 34, cx - 118, head_y + 42], fill=skin, outline=ink, width=8)
    draw.ellipse([cx + 118, head_y - 34, cx + 178, head_y + 42], fill=skin, outline=ink, width=8)
    draw.ellipse([cx - 148, head_y - 172, cx + 148, head_y + 136], fill=skin, outline=ink, width=10)

    # Hair silhouette
    hair_col = (31, 22, 19)
    if beat.character_id == "raju":
        draw.chord([cx - 154, head_y - 196, cx + 154, head_y + 10], 175, 365, fill=hair_col, outline=ink, width=8)
        draw.ellipse([cx - 110, head_y - 208, cx + 40, head_y - 122], fill=hair_col)
    elif beat.character_id == "vikram":
        draw.chord([cx - 152, head_y - 192, cx + 152, head_y + 6], 180, 360, fill=hair_col, outline=ink, width=8)
        for sx in (-90, -30, 30, 90):
            draw.polygon([(cx + sx - 32, head_y - 156), (cx + sx, head_y - 232), (cx + sx + 32, head_y - 156)], fill=hair_col)
    else:
        draw.arc([cx - 154, head_y - 148, cx - 96, head_y - 40], 110, 260, fill=hair_col, width=28)
        draw.arc([cx + 96, head_y - 148, cx + 154, head_y - 40], 280, 70, fill=hair_col, width=28)

    _draw_expression_and_accents(draw, cx, head_y, beat.expression, ink, beat.character_id)

    # Tea stall counter & kettle ONLY for raju_chai_corner
    if uses_chai:
        counter_y = 1230
        draw.rectangle([0, counter_y, width, height], fill=(146, 64, 14), outline=ink, width=10)
        draw.rectangle([0, counter_y, width, counter_y + 46], fill=(180, 83, 9), outline=ink, width=8)
        kx, ky = 170, counter_y - 80
        draw.ellipse([kx - 68, ky - 34, kx + 68, ky + 82], fill=(217, 119, 6), outline=ink, width=7)
        draw.arc([kx - 82, ky - 62, kx + 82, ky + 34], 180, 360, fill=ink, width=10)
        draw.polygon([(kx + 58, ky + 10), (kx + 114, ky - 24), (kx + 108, ky + 6), (kx + 64, ky + 44)], fill=(217, 119, 6), outline=ink)
        for off in (0, 24):
            draw.arc([kx + 98 + off, ky - 110 - off, kx + 132 + off, ky - 32 - off], 90, 270, fill=cream, width=6)
        gx, gy = width - 175, counter_y - 102
        draw.polygon([(gx - 42, gy), (gx + 42, gy), (gx + 32, gy + 102), (gx - 32, gy + 102)], fill=(254, 243, 199), outline=ink)
        draw.polygon([(gx - 36, gy + 24), (gx + 36, gy + 24), (gx + 28, gy + 96), (gx - 28, gy + 96)], fill=(180, 83, 9))
        for sx in (-16, 0, 16):
            draw.arc([gx + sx - 12, gy - 72, gx + sx + 12, gy - 12], 90, 270, fill=cream, width=6)

    # Clean dark scrim in safe-zone for crisp .ass captions
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scrim)
    sdraw.rounded_rectangle([44, 1338, width - 44, 1694], radius=36, fill=(15, 10, 8, 182))
    img = Image.alpha_composite(img.convert("RGBA"), scrim).convert("RGB")
    draw = ImageDraw.Draw(img)

    # Top scene pill & expression badge
    badge_font = _load_font(33, bold=True)
    pill_text = f"SCENE {beat.scene_number}/{total_scenes}  •  {beat.character_name.upper()}"
    draw.rounded_rectangle([54, 258, width - 54, 340], radius=41, fill=ink)
    draw.text((width // 2, 299), pill_text, font=badge_font, fill=cream, anchor="mm")

    if beat.is_punchline:
        draw.rounded_rectangle([width // 2 - 205, 364, width // 2 + 205, 428], radius=32, fill=terracotta, outline=ink, width=5)
        draw.text((width // 2, 396), "TWIST PUNCHLINE!", font=badge_font, fill=cream, anchor="mm")
    else:
        expr_label = beat.expression.replace("_", " ").upper()
        draw.rounded_rectangle([width // 2 - 195, 364, width // 2 + 195, 422], radius=29, fill=cream, outline=ink, width=5)
        draw.text((width // 2, 393), expr_label, font=_load_font(27, bold=True), fill=ink, anchor="mm")

    # Top-corner Series Badge (e.g., PART 3/10) when part of a 10-part saga
    if episode_number and episode_number > 0:
        draw.rounded_rectangle([width - 252, 166, width - 38, 232], radius=33, fill=terracotta, outline=cream, width=4)
        draw.text((width - 145, 199), f"PART {episode_number}/{total_episodes}", font=_load_font(28, bold=True), fill=cream, anchor="mm")

    # Footer label reflects the active format universe
    footer_label = story_bible.get("formats", {}).get(format_mode, {}).get("label", "CLIPS OF STORY").upper()
    short_topic = textwrap.shorten(topic, width=32, placeholder="...")
    draw.text((width // 2, 1790), f"{footer_label}  •  {short_topic}", font=_load_font(34, bold=True), fill=(254, 243, 199), anchor="mm")

    img.save(out_png, format="PNG")
    return f"fallback:{format_mode}_v2_1"


def _generate_scene_frame(
    beat: SceneBeat,
    total_scenes: int,
    topic: str,
    story_bible: dict[str, Any],
    width: int,
    height: int,
    out_png: Path,
    image_state: dict[str, Any],
    format_mode: str = "raju_chai_corner",
    episode_number: int | None = None,
    total_episodes: int = 10,
) -> str:
    """Use format-aware Pillow 2D scenes by default; only call Gemini image gen if ENABLE_IMAGE_GEN=true."""
    if not image_state.get("disabled"):
        style = story_bible.get("visual_style", {})
        char_info = next((c for c in story_bible.get("characters", []) if c["id"] == beat.character_id), {})
        prompt = (
            f"Vertical 9:16 illustration, {style.get('medium', 'clean 2D Indian flat-vector cartoon')}. "
            f"Format: {format_mode}. Character: {char_info.get('signature_look', beat.character_name)}. "
            f"Expression: {beat.expression.replace('_', ' ')}. Action: {beat.visual_prompt}. "
            f"ZERO text, ZERO watermarks."
        )
        source = _try_gemini_image(prompt, out_png, image_state)
        if source:
            return source

    return _render_illustrated_fallback_frame(
        beat,
        total_scenes,
        topic,
        story_bible,
        width,
        height,
        out_png,
        format_mode=format_mode,
        episode_number=episode_number,
        total_episodes=total_episodes,
    )


async def _edge_tts_save(text: str, voice: str, rate: str, out_path: Path) -> None:
    import edge_tts

    communicator = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicator.save(str(out_path))


def _synthesize_voiceover(text: str, voice: str, rate: str, out_mp3: Path, ffmpeg_path: str) -> str:
    """Original copyright-safe TTS via edge-tts (3 retries w/ backoff) with pyttsx3 fallback."""
    def _run_edge_tts() -> str:
        asyncio.run(_edge_tts_save(text, voice, rate, out_mp3))
        if not out_mp3.exists() or out_mp3.stat().st_size <= 1_000:
            raise RuntimeError("edge-tts produced an empty or tiny MP3 file.")
        return f"edge-tts:{voice}"

    try:
        return call_with_retry(_run_edge_tts, label=f"edge-tts:{voice}", max_attempts=3, base_delay=1.5)
    except Exception as edge_err:
        print(f"[creator] edge-tts failed after 3 attempts ({edge_err}); attempting pyttsx3 fallback...")

    try:
        import pyttsx3

        wav_path = out_mp3.with_suffix(".wav")
        engine = pyttsx3.init()
        engine.save_to_file(text, str(wav_path))
        engine.runAndWait()
        if wav_path.exists() and wav_path.stat().st_size > 1_000:
            subprocess.run(
                [ffmpeg_path, "-y", "-i", str(wav_path), "-codec:a", "libmp3lame", "-qscale:a", "3", str(out_mp3)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            wav_path.unlink(missing_ok=True)
            return "pyttsx3:system"
    except Exception as tts_err:
        raise RuntimeError(f"Voiceover TTS failed for both edge-tts and pyttsx3: {tts_err}") from tts_err

    raise RuntimeError("Voiceover TTS produced an empty audio file.")


def probe_media_duration(media_path: Path) -> float:
    ffprobe = require_ffprobe()
    if not ffprobe:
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


def _format_ass_time(seconds: float) -> str:
    total_cs = max(0, int(round(seconds * 100)))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _build_ass_captions(
    narration: str,
    duration_sec: float,
    width: int,
    height: int,
    accent_ass: str,
    out_ass: Path,
    max_words_per_chunk: int = 5,
    max_chars_per_line: int = 22,
) -> list[dict[str, Any]]:
    words = narration.split()
    chunks: list[str] = []
    for i in range(0, len(words), max_words_per_chunk):
        chunk = " ".join(words[i : i + max_words_per_chunk])
        chunks.append("\\N".join(textwrap.wrap(chunk, width=max_chars_per_line)))
    if not chunks:
        chunks = [""]

    total_chars = sum(max(1, len(c.replace("\\N", " "))) for c in chunks)
    cursor = 0.0
    cues: list[dict[str, Any]] = []

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,74,&H00FFFFFF,{accent_ass},&H00111829,&H90000000,-1,0,0,0,100,100,0,0,1,6,3,2,72,72,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.rstrip("\n")]
    for idx, text in enumerate(chunks):
        weight = max(1, len(text.replace("\\N", " "))) / total_chars
        seg_dur = duration_sec * weight
        start = cursor
        end = duration_sec if idx == len(chunks) - 1 else min(duration_sec, cursor + seg_dur)
        cursor = end
        cues.append({"start": round(start, 2), "end": round(end, 2), "text": text.replace("\\N", " ")})
        lines.append(f"Dialogue: 0,{_format_ass_time(start)},{_format_ass_time(end)},Default,,0,0,0,,{text}")

    out_ass.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cues


def _render_animated_scene_clip(
    ffmpeg_path: str,
    run_dir: Path,
    frame_png: Path,
    out_mp4: Path,
    duration_sec: float,
    camera_motion: str,
    width: int,
    height: int,
    fps: int = 30,
) -> None:
    frames = max(15, int(round(duration_sec * fps)))
    motion = camera_motion.lower()

    if motion == "punch_zoom":
        z_expr = "if(lte(on,10),1.0+0.020*on,1.20+0.0004*(on-10))"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "zoom_out":
        z_expr = f"if(eq(on,1),1.15,max(1.0,zoom-0.15/{frames}))"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(1-on/{frames})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion == "pan_right":
        z_expr = "1.12"
        x_expr = f"(iw-iw/zoom)*(on/{frames})"
        y_expr = "ih/2-(ih/zoom/2)"
    else:
        z_expr = f"min(1.14,1.0+0.14*on/{frames})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"

    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={width}x{height}:fps={fps},"
        f"setsar=1,format=yuv420p"
    )
    cmd = [
        ffmpeg_path, "-y", "-i", frame_png.name,
        "-vf", vf, "-t", f"{duration_sec:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an", out_mp4.name,
    ]
    proc = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg Ken Burns failed for {frame_png.name}:\n{proc.stderr[-1000:]}")


def _concat_with_xfade_and_mux(
    ffmpeg_path: str,
    run_dir: Path,
    scene_clips: list[tuple[Path, float]],
    audio_path: Path,
    ass_path: Path,
    output_mp4: Path,
    total_duration: float,
    take_number: int,
) -> None:
    """Join scenes with smooth xfade crossfades, add copyright-safe subtle ambient bed + voiceover + .ass captions."""
    inputs: list[str] = []
    for clip, _ in scene_clips:
        inputs.extend(["-i", clip.name])
    audio_idx = len(scene_clips)
    inputs.extend(["-i", audio_path.name])

    # Build xfade chain for video
    if len(scene_clips) == 1:
        v_chain = f"[0:v]ass={ass_path.name}[vout]"
    else:
        parts: list[str] = []
        offset = max(0.2, scene_clips[0][1] - XFADE_DURATION_SEC)
        prev = "[0:v]"
        for i in range(1, len(scene_clips)):
            out_lbl = f"[vx{i}]" if i < len(scene_clips) - 1 else "[vxfade]"
            transition = "fade" if i % 2 == 1 else "smoothleft"
            parts.append(f"{prev}[{i}:v]xfade=transition={transition}:duration={XFADE_DURATION_SEC:.2f}:offset={offset:.2f}{out_lbl}")
            prev = out_lbl
            offset += max(0.2, scene_clips[i][1] - XFADE_DURATION_SEC)
        parts.append(f"[vxfade]ass={ass_path.name}[vout]")
        v_chain = ";".join(parts)

    # Pad voiceover cleanly to total_duration + blend ultra-subtle synthesized pink ambient bed (-36dB, 100% copyright-free)
    a_chain = (
        f"anoisesrc=c=pink:r=44100:d={total_duration:.2f}:a=0.008,lowpass=f=420[amb];"
        f"[{audio_idx}:a]apad=pad_dur={max(0.0, total_duration):.2f},atrim=0:{total_duration:.2f},volume=1.0[vo];"
        f"[vo][amb]amix=inputs=2:duration=first:dropout_transition=2[aout]"
    )

    filter_complex = f"{v_chain};{a_chain}"
    cmd = [
        ffmpeg_path, "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-map", "[aout]",
        "-t", f"{total_duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        output_mp4.name,
    ]
    proc = subprocess.run(cmd, cwd=str(run_dir), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg xfade mux failed for take_{take_number}.mp4:\n{proc.stderr[-1200:]}")


def create_shorts_run(
    topic: str | None = None,
    run_id: str | None = None,
    cfg: ChannelConfig | None = None,
    brief: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate 3 distinct 95-125s 2D animated story takes in output/<run_id>/."""
    cfg = cfg or load_channel_config()
    ffmpeg_path = require_ffmpeg()
    width, height = cfg.parse_resolution()
    visual_mode = get_visual_mode()
    story_bible = load_story_bible()
    caption_rules = story_bible.get("caption_rules", {})
    max_dur = min(MAX_SHORT_DURATION_SEC, float(max(95, cfg.max_duration_sec)))

    actual_run_id = run_id or generate_run_id()
    emit_event("creator", "started", f"Starting v2.0 {visual_mode} run (95-125s target) for {cfg.channel_handle}", run_id=actual_run_id)
    print(f"[creator] Starting run {actual_run_id} [VISUAL_MODE={visual_mode}, ENABLE_IMAGE_GEN={is_image_gen_enabled()}]...")

    pkg = _pick_story_package(cfg, story_bible, topic, brief=brief)
    print(f"[creator] Story topic: {pkg.topic}")

    run_dir = OUTPUT_DIR / actual_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Skip deprecated Imagen calls unless ENABLE_IMAGE_GEN=true
    format_mode = str((brief or {}).get("content_pillar") or (brief or {}).get("format_mode") or "everyday_twist_fable").strip()
    episode_number = int((brief or {}).get("episode_number") or 0) or None
    total_episodes = int((brief or {}).get("total_episodes") or 10)
    image_state: dict[str, Any] = {"disabled": not is_image_gen_enabled(), "warned": False}
    takes_meta: list[dict[str, Any]] = []

    for idx, take in enumerate(pkg.takes):
        profile = VOICE_PROFILES[idx % len(VOICE_PROFILES)]
        take_num = take.take_number
        mp3_path = run_dir / f"_audio_{take_num}.mp3"
        ass_path = run_dir / f"_captions_{take_num}.ass"
        out_mp4 = run_dir / f"take_{take_num}.mp4"

        print(f"[creator] Rendering v2.0 take_{take_num}.mp4 ({take.style}, {len(take.scenes)} scenes)...")
        tts_source = _synthesize_voiceover(
            text=take.narration,
            voice=profile["voice"],
            rate=profile["rate"],
            out_mp3=mp3_path,
            ffmpeg_path=ffmpeg_path,
        )

        audio_dur = probe_media_duration(mp3_path)
        if audio_dur <= 1.0:
            audio_dur = max(MIN_SHORT_DURATION_SEC, len(take.narration.split()) / 2.4)

        # Minimum duration guard: always keep final MP4 >= 90s and <= 180s
        if audio_dur < MIN_SHORT_DURATION_SEC:
            print(f"[creator] Duration guard: audio is {audio_dur:.1f}s (< 90s); padding natural beat pacing to 92.0s.")
            duration = 92.0
        else:
            duration = min(max_dur, audio_dur + 0.6)

        total_words = sum(max(1, len(s.voiceover.split())) for s in take.scenes)
        xfade_overlap_total = XFADE_DURATION_SEC * max(0, len(take.scenes) - 1)
        target_raw_sum = duration + xfade_overlap_total

        scene_clips: list[tuple[Path, float]] = []
        frame_sources: list[str] = []
        temp_files: list[Path] = [mp3_path, ass_path]

        for s_idx, beat in enumerate(take.scenes):
            beat_weight = max(1, len(beat.voiceover.split())) / total_words
            beat_dur = max(2.5, target_raw_sum * beat_weight)
            frame_png = run_dir / f"_frame_{take_num}_{s_idx + 1}.png"
            scene_mp4 = run_dir / f"_scene_{take_num}_{s_idx + 1}.mp4"
            temp_files.extend([frame_png, scene_mp4])

            src = _generate_scene_frame(
                beat=beat, total_scenes=len(take.scenes), topic=pkg.topic,
                story_bible=story_bible, width=width, height=height,
                out_png=frame_png, image_state=image_state, format_mode=format_mode,
                episode_number=episode_number, total_episodes=total_episodes,
            )
            frame_sources.append(src)

            _render_animated_scene_clip(
                ffmpeg_path=ffmpeg_path, run_dir=run_dir, frame_png=frame_png,
                out_mp4=scene_mp4, duration_sec=beat_dur, camera_motion=beat.camera_motion,
                width=width, height=height,
            )
            scene_clips.append((scene_mp4, beat_dur))

        cues = _build_ass_captions(
            narration=take.narration,
            duration_sec=min(duration, max(audio_dur, duration * 0.96)),
            width=width, height=height,
            accent_ass=profile["accent_ass"],
            out_ass=ass_path,
            max_words_per_chunk=int(caption_rules.get("max_words_per_chunk", 5)),
            max_chars_per_line=int(caption_rules.get("max_chars_per_line", 22)),
        )

        _concat_with_xfade_and_mux(
            ffmpeg_path=ffmpeg_path, run_dir=run_dir, scene_clips=scene_clips,
            audio_path=mp3_path, ass_path=ass_path, output_mp4=out_mp4,
            total_duration=duration, take_number=take_num,
        )

        for tf in temp_files:
            tf.unlink(missing_ok=True)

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
                "audio_duration_sec": round(audio_dur, 2),
                "duration_sec": round(duration, 2),
                "word_count": len(take.narration.split()),
                "caption_cues": len(cues),
                "tts_source": tts_source,
                "audio_safety": "copyright_safe_tts_and_synthesized_ambience",
                "media_source": ", ".join(sorted(set(frame_sources))),
                "visual_mode": visual_mode,
                "file_size_bytes": out_mp4.stat().st_size,
            }
        )

    run_meta = {
        "run_id": actual_run_id,
        "channel_name": cfg.channel_name,
        "channel_handle": cfg.channel_handle,
        "channel_id": cfg.channel_id,
        "aspect_ratio": cfg.aspect_ratio,
        "visual_mode": visual_mode,
        "format_mode": format_mode,
        "content_pillar": format_mode,
        "pillar": format_mode,
        "arc_id": (brief or {}).get("arc_id"),
        "arc_title": (brief or {}).get("arc_title"),
        "episode_number": episode_number,
        "total_episodes": total_episodes if episode_number else None,
        "recap_summary": (brief or {}).get("recap_summary"),
        "open_loops": (brief or {}).get("open_loops", []),
        "audience_profile": cfg.audience_profile,
        "story_bible_version": story_bible.get("bible_version", "1.0"),
        "topic": pkg.topic,
        "angle": pkg.angle,
        "trend_angle": (brief or {}).get("trend_angle", "new_trend_format"),
        "created_at": utc_now_iso(),
        "model": get_gemini_model(),
        "status": "generated",
        "takes": takes_meta,
    }
    (run_dir / "run_meta.json").write_text(json.dumps(run_meta, indent=2), encoding="utf-8")
    emit_event("creator", "completed", f"Generated {len(takes_meta)} v2.0 animated takes for '{pkg.topic}'", run_id=actual_run_id)
    print(f"[creator] Done! Generated {len(takes_meta)} animated takes in {run_dir}")
    return run_meta


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate 3 95-125s 2D animated YouTube Shorts takes.")
    parser.add_argument("--topic", type=str, default=None)
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()
    create_shorts_run(topic=args.topic, run_id=args.run_id)
