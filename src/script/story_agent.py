"""Story architecture worker contract."""


def build_story(topic: str, hook: str, payoff: str, scenes: list[dict]) -> dict:
    return {"topic": topic, "hook": hook, "payoff": payoff, "scenes": scenes}

