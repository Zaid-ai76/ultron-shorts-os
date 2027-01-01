import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import agents.supabase_sync as sync
import src.run_recovery as recovery
from src.state_store import StateStore


class CloudRecoveryTests(unittest.TestCase):
    def test_restore_preserves_cloud_upload_evidence_for_existing_run(self):
        row = {"meta": {"_studio_checkpoint": {"version": 1, "record": {
            "run_id": "run_fixture", "youtube_video_id": "video-1", "upload_status": "private"
        }}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.json")
            store.record_run({"run_id": "run_fixture", "stage": "rendered"})
            with patch.object(recovery, "fetch_run_from_supabase", return_value=row):
                restored = recovery.restore_run("run_fixture", root / "output", store)
            self.assertEqual(restored["youtube_video_id"], "video-1")
            self.assertEqual(store.load()["runs"][0]["sync_status"], "pending")

    def test_partial_upload_retry_and_fresh_runner_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "first" / "run_fixture"
            run.mkdir(parents=True)
            (run / "run_meta.json").write_text(json.dumps({"run_id": run.name, "topic": "Clock"}))
            (run / "decision.json").write_text(json.dumps({"winner": "take_1.mp4"}))
            (run / "take_1.mp4").write_bytes(b"take")
            (run / "best_take.mp4").write_bytes(b"winner")
            checkpoint = {"run_id": run.name, "stage": "completed", "status": "dry_run",
                          "script_hash": "script", "topic_hash": "topic"}
            calls, remote, rows = [], {}, []
            fail = {"runs/run_fixture/best_take.mp4"}

            def upload(url, key, bucket, object_path, path, content_type):
                calls.append(object_path)
                if object_path in fail:
                    return None
                remote[object_path] = path.read_bytes()
                return "https://example.invalid/" + object_path

            def post(endpoint, **kwargs):
                rows.append(kwargs["row"])
                return Mock(ok=True)

            with patch.object(sync, "get_supabase_config", return_value=("https://example.invalid", "test")), \
                 patch.object(sync, "CACHE_DIR", root / "no-cache"), \
                 patch.object(sync, "_upload_file_to_storage", side_effect=upload), \
                 patch.object(sync, "_post_with_schema_drift_retry", side_effect=post), \
                 patch.object(sync, "emit_event"):
                self.assertFalse(sync.sync_run_to_supabase(run, checkpoint=checkpoint))
                self.assertIn("take_1.mp4", rows[-1]["video_urls"])
                self.assertNotIn("best_take.mp4", rows[-1]["video_urls"])
                fail.clear()
                self.assertTrue(sync.sync_run_to_supabase(run, checkpoint=checkpoint))
            self.assertEqual(calls.count("runs/run_fixture/take_1.mp4"), 1)
            self.assertEqual(calls.count("runs/run_fixture/best_take.mp4"), 2)
            row = rows[-1]

            def download(object_path, path, url, *, expected_sha256, expected_size):
                data = remote[object_path]
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected_sha256)
                self.assertEqual(len(data), expected_size)
                path.write_bytes(data)
                return True

            store = StateStore(root / "second" / "state.json")
            output = root / "second" / "output"
            with patch.object(recovery, "fetch_run_from_supabase", return_value=row), \
                 patch.object(recovery, "download_storage_file", side_effect=download):
                restored = recovery.restore_run("run_fixture", output, store)
            self.assertEqual(restored["status"], "dry_run")
            self.assertEqual((output / run.name / "best_take.mp4").read_bytes(), b"winner")
            self.assertEqual(store.load()["used_script_hashes"], ["script"])
            self.assertEqual(restored["sync_status"], "pending")

    def test_incomplete_cloud_media_does_not_restore_state(self):
        row = {"meta": {"_studio_checkpoint": {"version": 1, "record": {"run_id": "run_fixture"}},
                        "_expected_media": ["best_take.mp4"], "_media_manifest": {}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.json")
            with patch.object(recovery, "fetch_run_from_supabase", return_value=row):
                with self.assertRaisesRegex(RuntimeError, "Cloud media incomplete"):
                    recovery.restore_run("run_fixture", root / "output", store)
            self.assertFalse(store.path.exists())

    def test_existing_local_media_is_not_overwritten_on_mismatch(self):
        row = {"meta": {"_studio_checkpoint": {"version": 1, "record": {"run_id": "run_fixture"}},
                        "_expected_media": ["best_take.mp4"],
                        "_media_manifest": {"best_take.mp4": {"sha256": "different"}}}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "output" / "run_fixture" / "best_take.mp4"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"local")
            with patch.object(recovery, "fetch_run_from_supabase", return_value=row):
                with self.assertRaisesRegex(RuntimeError, "Local media differs"):
                    recovery.restore_run("run_fixture", root / "output", StateStore(root / "state.json"))
            self.assertEqual(target.read_bytes(), b"local")

    def test_bad_download_preserves_existing_file(self):
        response = Mock(ok=True)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        response.iter_content.return_value = [b"incorrect"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "best_take.mp4"
            path.write_bytes(b"original")
            with patch.object(sync, "get_supabase_config", return_value=("https://example.invalid", "test")), \
                 patch.object(sync.requests, "get", return_value=response):
                self.assertFalse(sync.download_storage_file(
                    "runs/run_fixture/best_take.mp4", path, expected_size=9,
                    expected_sha256=hashlib.sha256(b"correct").hexdigest()))
            self.assertEqual(path.read_bytes(), b"original")

    def test_metadata_only_sync_does_not_replace_unknown_cloud_row(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run_fixture"
            run.mkdir()
            (run / "run_meta.json").write_text('{"run_id":"run_fixture"}')
            with patch.object(sync, "get_supabase_config", return_value=("https://example.invalid", "test")), \
                 patch.object(sync, "fetch_run_from_supabase", return_value=None), \
                 patch.object(sync, "_post_with_schema_drift_retry") as post:
                self.assertFalse(sync.sync_run_to_supabase(run, upload_media=False))
                post.assert_not_called()
