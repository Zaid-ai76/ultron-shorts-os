"""Analytics facade over the existing Analyst & Community Agent."""

from agents.analyst_community import collect_analytics_snapshot


def collect(run_dir=None, cfg=None):
    return collect_analytics_snapshot(run_dir=run_dir, cfg=cfg)

