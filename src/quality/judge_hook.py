"""Hook score worker."""


def score_hook(hook: str) -> int:
    words = len((hook or "").split())
    return max(0, min(100, 45 + min(words, 12) * 4 if words >= 5 else words * 5))

