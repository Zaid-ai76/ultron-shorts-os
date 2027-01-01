"""Convert storyboard scenes into deterministic visual requirements."""

from src.production.render_engine import choose_animation_style


def plan_visuals(
    scenes: list[dict],
    *,
    pillar: str = "everyday_twist_fable",
    animation_style: str = "mixed",
    production_profile: str = "balanced",
) -> list[dict]:
    total = max(1, len(scenes))
    planned = []
    for index, scene in enumerate(scenes):
        planned.append({
            "scene_number": scene.get("scene_number", index + 1),
            "duration_seconds": round(58 / total, 2),
            "orientation": "vertical",
            "motion": scene.get("camera_motion", "push_in"),
            "animation_style": scene.get("animation_style") or choose_animation_style(
                pillar=pillar, requested=animation_style, profile=production_profile
            ),
            "environment": scene.get("environment") or scene.get("visual_prompt", "").strip(),
            "emotional_tone": scene.get("emotional_tone") or scene.get("expression", "neutral"),
            "transition": scene.get("transition", "match_cut"),
            "sound_effects": list(scene.get("sound_effects") or []),
            "asset_required": False,
            "asset_source": "procedural_local",
        })
    return planned

