"""License manifest validation for every media asset."""


def validate_license_records(records: list[dict]) -> tuple[bool, list[str]]:
    errors = []
    for index, record in enumerate(records):
        if not record.get("license"):
            errors.append(f"asset_{index}:missing_license")
    return not errors, errors

