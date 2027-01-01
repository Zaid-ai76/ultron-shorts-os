"""Facade for the existing Creator Agent's render engine."""

from agents.creator import create_shorts_run


def render(cfg, brief, run_id=None):
    return create_shorts_run(topic=brief["topic"], run_id=run_id, cfg=cfg, brief=brief)

