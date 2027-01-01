"""Story score worker."""


def score_story(script: str) -> int:
    text = (script or "").lower()
    return max(0, min(100, 40 + sum(1 for token in ("but", "then", "finally") if token in text) * 15))

