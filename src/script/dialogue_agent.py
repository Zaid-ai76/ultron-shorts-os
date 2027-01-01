"""Dialogue and pacing worker contract."""


def normalize_dialogue(lines: list[str]) -> list[str]:
    return [" ".join(line.split()) for line in lines if line and line.strip()]

