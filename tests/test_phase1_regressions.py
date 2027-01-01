"""Offline reproductions of Phase 0 findings.

These tests use temporary state and mocked external services.
"""

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import src.main_boss as boss
from agents.brain import BrainBrief
from src.state_store import StateStore


class PhaseOneRegressions(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.output = self.root / "output"
        self.run_dir = self.output / "run_fixture"
        self.run_dir.mkdir(parents=True)
        self.store = StateStore(self.root / "state.json")
        self.brief = BrainBrief(topic="Clock", angle="A twist",
            format_mode="everyday_twist_fable", content_pillar="everyday_twist_fable")
        (self.run_dir / "run_meta.json").write_text(
            json.dumps({"run_id": "run_fixture"}), encoding="utf-8")
        (self.run_dir / "decision.json").write_text(json.dumps({
            "winner": "take_1.mp4", "winner_score": 90, "winner_duration_sec": 58
        }), encoding="utf-8")
        for name, value in {
            "OUTPUT_DIR": self.output,
            "get_supabase_config": lambda: ("https://example.invalid", "fixture"),
            "StateStore": lambda: self.store,
            "sync_studio_state_down": lambda: {},
            "sync_studio_state_up": lambda: {},
            "sync_run_to_supabase": lambda *a, **k: True,
            "check_youtube_credentials": lambda: {"passed": True, "missing": []},
            "select_brief": lambda **k: self.brief,
            "create_shorts_run": lambda **k: {"run_id": "run_fixture"},
            "judge_run": lambda **k: {"winner": "take_1.mp4", "winner_score": 90, "winner_duration_sec": 58},
            "check_video": lambda *a, **k: {"passed": True, "issues": []},
            "validate_artifact": lambda **k: {"passed": True, "issues": []},
            "collect_analytics_snapshot": lambda **k: None,
            "emit_event": lambda *a, **k: None,
        }.items():
            self.stack.enter_context(patch.object(boss, name, value))
        self.publish = self.stack.enter_context(patch.object(
            boss, "publish_run", return_value={"privacy_status": "private", "video_id": "fixture-video"}))

    def test_dry_run_then_private_run_uploads_once(self):
        boss.run_once("dry-run", topic="Clock", run_id="run_fixture")
        boss.run_once("run-once", topic="Clock", run_id="run_fixture")
        boss.run_once("run-once", topic="Clock", run_id="run_fixture")
        self.publish.assert_called_once()

    def test_analytics_retry_does_not_upload_again(self):
        with patch.object(boss, "collect_analytics_snapshot", side_effect=[RuntimeError("offline"), None]):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                boss.run_once("run-once", topic="Clock", run_id="run_fixture")
            boss.run_once("run-once", topic="Clock", run_id="run_fixture")
        self.publish.assert_called_once()

    def test_preflight_failure_preserves_dry_run_checkpoint(self):
        boss.run_once("dry-run", topic="Clock", run_id="run_fixture")
        with patch.object(boss, "check_youtube_credentials", return_value={"passed": False, "missing": ["test"]}):
            with self.assertRaisesRegex(RuntimeError, "credentials"):
                boss.run_once("run-once", topic="Clock", run_id="run_fixture")
        record = boss._run_record(self.store, "run_fixture")
        self.assertEqual(record["last_status"], "dry_run")
        boss.run_once("run-once", topic="Clock", run_id="run_fixture")
        self.publish.assert_called_once()

    def test_sync_retry_preserves_completed_production(self):
        boss.run_once("dry-run", topic="Clock", run_id="run_fixture")
        with patch.object(boss, "sync_run_to_supabase", return_value=False):
            with self.assertRaises(boss.SyncFailure):
                boss.sync_completed_run(self.store, "run_fixture")
        record = boss._run_record(self.store, "run_fixture")
        self.assertEqual(record["status"], "dry_run")
        self.assertEqual(record["sync_status"], "failed")
        boss.sync_completed_run(self.store, "run_fixture")
        self.assertEqual(boss._run_record(self.store, "run_fixture")["sync_status"], "synced")
        self.publish.assert_not_called()

    def test_upload_checkpoint_is_synced_before_analytics(self):
        checkpoints = []
        def sync_run(*args, **kwargs):
            checkpoints.append(kwargs["checkpoint"].copy())
            return True
        with patch.object(boss, "sync_run_to_supabase", side_effect=sync_run), \
             patch.object(boss, "collect_analytics_snapshot", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                boss.run_once("run-once", topic="Clock", run_id="run_fixture")
        self.assertEqual(checkpoints[0]["stage"], "uploaded")
        self.assertEqual(checkpoints[0]["youtube_video_id"], "fixture-video")

    def test_cloud_sync_failure_is_visible_to_caller(self):
        with patch.object(boss, "sync_run_to_supabase", return_value=False):
            with self.assertRaises(RuntimeError):
                boss.sync_completed_run(self.store, "run_fixture")

    def test_studio_sync_failure_is_visible_to_caller(self):
        with patch.object(boss, "sync_studio_state_up", return_value={"lessons_learned": False}):
            with self.assertRaises(RuntimeError):
                boss.sync_completed_run(self.store, "run_fixture")

    def test_dry_run_does_not_sync(self):
        with patch.object(boss, "sync_completed_run") as sync:
            boss.run_once("dry-run", topic="Clock", run_id="run_fixture")
            sync.assert_not_called()

    def test_weekly_workflow_invokes_reflection(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/weekly_reflector.yml").read_text(encoding="utf-8")
        self.assertIn("python -m src.weekly_reflector", workflow)


if __name__ == "__main__":
    unittest.main()
