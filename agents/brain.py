"""Brain Agent v5.0: Human-Style Two-Stage Brain + 10-Part Sagas + Dynamic Cast Generator.

- Keeps `Raju`, `Vikram`, and `Seth` STRICTLY for the `raju_chai_corner` pillar (10% weight).
- For the 5 non-chai pillars (`everyday_twist_fable`, `what_if_scenario`, `micro_documentary`,
  `clue_mystery_riddle`, `heartwarming_moment`), generates a brand-new diverse cast of 3-6
  characters per 10-part arc and stores them inside `output/story_arcs.json` (`active_arc.characters`).
- Mid-Arc Cast Expansion: for Episodes 2-10, introduces 1 new guest/twist character every
  2-3 episodes so the cast grows and stays fresh.
"""

from __future__ import annotations

from agents.storage import write_json
from agents.coordination import run_studio_task

import json
import os
import random
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import datetime, timezone
from typing import Any, Literal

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
    FORBIDDEN_MOTIFS,
    is_forbidden_motif,
    load_series_bible,
    load_story_arcs,
    load_story_bible,
    save_series_bible,
    save_story_arcs,
    strip_json_fences,
    utc_now_iso,
)
from agents.telemetry import emit_event
from src.providers.llm_router import generate_json_text

DEFAULT_PILLARS = [
    ("everyday_twist_fable", 0.20),
    ("what_if_scenario", 0.20),
    ("micro_documentary", 0.20),
    ("clue_mystery_riddle", 0.15),
    ("heartwarming_moment", 0.15),
    ("raju_chai_corner", 0.10),
]

TOTAL_ARC_EPISODES = 10


def _routed_json_text(prompt: str, model: str | None = None) -> str:
    """Use the shared provider router while preserving Brain's JSON-text contract."""
    if model:
        return generate_json_text(prompt, gemini_call=lambda text, **_: gemini_generate_content(text, model=model))
    return generate_json_text(prompt, gemini_call=gemini_generate_content)
RESERVED_CHAI_NAMES = {"raju", "vikram", "seth", "chaiwala raju", "smart customer vikram", "shopkeeper seth"}

ALLOWED_AGE_GROUPS = ("kid", "young_adult", "adult", "elder")
ALLOWED_GENDERS = ("male", "female", "neutral")
ALLOWED_HAIR_STYLES = ("short_wavy", "spiky", "bun", "ponytail", "bob", "curly", "bald_sides", "neat_part")
ALLOWED_ACCESSORIES = ("none", "glasses", "hat", "scarf", "badge", "apron")

SKIN_TONE_POOL = ["#F1C27D", "#E0AC69", "#D99A6C", "#C68642", "#A96E44", "#8D5524"]
OUTFIT_COLOR_POOL = ["#2563EB", "#0D9488", "#E11D48", "#7C3AED", "#D97706", "#059669", "#EA580C", "#4F46E5"]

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
        "Three curious investigators follow clever clues left behind by a playful retired watchmaker.",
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

# Pre-curated diverse non-chai fallback casts (ZERO Raju/Vikram/Seth!)
FALLBACK_CASTS_BY_PILLAR: dict[str, list[dict[str, Any]]] = {
    "everyday_twist_fable": [
        {"name": "Ananya", "role": "curious student", "gender": "female", "age_group": "kid", "outfit_color": "#0D9488", "skin_tone": "#E0AC69", "hair_style": "ponytail", "accessory": "scarf", "personality": "observant"},
        {"name": "Dev", "role": "baker neighbor", "gender": "male", "age_group": "adult", "outfit_color": "#D97706", "skin_tone": "#C68642", "hair_style": "neat_part", "accessory": "apron", "personality": "warm"},
        {"name": "Kamla Dadi", "role": "wise grandmother", "gender": "female", "age_group": "elder", "outfit_color": "#7C3AED", "skin_tone": "#D99A6C", "hair_style": "bun", "accessory": "glasses", "personality": "gentle"},
        {"name": "Kabir", "role": "energetic friend", "gender": "male", "age_group": "young_adult", "outfit_color": "#2563EB", "skin_tone": "#A96E44", "hair_style": "spiky", "accessory": "none", "personality": "playful"},
    ],
    "what_if_scenario": [
        {"name": "Aarav", "role": "young inventor", "gender": "male", "age_group": "young_adult", "outfit_color": "#4F46E5", "skin_tone": "#D99A6C", "hair_style": "curly", "accessory": "glasses", "personality": "curious"},
        {"name": "Meera", "role": "science teacher", "gender": "female", "age_group": "adult", "outfit_color": "#059669", "skin_tone": "#E0AC69", "hair_style": "bob", "accessory": "badge", "personality": "sharp"},
        {"name": "Pihu", "role": "time-watcher kid", "gender": "female", "age_group": "kid", "outfit_color": "#E11D48", "skin_tone": "#F1C27D", "hair_style": "ponytail", "accessory": "hat", "personality": "excitable"},
        {"name": "Narrator", "role": "story narrator", "gender": "male", "age_group": "adult", "outfit_color": "#0D9488", "skin_tone": "#C68642", "hair_style": "short_wavy", "accessory": "none", "personality": "calm"},
    ],
    "micro_documentary": [
        {"name": "Narrator", "role": "documentary host", "gender": "male", "age_group": "adult", "outfit_color": "#D97706", "skin_tone": "#C68642", "hair_style": "neat_part", "accessory": "glasses", "personality": "engaging"},
        {"name": "Tara", "role": "history student", "gender": "female", "age_group": "young_adult", "outfit_color": "#0D9488", "skin_tone": "#E0AC69", "hair_style": "bob", "accessory": "scarf", "personality": "inquisitive"},
        {"name": "Professor Rao", "role": "archive elder", "gender": "male", "age_group": "elder", "outfit_color": "#4F46E5", "skin_tone": "#A96E44", "hair_style": "bald_sides", "accessory": "glasses", "personality": "authoritative"},
        {"name": "Rohan", "role": "workshop apprentice", "gender": "male", "age_group": "kid", "outfit_color": "#EA580C", "skin_tone": "#D99A6C", "hair_style": "spiky", "accessory": "apron", "personality": "eager"},
    ],
    "clue_mystery_riddle": [
        {"name": "Inspector Maya", "role": "junior detective", "gender": "female", "age_group": "young_adult", "outfit_color": "#2563EB", "skin_tone": "#E0AC69", "hair_style": "ponytail", "accessory": "badge", "personality": "clever"},
        {"name": "Chintu", "role": "eagle-eyed kid", "gender": "male", "age_group": "kid", "outfit_color": "#059669", "skin_tone": "#D99A6C", "hair_style": "spiky", "accessory": "hat", "personality": "bold"},
        {"name": "Mr. Khanna", "role": "strict watchmaker", "gender": "male", "age_group": "elder", "outfit_color": "#7C3AED", "skin_tone": "#C68642", "hair_style": "bald_sides", "accessory": "glasses", "personality": "stern"},
        {"name": "Neha", "role": "station librarian", "gender": "female", "age_group": "adult", "outfit_color": "#E11D48", "skin_tone": "#F1C27D", "hair_style": "bun", "accessory": "scarf", "personality": "calm"},
    ],
    "heartwarming_moment": [
        {"name": "Dada Ji", "role": "retired teacher", "gender": "male", "age_group": "elder", "outfit_color": "#D97706", "skin_tone": "#C68642", "hair_style": "bald_sides", "accessory": "glasses", "personality": "kind"},
        {"name": "Zoya", "role": "young booklover", "gender": "female", "age_group": "kid", "outfit_color": "#E11D48", "skin_tone": "#D99A6C", "hair_style": "curly", "accessory": "scarf", "personality": "bright"},
        {"name": "Arjun", "role": "bus conductor", "gender": "male", "age_group": "adult", "outfit_color": "#0D9488", "skin_tone": "#A96E44", "hair_style": "short_wavy", "accessory": "badge", "personality": "helpful"},
        {"name": "Simran", "role": "music student", "gender": "female", "age_group": "young_adult", "outfit_color": "#4F46E5", "skin_tone": "#E0AC69", "hair_style": "bob", "accessory": "none", "personality": "warm"},
    ],
}

