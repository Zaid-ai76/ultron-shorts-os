"""Research facade over the existing Scout Agent."""

from agents.scout import run_scout


def research(cfg=None, run_id=None):
    return run_scout(cfg=cfg, run_id=run_id)

