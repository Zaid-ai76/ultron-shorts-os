"""RSS source worker."""


def collect_rss_sources(items: list[dict]) -> list[dict]:
    return [item for item in items if item.get("title") and item.get("url")]