FALLBACK_GUEST_POOL: list[dict[str, Any]] = [
    {"name": "Farhan", "role": "travelling postman", "gender": "male", "age_group": "young_adult", "outfit_color": "#EA580C", "skin_tone": "#C68642", "hair_style": "short_wavy", "accessory": "hat", "personality": "mysterious"},
    {"name": "Savitri", "role": "flower seller", "gender": "female", "age_group": "adult", "outfit_color": "#059669", "skin_tone": "#A96E44", "hair_style": "bun", "accessory": "scarf", "personality": "observant"},
    {"name": "Bittu", "role": "bicycle courier kid", "gender": "male", "age_group": "kid", "outfit_color": "#2563EB", "skin_tone": "#E0AC69", "hair_style": "spiky", "accessory": "hat", "personality": "energetic"},
    {"name": "Dr. Kavita", "role": "stern rival scientist", "gender": "female", "age_group": "adult", "outfit_color": "#7C3AED", "skin_tone": "#D99A6C", "hair_style": "bob", "accessory": "glasses", "personality": "strict"},
    {"name": "Raghuveer", "role": "retired station master", "gender": "male", "age_group": "elder", "outfit_color": "#4F46E5", "skin_tone": "#8D5524", "hair_style": "neat_part", "accessory": "badge", "personality": "stern"},
    {"name": "Diya", "role": "clever photographer", "gender": "female", "age_group": "young_adult", "outfit_color": "#E11D48", "skin_tone": "#F1C27D", "hair_style": "ponytail", "accessory": "scarf", "personality": "witty"},
]


class VoiceProfile(BaseModel):
    voice: str = "hi-IN-MadhurNeural"
    rate: str = "+2%"
    pitch: str = "+0Hz"


class CastCharacter(BaseModel):
    id: str = ""
    name: str
    role: str
    gender: Literal["male", "female", "neutral"] = "male"
    age_group: Literal["kid", "young_adult", "adult", "elder"] = "adult"
    outfit_color: str = "#2563EB"
    skin_tone: str = "#D99A6C"
    hair_style: str = "short_wavy"
    accessory: Literal["none", "glasses", "hat", "scarf", "badge", "apron"] = "none"
    personality: str = "friendly"
    voice_profile: VoiceProfile = Field(default_factory=VoiceProfile)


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
    # Dynamic Cast (v5.0)
    cast_characters: list[dict[str, Any]] = Field(default_factory=list)
    new_guest_character: dict[str, Any] | None = None
    # Upgraded 3-Stage Brain + Series Bible + 60s Episode Blueprint
    seeds_mined: list[str] = Field(default_factory=list)
    stress_scores: dict[str, int] = Field(default_factory=dict)
    series_bible_locked: bool = False
    narrator_voice: dict[str, str] = Field(default_factory=lambda: {"voice": "hi-IN-MadhurNeural", "rate": "+2%", "pitch": "+0Hz"})
    episode_blueprint: list[dict[str, Any]] = Field(default_factory=list)
    # Length & pacing (target 55-60s, 6-8 beats)
    target_duration_sec: int = 58
    target_scene_count: int = 7
    target_word_count: int = 150
    preferred_style: str = "proven_format"
    featured_characters: list[str] = Field(default_factory=list)
    avoid_topics: list[str] = Field(default_factory=list)
    avoid_formats: list[str] = Field(default_factory=list)
    retired_hooks: list[str] = Field(default_factory=list)
    lessons_applied: list[str] = Field(default_factory=list)
    take_directives: dict[str, str] = Field(default_factory=dict)
    generated_at: str = Field(default_factory=utc_now_iso)


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "character"


def _is_chai_reserved_name(name: str) -> bool:
    low = name.strip().lower()
    if low in RESERVED_CHAI_NAMES:
        return True
    return any(tok in low.split() for tok in ("raju", "vikram", "seth"))


