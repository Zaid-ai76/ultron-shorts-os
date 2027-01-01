"""Private-first upload facade over the existing Publisher Agent."""

from agents.publisher import publish_run
from src.auth_guard import check_youtube_credentials


def upload_private(run_dir, cfg):
    auth = check_youtube_credentials()
    if not auth["passed"]:
        raise RuntimeError("YouTube credentials missing: " + ", ".join(auth["missing"]))
    return publish_run(run_dir=run_dir, publish_live=False, cfg=cfg, force_private=True)

