import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agents.coordination import studio_run_lock
from agents import supabase_sync as sync


class CoordinationTests(unittest.TestCase):
    def test_reconciliation_classification(self):
        action = sync.studio_reconciliation_action
        self.assertEqual(action("a", "a", None), "match")
        self.assertEqual(action(None, "b", None), "pull")
        self.assertEqual(action("a", "b", "a"), "pull")
        self.assertEqual(action("a", "b", "b"), "keep_local")
        self.assertEqual(action("a", "b", None), "conflict")
        self.assertEqual(action("a", "b", "c"), "conflict")

    @patch("agents.supabase_sync.get_supabase_config", return_value=("https://example.invalid", "test"))
    @patch("agents.supabase_sync.requests.get")
    def test_divergent_local_and_cloud_edits_are_not_overwritten(self, get, _config):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            marker = Path(directory) / "studio_sync_conflict.json"
            path.write_text('{"episode": 2}', encoding="utf-8")
            sync._remember_state("test", path, sync._state_hash({"episode": 1}))
            get.return_value = Mock(ok=True, json=Mock(return_value=[{
                "value": {"episode": 3}, "updated_at": "2026-01-01T00:00:00Z"
            }]))
            with patch.object(sync, "STATE_CONFLICT_FILE", marker):
                self.assertFalse(sync.pull_studio_state("test", path))
            self.assertTrue(marker.exists())
            self.assertEqual(json.loads(path.read_text())["episode"], 2)

    def test_other_process_cannot_enter_until_released(self):
        code = """import sys
from pathlib import Path
from agents.coordination import studio_run_lock, StudioBusy
try:
    with studio_run_lock(Path(sys.argv[1])):
        pass
except StudioBusy:
    sys.exit(23)
"""
        with tempfile.TemporaryDirectory() as directory:
            command = [sys.executable, "-B", "-c", code, directory]
            with studio_run_lock(Path(directory)):
                self.assertEqual(subprocess.run(command, capture_output=True).returncode, 23)
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 0)

    @patch("agents.supabase_sync.get_supabase_config", return_value=("https://example.invalid", "test"))
    @patch("agents.supabase_sync.requests.patch")
    def test_conflict_preserves_local_state_and_blocks_next_run(self, send, _config):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            marker = Path(directory) / "studio_sync_conflict.json"
            path.write_text('{"episode": 2}', encoding="utf-8")
            send.return_value = Mock(ok=True, json=Mock(return_value=[]))
            version = "2026-01-01T00:00:00+00:00"
            with patch.object(sync, "STATE_CONFLICT_FILE", marker), \
                 patch.dict(sync._state_versions, {"test": version}, clear=True), \
                 patch.dict(sync._state_hashes, {}, clear=True):
                self.assertFalse(sync.push_studio_state("test", path))
                self.assertEqual(send.call_args.kwargs["params"]["updated_at"], "eq." + version)
                self.assertEqual(json.loads(path.read_text())["episode"], 2)
                self.assertTrue(marker.exists())
                with self.assertRaisesRegex(RuntimeError, "Unresolved"):
                    sync.sync_studio_state_down()

    @patch("agents.supabase_sync.get_supabase_config", return_value=("https://example.invalid", "test"))
    @patch("agents.supabase_sync.requests.patch")
    def test_success_updates_observed_version(self, send, _config):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text('{"episode": 2}', encoding="utf-8")
            new_version = "2026-02-01T00:00:00+00:00"
            send.return_value = Mock(ok=True, json=Mock(return_value=[{"updated_at": new_version}]))
            with patch.dict(sync._state_versions, {"test": "2026-01-01T00:00:00Z"}, clear=True), \
                 patch.dict(sync._state_hashes, {}, clear=True):
                self.assertTrue(sync.push_studio_state("test", path))
                self.assertEqual(sync._state_versions["test"], new_version)
                self.assertTrue(sync.push_studio_state("test", path))
                self.assertEqual(send.call_count, 1)

    @patch("agents.supabase_sync.get_supabase_config", return_value=("https://example.invalid", "test"))
    @patch("agents.supabase_sync.requests.get", side_effect=OSError("offline"))
    def test_unreadable_cloud_state_stops_run(self, _get, _config):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sync, "STATE_CONFLICT_FILE", Path(directory) / "conflict.json"), \
                 patch.object(sync, "STUDIO_STATE_FILES", {"test": Path(directory) / "state.json"}):
                with self.assertRaisesRegex(RuntimeError, "Cannot read shared studio state"):
                    sync.sync_studio_state_down()


if __name__ == "__main__":
    unittest.main()