def assign_voice_profile(
    gender: str,
    age_group: str,
    role: str = "",
    personality: str = "",
    index_offset: int = 0,
) -> VoiceProfile:
    """Assign expressive Hindi neural edge-tts voice + rate + pitch preset."""
    g = gender.lower()
    age = age_group.lower()
    meta = f"{role} {personality}".lower()

    if "narrator" in meta or "host" in meta:
        return VoiceProfile(voice="hi-IN-MadhurNeural", rate="+2%", pitch="+0Hz")
    if age == "kid":
        voice = "hi-IN-SwaraNeural" if g == "female" else "hi-IN-MadhurNeural"
        return VoiceProfile(voice=voice, rate="+10%", pitch="+12Hz")
    if age == "elder" or any(k in meta for k in ("boss", "stern", "strict", "rival", "watchmaker", "principal", "master")):
        if g == "female":
            return VoiceProfile(voice="hi-IN-SwaraNeural", rate="-8%", pitch="-10Hz")
        return VoiceProfile(voice="hi-IN-MadhurNeural", rate="-8%", pitch="-12Hz")
    if age == "young_adult" or "energetic" in meta or "friend" in meta or "playful" in meta:
        voice = "hi-IN-SwaraNeural" if g == "female" else "hi-IN-MadhurNeural"
        rate_val = 8 + (index_offset % 3)
        pitch_val = 6 + (index_offset % 4)
        return VoiceProfile(voice=voice, rate=f"+{rate_val}%", pitch=f"+{pitch_val}Hz")
    if g == "female":
        return VoiceProfile(voice="hi-IN-SwaraNeural", rate="+4%", pitch="+2Hz")
    return VoiceProfile(voice="hi-IN-MadhurNeural", rate=f"+{3 + (index_offset % 3)}%", pitch=f"{-2 + (index_offset % 3):+d}Hz")


def _normalize_character(raw: dict[str, Any], idx: int = 0) -> CastCharacter:
    name = str(raw.get("name") or f"Character {idx + 1}").strip()
    role = str(raw.get("role") or "story character").strip()
    gender_raw = str(raw.get("gender") or "male").strip().lower()
    gender: Literal["male", "female", "neutral"] = (
        gender_raw if gender_raw in ALLOWED_GENDERS else "male"  # type: ignore[assignment]
    )
    age_raw = str(raw.get("age_group") or "adult").strip().lower()
    age_group: Literal["kid", "young_adult", "adult", "elder"] = (
        age_raw if age_raw in ALLOWED_AGE_GROUPS else "adult"  # type: ignore[assignment]
    )
    hair_raw = str(raw.get("hair_style") or "").strip().lower()
    hair_style = hair_raw if hair_raw in ALLOWED_HAIR_STYLES else ALLOWED_HAIR_STYLES[idx % len(ALLOWED_HAIR_STYLES)]
    acc_raw = str(raw.get("accessory") or "none").strip().lower()
    accessory: Literal["none", "glasses", "hat", "scarf", "badge", "apron"] = (
        acc_raw if acc_raw in ALLOWED_ACCESSORIES else "none"  # type: ignore[assignment]
    )
    outfit = str(raw.get("outfit_color") or OUTFIT_COLOR_POOL[idx % len(OUTFIT_COLOR_POOL)]).strip()
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", outfit):
        outfit = OUTFIT_COLOR_POOL[idx % len(OUTFIT_COLOR_POOL)]
    skin = str(raw.get("skin_tone") or SKIN_TONE_POOL[idx % len(SKIN_TONE_POOL)]).strip()
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", skin):
        skin = SKIN_TONE_POOL[idx % len(SKIN_TONE_POOL)]
    personality = str(raw.get("personality") or "friendly").strip()

    vp_raw = raw.get("voice_profile")
    if isinstance(vp_raw, dict) and vp_raw.get("voice") in {"hi-IN-MadhurNeural", "hi-IN-SwaraNeural"}:
        vp = VoiceProfile(
            voice=str(vp_raw["voice"]),
            rate=str(vp_raw.get("rate") or "+2%"),
            pitch=str(vp_raw.get("pitch") or "+0Hz"),
        )
    else:
        vp = assign_voice_profile(gender, age_group, role=role, personality=personality, index_offset=idx)

    return CastCharacter(
        id=_slugify(str(raw.get("id") or name)),
        name=name,
        role=role,
        gender=gender,
        age_group=age_group,
        outfit_color=outfit,
        skin_tone=skin,
        hair_style=hair_style,
        accessory=accessory,
        personality=personality,
        voice_profile=vp,
    )


def get_chai_pillar_cast() -> list[dict[str, Any]]:
    """Return Raju, Vikram, and Seth strictly for `raju_chai_corner`."""
    return [
        CastCharacter(
            id="raju",
            name="Chaiwala Raju",
            role="quick-witted tea vendor",
            gender="male",
            age_group="young_adult",
            outfit_color="#F59E0B",
            skin_tone="#D99A6C",
            hair_style="short_wavy",
            accessory="apron",
            personality="energetic witty",
            voice_profile=VoiceProfile(voice="hi-IN-MadhurNeural", rate="+8%", pitch="+6Hz"),
        ).model_dump(),
        CastCharacter(
            id="vikram",
            name="Smart Customer Vikram",
            role="clever young regular",
            gender="male",
            age_group="young_adult",
            outfit_color="#10B981",
            skin_tone="#E0AC69",
            hair_style="spiky",
            accessory="glasses",
            personality="clever",
            voice_profile=VoiceProfile(voice="hi-IN-MadhurNeural", rate="+6%", pitch="+2Hz"),
        ).model_dump(),
        CastCharacter(
            id="seth",
            name="Shopkeeper Seth",
            role="stern neighboring shop boss",
            gender="male",
            age_group="elder",
            outfit_color="#EA580C",
            skin_tone="#C68642",
            hair_style="bald_sides",
            accessory="glasses",
            personality="stern dramatic",
            voice_profile=VoiceProfile(voice="hi-IN-MadhurNeural", rate="-8%", pitch="-12Hz"),
        ).model_dump(),
    ]


