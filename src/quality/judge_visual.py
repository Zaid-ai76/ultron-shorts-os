"""Visual score worker."""


def score_visual(*, width: int, height: int) -> int:
    return 100 if (width, height) == (1080, 1920) else 0

