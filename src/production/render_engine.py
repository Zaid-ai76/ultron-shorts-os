"""FFmpeg render policy constants and bounded production profiles."""

OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
MAX_DURATION_SECONDS = 60

PRODUCTION_PROFILES = {
    "fast": {"scene_fps": 8, "max_workers": 2, "visual_detail": "standard", "take_count": 1},
    "balanced": {"scene_fps": 12, "max_workers": 4, "visual_detail": "enhanced", "take_count": 3},
    "high_quality": {"scene_fps": 16, "max_workers": 4, "visual_detail": "cinematic", "take_count": 3},
}


def get_production_profile(name: str = "balanced") -> dict[str, object]:
    key = (name or "balanced").strip().lower()
    if key not in PRODUCTION_PROFILES:
        raise ValueError(f"Unknown production profile: {name}")
    return {"name": key, **PRODUCTION_PROFILES[key]}


def choose_animation_style(*, pillar: str, requested: str = "mixed", profile: str = "balanced") -> str:
    """Choose a supported style deterministically; no unavailable 3D service is assumed."""
    requested = (requested or "mixed").strip().lower()
    if requested != "mixed":
        return requested
    if pillar in {"micro_documentary", "what_if_scenario"}:
        return "motion_graphics" if profile == "fast" else "cinematic_cartoon"
    if pillar == "clue_mystery_riddle":
        return "motion_graphics"
    return "2d"

