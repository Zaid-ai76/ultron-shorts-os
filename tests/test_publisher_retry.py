import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents import publisher
from agents.config import ChannelConfig


class PublisherRetryTests(unittest.TestCase):
    def test_private_retry_returns_existing_even_with_public_default(self):
        cfg = ChannelConfig(channel_name="Test", channel_handle="test",
                            channel_id="test", default_privacy="public")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run_fixture"
            root.mkdir()
            (root / "run_meta.json").write_text("{}", encoding="utf-8")
            result = {"video_id": "fixture-video", "privacy_status": "private"}
            (root / "publish_result.json").write_text(json.dumps(result), encoding="utf-8")
            with patch.object(publisher, "_resolve_run_dir", return_value=root), \
                 patch.object(publisher, "build_youtube_service") as service:
                self.assertEqual(publisher.publish_run(root, cfg=cfg, force_private=True), result)
                service.assert_not_called()
