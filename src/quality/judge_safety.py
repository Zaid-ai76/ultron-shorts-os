"""Safety score worker."""


def score_safety(issues: list[str]) -> int:
    return 100 if not issues else max(0, 100 - (len(issues) * 25))

