"""Fact-check contract; source presence is required for factual claims."""


def check_claims(claims: list[dict]) -> dict[str, object]:
    missing = [index for index, claim in enumerate(claims) if claim.get("is_factual") and not claim.get("sources")]
    return {"passed": not missing, "missing_source_indexes": missing}

