import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from pydantic import ValidationError

from agents.config import ChannelConfig, load_channel_config
from agents.judge import _winner_recap
from agents.supabase_sync import pull_studio_state


class StudioTests(unittest.TestCase):
    def test_project_config_and_duration_boundaries(self):
        cfg = load_channel_config()
        self.assertTrue(cfg.duration_in_window(cfg.min_duration_sec))
        self.assertTrue(cfg.duration_in_window(cfg.max_duration_sec))
        self.assertFalse(cfg.duration_in_window(cfg.min_duration_sec - 1))
        self.assertFalse(cfg.duration_in_window(cfg.max_duration_sec + 1))

    def test_invalid_window_is_rejected(self):
        with self.assertRaises(ValidationError):
            ChannelConfig(channel_name="Test", channel_handle="test", channel_id="test",
                          min_duration_sec=120, max_duration_sec=90)

    def test_take_count_matches_available_styles(self):
        with self.assertRaises(ValidationError):
            ChannelConfig(channel_name="Test", channel_handle="test", channel_id="test", takes_per_short=4)

    def test_recap_uses_winning_take(self):
        self.assertEqual(_winner_recap({"title": "Clock", "twist_payoff": "It was a sundial"}, "Story"),
                         "Clock: It was a sundial")
        self.assertEqual(_winner_recap({"narration": "A short ending"}, "Story"), "A short ending")

    @patch("agents.supabase_sync.get_supabase_config", return_value=("https://example.invalid", "test"))
    @patch("agents.supabase_sync.requests.get")
    def test_state_sync_preserves_local_edits_and_pulls_clean_state(self, get, _config):
        from agents import supabase_sync as sync
        response = Mock(ok=True)
        get.return_value = response
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text('{"version": 2}', encoding="utf-8")
            sync._remember_state("test", path, sync._state_hash({"version": 1}))
            stamp = datetime.now(timezone.utc).isoformat()
            response.json.return_value = [{"value": {"version": 1}, "updated_at": stamp}]
            self.assertFalse(pull_studio_state("test", path))
            self.assertEqual(json.loads(path.read_text())["version"], 2)
            path.write_text('{"version": 1}', encoding="utf-8")
            response.json.return_value = [{"value": {"version": 3}, "updated_at": stamp}]
            self.assertTrue(pull_studio_state("test", path))
            self.assertEqual(json.loads(path.read_text())["version"], 3)

    @patch("agents.supabase_sync.get_supabase_config", return_value=("https://example.invalid", "test"))
    @patch("agents.supabase_sync.requests.get", side_effect=OSError("offline"))
    def test_state_sync_failure_keeps_local_file(self, _get, _config):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text("{}", encoding="utf-8")
            self.assertFalse(pull_studio_state("test", path))
            self.assertEqual(path.read_text(), "{}")


if __name__ == "__main__":
    unittest.main()
