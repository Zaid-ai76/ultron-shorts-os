"""Voice direction policy for the 60-second format."""


def direct_voice(profile: dict) -> dict:
    return {"provider": profile.get("provider", "edge-tts"), "voice": profile.get("voice", "en-US-AriaNeural"), "speed": profile.get("speed", 1.0), "commercial_safe": profile.get("provider", "edge-tts") != "elevenlabs"}

