"""Single-pass script critic contract."""


def critique(script: str) -> dict[str, object]:
    words = len((script or "").split())
    return {"passed": 140 <= words <= 170, "word_count": words, "issues": [] if 140 <= words <= 170 else ["outside_55_to_60_second_word_budget"]}