def _has_llm_enabled() -> bool:
    """Return True if GEMINI_API_KEY or FREELLMAPI_API_KEY + FREELLMAPI_BASE_URL are set."""
    if os.getenv("GEMINI_API_KEY", "").strip():
        return True
    if os.getenv("FREELLMAPI_API_KEY", "").strip() and os.getenv("FREELLMAPI_BASE_URL", "").strip():
        return True
    return False


def _compact_memory_recap(active_arc: dict[str, Any] | None) -> str:
    """Return a compact bullet summary of past episodes, open loops, and character states, capped in length."""
    if not active_arc:
        return "No prior arc context (Brand new 10-part saga launching)."

    title = str(active_arc.get("title") or "Untitled Saga")
    premise = str(active_arc.get("premise") or "")
    ep_num = int(active_arc.get("episode_number", 0))
    total_ep = int(active_arc.get("total_episodes", TOTAL_ARC_EPISODES))
    open_loops = [str(x).strip() for x in (active_arc.get("open_loops") or []) if str(x).strip()][:3]
    recap = str(active_arc.get("recap_summary") or premise).strip()
    cast_states: list[str] = []
    for character in active_arc.get("characters") or []:
        if not isinstance(character, dict) or not character.get("name"):
            continue
        name = str(character["name"]).strip()
        state_keys = ("state", "status", "mood", "goal", "location")
        state = next(
            (str(character[key]).strip() for key in state_keys if character.get(key) and str(character[key]).strip()),
            str(character.get("personality") or "").strip(),
        )
        cast_states.append(f"{name}={state}" if state else name)

    lines = [
        f"- Saga: {title} (Ep {ep_num}/{total_ep})",
        f"- Premise: {premise[:120]}",
        f"- Last Recap: {recap[:160]}",
        f"- Open Loops: {'; '.join(open_loops) if open_loops else 'None'}",
        f"- Characters: {', '.join(cast_states[:5]) if cast_states else 'Standard'}",
    ]
    summary = "\n".join(lines)
    if len(summary) > 600:
        summary = summary[:597] + "..."
    return summary


def _writer_critic_refinement(initial_prompt: str, model: str, critic_timeout_seconds: int = 20) -> str:
    """Run a Writer -> Critic pass, falling back quickly to the writer draft."""
    try:
        writer_prompt = initial_prompt + "\n\n[INSTRUCTION]: Produce a first creative draft."
        draft_raw = _routed_json_text(writer_prompt, model)
        if not draft_raw or not draft_raw.strip():
            return _routed_json_text(initial_prompt, model)

        critic_prompt = f"""You are a strict Executive Producer & Creative Critic. Review the draft JSON below against family-safe Indian YouTube Shorts standards (engaging, fast-paced, high retention through 60 seconds, clean formatting).
If any improvements are needed in engagement, hooks, or clarity, refine it. Return ONLY valid JSON matching the exact requested schema.

DRAFT TO CRITIQUE AND REFINE:
{draft_raw}"""
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(_routed_json_text, critic_prompt, model)
            refined_raw = future.result(timeout=critic_timeout_seconds)
        except FuturesTimeoutError:
            print("[brain] Writer-Critic second pass timed out -> using writer draft.")
            return draft_raw
        except Exception as exc:
            print(f"[brain] Writer-Critic second pass fallback ({exc}) -> using writer draft.")
            return draft_raw
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        if refined_raw and refined_raw.strip():
            try:
                json.loads(strip_json_fences(refined_raw))
                return refined_raw
            except Exception as exc:
                print(f"[brain] Writer-Critic output invalid ({exc}) -> using writer draft.")
        return draft_raw
    except Exception as exc:
        print(f"[brain] Writer pass fallback ({exc})")
        return _routed_json_text(initial_prompt, model)


def build_dynamic_cast(
    pillar: str,
    arc_title: str,
    arc_premise: str,
    use_gemini: bool = True,
) -> list[dict[str, Any]]:
    """Return Raju/Vikram/Seth for `raju_chai_corner`, else generate 3-6 brand-new characters."""
    if pillar == "raju_chai_corner":
        return get_chai_pillar_cast()

    if use_gemini and _has_llm_enabled():
        prompt = f"""Create a BRAND-NEW diverse cast of 4 original cartoon characters (range 3-6) for a family-safe 10-part Indian story saga.
Pillar: `{pillar}`
Series Title: "{arc_title}"
Premise: "{arc_premise}"

STRICT RULES:
- NEVER use the names Raju, Vikram, or Seth (those belong strictly to a different series).
- Vary ages (`kid`, `young_adult`, `adult`, `elder`), genders (`male`, `female`), roles, outfits, skin tones, hair styles, and accessories!
- Include varied roles (e.g., detective, student, grandmother, inventor, shopkeeper, kid, rival, narrator).
- Allowed `hair_style`: {', '.join(ALLOWED_HAIR_STYLES)}
- Allowed `accessory`: {', '.join(ALLOWED_ACCESSORIES)}
- `outfit_color` and `skin_tone` must be 6-digit hex colors.

Return ONLY valid JSON:
{{
  "characters": [
    {{
      "name": "Maya",
      "role": "junior detective",
      "gender": "female",
      "age_group": "young_adult",
      "outfit_color": "#2563EB",
      "skin_tone": "#E0AC69",
      "hair_style": "ponytail",
      "accessory": "badge",
      "personality": "clever"
    }}
  ]
}}"""
        try:
            raw = _routed_json_text(prompt, get_gemini_model())
            parsed = json.loads(strip_json_fences(raw))
            clean_chars: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for idx, item in enumerate(parsed.get("characters", [])[:6]):
                name = str(item.get("name") or "")
                if not name or _is_chai_reserved_name(name):
                    continue
                norm = _normalize_character(item, idx=idx)
                if norm.id in seen_ids:
                    continue
                seen_ids.add(norm.id)
                clean_chars.append(norm.model_dump())
            if len(clean_chars) >= 3:
                return clean_chars
        except Exception as exc:
            print(f"[brain] Dynamic cast Gemini fallback ({exc})")

    # Deterministic pillar-matched diverse fallback cast (ZERO Raju/Vikram/Seth)
    raw_fb = FALLBACK_CASTS_BY_PILLAR.get(pillar, FALLBACK_CASTS_BY_PILLAR["everyday_twist_fable"])
    return [_normalize_character(c, idx=i).model_dump() for i, c in enumerate(raw_fb)]


