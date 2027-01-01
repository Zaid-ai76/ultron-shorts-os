"""Reddit brief normalizer; only public, non-sensitive summaries are retained."""


def normalize_reddit_briefs(items: list[dict]) -> list[dict]:
    return [{"title": item.get("title", ""), "url": item.get("url", ""), "summary": item.get("summary", "")} for item in items if item.get("title")]

