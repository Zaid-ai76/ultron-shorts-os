"""Final bounded judge aggregation."""


def aggregate_scores(scores: dict[str, int]) -> dict[str, object]:
    values = list(scores.values())
    total = round(sum(values) / len(values), 2) if values else 0
    return {"score": total, "passed": total >= 70, "scores": scores}

