"""Public web research result normalizer."""


def normalize_web_results(results: list[dict]) -> list[dict]:
    return [{"title": item.get("title", ""), "url": item.get("url", ""), "snippet": item.get("snippet", "")} for item in results if item.get("url")]