def _maybe_expand_arc_cast(
    active_arc: dict[str, Any],
    next_ep: int,
    use_gemini: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Mid-arc cast expansion: introduce 1 new guest/twist character every 2-3 episodes (max 6)."""
    pillar = str(active_arc.get("pillar") or "everyday_twist_fable")
    existing = list(active_arc.get("characters") or [])

    # Normalize legacy string-only lists if migrating from v2.2
    if existing and isinstance(existing[0], str):
        existing = get_chai_pillar_cast() if pillar == "raju_chai_corner" else build_dynamic_cast(
            pillar, active_arc.get("title", ""), active_arc.get("premise", ""), use_gemini=use_gemini
        )
        active_arc["characters"] = existing

    # Never expand chai trio into other characters automatically, and cap at 6
    if pillar == "raju_chai_corner" or next_ep < 2 or len(existing) >= 6:
        return existing, None

    # Trigger every 2-3 episodes (Ep 3, 5, 7, 9 or Ep 2 if cast <= 3)
    should_expand = (next_ep in (3, 5, 7, 9)) or (next_ep == 2 and len(existing) <= 3)
    if not should_expand:
        return existing, None

    existing_names = {str(c.get("name", "")).lower() for c in existing if isinstance(c, dict)}
    existing_ids = {str(c.get("id", "")).lower() for c in existing if isinstance(c, dict)}
    guest: dict[str, Any] | None = None

    if use_gemini and _has_llm_enabled():
        prompt = f"""Introduce 1 brand-new guest/twist cartoon character for Episode {next_ep} of "{active_arc.get('title')}" ({pillar}).
Existing cast names (do NOT repeat, and NEVER use Raju, Vikram, or Seth): {sorted(existing_names)}.
Allowed `hair_style`: {', '.join(ALLOWED_HAIR_STYLES)}
Allowed `accessory`: {', '.join(ALLOWED_ACCESSORIES)}

Return ONLY valid JSON:
{{
  "name": "Unique name",
  "role": "twist role",
  "gender": "male or female",
  "age_group": "kid|young_adult|adult|elder",
  "outfit_color": "#hex",
  "skin_tone": "#hex",
  "hair_style": "one allowed style",
  "accessory": "one allowed accessory",
  "personality": "1 word"
}}"""
        try:
            raw = _routed_json_text(prompt, get_gemini_model())
            cand = json.loads(strip_json_fences(raw))
            if cand.get("name") and not _is_chai_reserved_name(cand["name"]):
                norm = _normalize_character(cand, idx=len(existing))
                if norm.id not in existing_ids and norm.name.lower() not in existing_names:
                    guest = norm.model_dump()
        except Exception:
            guest = None

    if not guest:
        for raw_g in FALLBACK_GUEST_POOL:
            norm = _normalize_character(raw_g, idx=len(existing))
            if norm.id not in existing_ids and norm.name.lower() not in existing_names:
                guest = norm.model_dump()
                break

    if guest:
        existing.append(guest)
        active_arc["characters"] = existing
        print(f"[brain] Mid-arc cast expansion (Ep {next_ep}): added guest '{guest['name']}' ({guest['role']})")
    return existing, guest


PILLAR_THEME_LOCKS: dict[str, dict[str, Any]] = {
    "what_if_scenario": {
        "palette": {"bg_top": "#0F172A", "bg_bot": "#0E7490", "accent": "#22D3EE", "ink": "#111827", "text": "#F8FAFC"},
        "ui_theme": "blueprint_cosmic",
        "caption_highlight": "#22D3EE",
        "default_weather": "wind",
    },
    "micro_documentary": {
        "palette": {"bg_top": "#F5E8C7", "bg_bot": "#D9BF8E", "accent": "#B45309", "ink": "#3B2614", "text": "#FFF7ED"},
        "ui_theme": "vintage_archive",
        "caption_highlight": "#F59E0B",
        "default_weather": "day",
    },
    "clue_mystery_riddle": {
        "palette": {"bg_top": "#0F172A", "bg_bot": "#1E293B", "accent": "#FACC15", "ink": "#090D16", "text": "#F8FAFC"},
        "ui_theme": "detective_evidence",
        "caption_highlight": "#FACC15",
        "default_weather": "night_lamp",
    },
    "heartwarming_moment": {
        "palette": {"bg_top": "#FED7AA", "bg_bot": "#EA580C", "accent": "#FDE68A", "ink": "#431407", "text": "#FFF7ED"},
        "ui_theme": "warm_journal",
        "caption_highlight": "#FDE047",
        "default_weather": "rain",
    },
    "everyday_twist_fable": {
        "palette": {"bg_top": "#FEF3C7", "bg_bot": "#F59E0B", "accent": "#0EA5E9", "ink": "#291811", "text": "#FFF7ED"},
        "ui_theme": "storybook_card",
        "caption_highlight": "#38BDF8",
        "default_weather": "day",
    },
    "raju_chai_corner": {
        "palette": {"bg_top": "#FFF7ED", "bg_bot": "#D97706", "accent": "#F59E0B", "ink": "#291811", "text": "#FFF7ED"},
        "ui_theme": "chai_board",
        "caption_highlight": "#F59E0B",
        "default_weather": "day",
    },
}

LOCKED_NARRATOR_VOICE: dict[str, str] = {
    "voice": "hi-IN-MadhurNeural",
    "rate": "+2%",
    "pitch": "+0Hz",
}


def build_or_lock_series_bible(
    arc_id: str,
    title: str,
    premise: str,
    pillar: str,
    characters: list[dict[str, Any]],
    retired_hooks: list[str] | None = None,
) -> dict[str, Any]:
    """Write/update locked `output/series_bible.json` persisting visual/voice/UI rules across 10 eps."""
    existing = load_series_bible()
    theme = PILLAR_THEME_LOCKS.get(pillar, PILLAR_THEME_LOCKS["everyday_twist_fable"])

    # Preserve locked palette/voice if continuing the same arc_id
    if existing and existing.get("arc_id") == arc_id:
        existing["characters"] = characters
        existing["forbidden_motifs"] = sorted(set([*FORBIDDEN_MOTIFS, *(retired_hooks or [])[:6]]))
        return save_series_bible(existing)

    bible: dict[str, Any] = {
        "version": "6.0",
        "arc_id": arc_id,
        "title": title,
        "premise": premise,
        "pillar": pillar,
        "palette": theme["palette"],
        "characters": characters,
        "voice_profile": LOCKED_NARRATOR_VOICE,
        "narrator_voice": LOCKED_NARRATOR_VOICE,
        "ui_theme": theme["ui_theme"],
        "caption_style": {
            "placement": "bottom_center_safe_zone",
            "font": "bold_sans",
            "text_color": "#FFFFFF",
            "highlight_color": theme["caption_highlight"],
            "outline_color": theme["palette"]["ink"],
            "language": "clean_latin_hinglish_hindi",
        },
        "master_arc_rules": {
            "total_episodes": TOTAL_ARC_EPISODES,
            "target_duration_sec": 58,
            "duration_window_sec": [55, 60],
            "beats_per_episode": [6, 8],
            "standalone_cold_open_ep2_plus": True,
            "audience_profile": "universal_all_ages_family_safe",
        },
        "forbidden_motifs": sorted(set([*FORBIDDEN_MOTIFS, *(retired_hooks or [])[:6]])),
    }
    return save_series_bible(bible)


def build_60s_episode_blueprint(
    pillar: str,
    episode_number: int,
    total_episodes: int = TOTAL_ARC_EPISODES,
    beat_count: int = 7,
) -> list[dict[str, Any]]:
    """Stage 3: 6-8 beat blueprint targeting 55-60 seconds."""
    beat_count = max(6, min(8, beat_count))
    theme = PILLAR_THEME_LOCKS.get(pillar, PILLAR_THEME_LOCKS["everyday_twist_fable"])
    base_weather = theme["default_weather"]
    ui_cycle = ["callout", "timeline", "meter", "comparison_bar", "map"]
    weather_cycle = [base_weather, "day", "wind", "rain", "spotlight", "night_lamp", "storm", "snow", "spotlight"]

    blueprint: list[dict[str, Any]] = []
    for i in range(1, beat_count + 1):
        if i == 1:
            role = "recap_bridge_hook" if episode_number > 1 else "hook_3s"
            ui = "callout"
            weather = base_weather
        elif i == beat_count:
            role = "comment_cta_twist"
            ui = "callout"
            weather = "spotlight"
        elif i == beat_count - 1:
            role = "twist_mystery_question"
            ui = "meter"
            weather = "storm" if pillar in ("clue_mystery_riddle", "what_if_scenario") else "night_lamp"
        elif i == beat_count // 2 + 1:
            role = "mid_complication"
            ui = "comparison_bar"
            weather = "rain" if pillar != "what_if_scenario" else "wind"
        else:
            role = "evidence_escalation"
            ui = ui_cycle[(i - 2) % len(ui_cycle)]
            weather = weather_cycle[(i - 1) % len(weather_cycle)]
        blueprint.append({
            "beat": i,
            "role": role,
            "weather": weather,
            "ui_overlay": ui,
            "target_sec": 10.0 if i > 1 and i < beat_count else 8.0,
        })
    return blueprint


def _stage1_mine_seeds_offline(chosen_pillar: str, trends: list[dict[str, Any]]) -> list[str]:
    fb_title, fb_premise, _ = FALLBACK_BY_PILLAR.get(chosen_pillar, FALLBACK_BY_PILLAR["everyday_twist_fable"])
    seeds = [
        f"{fb_title}: {fb_premise}",
        f"Civic twist inside {chosen_pillar}: a quiet clue nobody checked for years.",
        "Workplace paradox: one honest rule unexpectedly flips everyone's results.",
        "Science/history twist: an everyday object invented by pure accident.",
        "Cross-generational riddle: a grandparent spots what modern apps missed.",
        "Family dilemma: a promised secret returns at the exact wrong moment.",
    ]
    for t in trends[:6]:
        title = str(t.get("title", "")).strip()
        if title and not is_forbidden_motif(title):
            seeds.append(f"Trend ({t.get('trend_angle', 'riding_trend')}): {title}")
    return [s for s in seeds if not is_forbidden_motif(s)][:12]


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
    write_json(LESSONS_LEARNED_PATH, data)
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


def _stage1_generate_sparks(
    cfg: ChannelConfig,
    chosen_pillar: str,
    active_arc: dict[str, Any] | None,
    trends: list[dict[str, Any]],
    lessons: dict[str, Any],
    analytics_hint: str,
    recent_topics: list[str],
) -> list[str]:
    if not _has_llm_enabled():
        return _stage1_mine_seeds_offline(chosen_pillar, trends)

    arc_context = (
        f"MEMORY RECAP:\n{_compact_memory_recap(active_arc)}"
        if active_arc
        else f"NO active saga - starting a brand-new 10-part saga in pillar `{chosen_pillar}`."
    )
    prompt = f"""STAGE 1 - RAW CREATIVE SPARKS for "{cfg.channel_name}" ({cfg.channel_handle}).
Audience: {cfg.audience_profile} (kids, teens, parents, grandparents - zero profanity/dark themes).
{arc_context}
Winner DNA: {json.dumps(lessons.get('winner_dna', {}))}
Weak criteria to fix: {json.dumps(lessons.get('lowest_scoring_criteria', {}))}
Viewer performance: {analytics_hint}
Avoid repeating: {json.dumps(recent_topics[:8])}
Trend signals: {json.dumps([t.get('title') for t in trends[:6]])}

Mine 10 DISTINCT original seeds (range 8-12) across unused angles (paradoxes, science/history twists, workplace/family dilemmas, civic mysteries). NEVER use schoolboy attendance plots.
Return ONLY valid JSON: {{"sparks": ["spark 1", "spark 2", "spark 3", "spark 4", "spark 5"]}}"""

    try:
        raw = _routed_json_text(prompt, get_gemini_model())
        parsed = json.loads(strip_json_fences(raw))
        sparks = [str(s).strip() for s in parsed.get("sparks", []) if str(s).strip() and not is_forbidden_motif(str(s))][:12]
        if len(sparks) >= 3:
            return sparks
    except Exception as exc:
        print(f"[brain] Stage 1 spark fallback: {exc}")
    return _stage1_mine_seeds_offline(chosen_pillar, trends)


def _ensure_new_arc_in_store(
    arcs_data: dict[str, Any],
    arc_id: str,
    title: str,
    premise: str,
    pillar: str,
    characters: list[dict[str, Any]],
    open_loops: list[str],
    recap_summary: str,
) -> dict[str, Any]:
    new_arc = {
        "arc_id": arc_id,
        "title": title,
        "premise": premise,
        "pillar": pillar,
        "characters": characters,
        "episode_number": 0,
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
    guest_char: dict[str, Any] | None = None
    if active_arc:
        arc_id = active_arc["arc_id"]
        arc_title = active_arc["title"]
        arc_premise = active_arc["premise"]
        open_loops = list(active_arc.get("open_loops", []))
        loop_to_resolve = open_loops[0] if open_loops else "Reveal a hidden clue from last episode"
        recap_summary = active_arc.get("recap_summary") or arc_premise
        cast_chars, guest_char = _maybe_expand_arc_cast(active_arc, next_ep, use_gemini=False)
        arcs_data["active_arc"] = active_arc
        save_story_arcs(arcs_data)
        topic = explicit_topic.strip() if (explicit_topic and explicit_topic.strip()) else f"{arc_title}: Episode {next_ep} Twist"
        recap_hook = f"Pichle part mein {recap_summary[:65]} - ab dekho naya twist!" if next_ep > 1 else ""
        angle = f"Advances {arc_title} to Part {next_ep}/{TOTAL_ARC_EPISODES} while staying 100% enjoyable standalone."
        source = "explicit" if (explicit_topic and explicit_topic.strip()) else "saga_continuation"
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
        cast_chars = build_dynamic_cast(chosen_pillar, arc_title, arc_premise, use_gemini=False)
        angle = f"Launches a fresh 10-part all-ages saga in pillar '{chosen_pillar}' with a brand-new dynamic cast."
        source = "explicit" if (explicit_topic and explicit_topic.strip()) else "saga_launch_fallback"
        _ensure_new_arc_in_store(arcs_data, arc_id, arc_title, arc_premise, chosen_pillar, cast_chars, open_loops, recap_summary)

    locked_bible = build_or_lock_series_bible(
        arc_id, arc_title, arc_premise, chosen_pillar, cast_chars, lessons.get("retired_hooks", [])
    )
    blueprint = build_60s_episode_blueprint(chosen_pillar, next_ep, TOTAL_ARC_EPISODES, beat_count=7)
    return BrainBrief(
        topic=topic,
        angle=angle,
        trend_angle="new_trend_format",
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
        seeds_mined=sparks,
        stress_scores={"novelty": 88, "sustainability_10ep": 86, "standalone_clarity": 90, "family_safety": 95},
        series_bible_locked=bool(locked_bible),
        narrator_voice=LOCKED_NARRATOR_VOICE,
        episode_blueprint=blueprint,
        cast_characters=cast_chars,
        new_guest_character=guest_char,
        featured_characters=[c["id"] for c in cast_chars],
        avoid_topics=recent_topics[:10],
        avoid_formats=blocked_pillars[:2],
        retired_hooks=lessons.get("retired_hooks", [])[-8:],
        lessons_applied=[
            f"Two-stage Brain selected [{chosen_pillar}] Part {next_ep}/{TOTAL_ARC_EPISODES} with {len(cast_chars)} cast members.",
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
    """Run v5.0 two-stage Brain (Sparks -> Taste Filter -> 10-Part Saga & Dynamic Cast)."""
    cfg = cfg or load_channel_config()
    story_bible = load_story_bible()
    formats_cfg = story_bible.get("formats", {})
    pillars = _get_pillars_with_weights(cfg)

    lessons = refresh_lessons_from_history()
    recent_topics, recent_pillars, _, _ = _collect_run_history(limit=10)
    arcs_data = load_story_arcs()
    trends = _load_trends_summary()
    analytics_hint = _load_analytics_hint()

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

    emit_event("brain", "started", f"Stage 1 Spark -> [{chosen_pillar}] Part {next_ep}/{TOTAL_ARC_EPISODES}", run_id=run_id)

    has_llm = _has_llm_enabled()
    if has_llm:
        sparks = _stage1_generate_sparks(cfg, chosen_pillar, active_arc, trends, lessons, analytics_hint, recent_topics)
    else:
        sparks = _stage1_mine_seeds_offline(chosen_pillar, trends)

    if not has_llm:
        brief = _fallback_brief(
            topic, active_arc, next_ep, chosen_pillar, recent_topics, blocked_pillars, sparks, cfg, lessons, arcs_data
        )
        emit_event(
            "brain",
            "completed",
            f"[{brief.content_pillar}] Part {brief.episode_number}/{brief.total_episodes}: '{brief.topic}' ({len(brief.cast_characters)} cast)",
            run_id=run_id,
        )
        return brief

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
            + ("Write a punchy 3-second `standalone_recap_hook` for brand-new viewers." if next_ep > 1 else "")
        )
    else:
        arc_instruction = (
            f"LAUNCH A BRAND-NEW 10-PART SAGA in pillar `{chosen_pillar}` "
            f"({formats_cfg.get(chosen_pillar, {}).get('description', '')}). "
            f"Episode 1 of {TOTAL_ARC_EPISODES}. Pick the strongest spark above (do NOT repeat `avoid_topics`)."
        )

    topic_rule = f'Respect explicit topic premise: "{topic.strip()}".' if (topic and topic.strip()) else "Use the best Stage-1 spark."
    memory_recap = _compact_memory_recap(active_arc)

    prompt = f"""STAGE 2 - TASTE FILTER & ARC DECISION for "{cfg.channel_name}" ({cfg.channel_handle}).
AUDIENCE: `{cfg.audience_profile}` (clear simple Hindi/Hinglish/English, ZERO profanity/dark/mature themes).
MEMORY RECAP:
{memory_recap}
Stage 1 Sparks: {json.dumps(sparks)}
{arc_instruction}
{topic_rule}
Winner DNA: {json.dumps(lessons.get('winner_dna', {}))}
Retired hooks: {json.dumps(lessons.get('retired_hooks', [])[-6:])}
Recent topics to AVOID: {json.dumps(recent_topics[:10])}

Return ONLY valid JSON:
{{
  "topic": "Short catchy episode title (3-8 words)",
  "angle": "1 sentence on why viewers watch the full 60-second Short",
  "trend_angle": "riding_trend or new_trend_format",
  "arc_title": "{active_arc['title'] if active_arc else 'Memorable 10-part series name'}",
  "arc_premise": "{active_arc['premise'] if active_arc else '1-2 sentence series premise'}",
  "open_loops": ["open loop 1", "open loop 2"],
  "loop_to_resolve": "The specific open loop resolved in this episode",
  "recap_summary": "1-sentence recap of where the saga stands going into this episode",
  "standalone_recap_hook": "{'Punchy 3-second standalone cold-open recap' if next_ep > 1 else ''}",
  "target_duration_sec": 58,
  "target_scene_count": 7,
  "target_word_count": 150,
  "lessons_applied": ["1-2 concrete improvements applied from winner_dna"],
  "take_directives": {{
    "proven_format": "1-sentence brief for Take 1",
    "perspective_twist": "1-sentence brief for Take 2",
    "experimental_wildcard": "1-sentence BOLD experimental brief for Take 3"
  }}
}}"""

    try:
        raw = _writer_critic_refinement(prompt, model=get_gemini_model())
        parsed = json.loads(strip_json_fences(raw))
        arc_id = active_arc["arc_id"] if active_arc else _generate_arc_id()
        arc_title = (active_arc["title"] if active_arc else str(parsed.get("arc_title") or parsed.get("topic") or "New Saga")).strip()
        arc_premise = (active_arc["premise"] if active_arc else str(parsed.get("arc_premise") or parsed.get("angle") or "")).strip()
        open_loops = [str(x).strip() for x in (parsed.get("open_loops") or []) if str(x).strip()][:4]
        guest_char: dict[str, Any] | None = None

        if active_arc:
            cast_chars, guest_char = _maybe_expand_arc_cast(active_arc, next_ep, use_gemini=True)
            arcs_data["active_arc"] = active_arc
            save_story_arcs(arcs_data)
        else:
            cast_chars = build_dynamic_cast(chosen_pillar, arc_title, arc_premise, use_gemini=True)
            _ensure_new_arc_in_store(
                arcs_data,
                arc_id,
                arc_title,
                arc_premise,
                chosen_pillar,
                cast_chars,
                open_loops or ["What happens next in Episode 2?"],
                str(parsed.get("recap_summary") or arc_premise),
            )

        if is_forbidden_motif(str(parsed.get("topic") or "")) or is_forbidden_motif(arc_premise):
            raise RuntimeError("Blocked forbidden motif in Brain Stage 2 output.")
        locked_bible = build_or_lock_series_bible(
            arc_id, arc_title, arc_premise, chosen_pillar, cast_chars, lessons.get("retired_hooks", [])
        )
        blueprint = build_60s_episode_blueprint(chosen_pillar, next_ep, TOTAL_ARC_EPISODES, beat_count=7)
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
            seeds_mined=sparks,
            stress_scores={"novelty": 86, "sustainability_10ep": 88, "standalone_clarity": 89, "family_safety": 95},
            series_bible_locked=bool(locked_bible),
            narrator_voice=LOCKED_NARRATOR_VOICE,
            episode_blueprint=blueprint,
            cast_characters=cast_chars,
            new_guest_character=guest_char,
            featured_characters=[c["id"] for c in cast_chars],
            target_duration_sec=max(55, min(60, int(parsed.get("target_duration_sec") or 58))),
            target_scene_count=max(6, min(8, int(parsed.get("target_scene_count") or 7))),
            target_word_count=max(140, min(170, int(parsed.get("target_word_count") or 150))),
            avoid_topics=recent_topics[:10],
            avoid_formats=blocked_pillars[:2],
            retired_hooks=lessons.get("retired_hooks", [])[-6:],
            lessons_applied=[str(x) for x in parsed.get("lessons_applied", [])][:4],
            take_directives=dict(parsed.get("take_directives") or {}),
        )
        if not active_arc and not (topic and topic.strip()) and _is_too_similar(brief.topic, recent_topics):
            brief = _fallback_brief(
                None, None, 1, chosen_pillar, recent_topics, blocked_pillars, sparks, cfg, lessons, arcs_data
            )

        emit_event(
            "brain",
            "completed",
            f"[{brief.content_pillar}] Part {brief.episode_number}/{brief.total_episodes}: '{brief.topic}' ({len(brief.cast_characters)} cast)",
            run_id=run_id,
            meta={"arc_id": brief.arc_id, "episode_number": brief.episode_number, "pillar": brief.content_pillar},
        )
        print(
            f"[brain] Ready: [{brief.content_pillar}] '{brief.arc_title}' "
            f"Part {brief.episode_number}/{brief.total_episodes} | cast={[c['name'] for c in brief.cast_characters]}"
        )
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

    parser = argparse.ArgumentParser(description="Run v5.0 two-stage Brain & Dynamic Cast generator.")
    parser.add_argument("--topic", type=str, default=None)
    args = parser.parse_args()
    print(run_studio_task(OUTPUT_DIR, select_brief, topic=args.topic).model_dump_json(indent=2))
