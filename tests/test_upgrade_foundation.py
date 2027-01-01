import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, call, patch

from src.copyright_guard import validate_artifact
from src.auth_guard import check_youtube_credentials
from src.providers.llm_router import generate_json
from src.providers import llm_router
from src.providers import provider_health
from src.providers import tts_router
from src.cost_tracker import record_provider_event, usage_summary
from src.production.render_engine import get_production_profile, choose_animation_style
from src.production.visual_planner import plan_visuals
from src.quality.audio_qa import check_audio
from src.quality.character_qa import check_character_consistency
from src.quality.video_qa import check_video
from src.quality.video_qa import detect_black_frames, detect_frozen_frames, validate_audio_video_sync
from src.quality.visual_qa import check_scene_outputs
from src.production.scene_checkpoint import (
    can_reuse_scene,
    mark_scene,
    prepare_checkpoint,
    scene_fingerprint,
)
from agents.brain import BrainBrief
from src.niche_loader import load_niche
from src.script.hook_linter import lint_script
from src.state_store import StateStore, stable_hash


class UpgradeFoundationTests(unittest.TestCase):
    def test_default_niche_is_capped_at_sixty_seconds(self):
        profile = load_niche("default")
        self.assertEqual(profile["duration_min"], 55)
        self.assertEqual(profile["duration_max"], 60)

    def test_balanced_hindi_mixed_production_configuration(self):
        from agents.config import load_channel_config
        cfg = load_channel_config()
        self.assertEqual(cfg.production_profile, "balanced")
        self.assertEqual(cfg.primary_language, "hi")
        self.assertEqual(cfg.animation_style, "mixed")
        self.assertEqual(get_production_profile("balanced")["max_workers"], 4)
        self.assertEqual(choose_animation_style(pillar="clue_mystery_riddle"), "motion_graphics")

    def test_storyboard_planner_and_character_consistency(self):
        characters = [{"id": "a", "name": "Aarav"}]
        scenes = [{"scene_number": 1, "character_id": "a", "character_name": "Aarav", "expression": "curious"}]
        plan = plan_visuals(scenes, pillar="everyday_twist_fable", animation_style="mixed")
        self.assertEqual(plan[0]["duration_seconds"], 58.0)
        self.assertEqual(plan[0]["asset_source"], "procedural_local")
        self.assertTrue(check_character_consistency(scenes, characters)["passed"])
        bad = check_character_consistency([{**scenes[0], "character_id": "unknown"}], characters)
        self.assertFalse(bad["passed"])

    def test_audio_and_video_qa_reject_missing_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.mp4"
            self.assertFalse(check_audio(missing)["passed"])
            self.assertFalse(check_video(missing)["passed"])

    def test_provider_usage_tracks_attempts_without_cost_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            import src.cost_tracker as tracker
            usage_path = Path(directory) / "provider_usage.json"
            with patch.object(tracker, "USAGE_PATH", usage_path), patch.object(tracker, "OUTPUT_DIR", Path(directory)):
                record_provider_event("gemini", "test-model", True, __import__("time").monotonic())
                record_provider_event("groq", "test-model", False, __import__("time").monotonic())
                summary = usage_summary(usage_path)
            self.assertEqual(summary["requests"], 2)
            self.assertEqual(summary["failures"], 1)
            self.assertIsNone(summary["estimated_cost_usd"])

    def test_scene_checkpoint_reuses_approved_artifacts_and_enforces_retry_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory)
            scene = {"scene_number": 1, "character_id": "a", "voiceover": "hello"}
            cast = {"a": {"id": "a", "name": "Aarav"}}
            prepare_checkpoint(run_dir, 1, [scene], cast, retry_limit=1)
            video = run_dir / "scene.mp4"
            audio = run_dir / "scene.mp3"
            video.write_bytes(b"v" * 2000)
            audio.write_bytes(b"a" * 2000)
            mark_scene(run_dir, 1, 1, "rendering")
            mark_scene(run_dir, 1, 1, "approved", artifacts={"video": str(video), "audio": str(audio)})
            self.assertTrue(can_reuse_scene(run_dir, 1, 1, scene_fingerprint(scene, cast["a"]), [video, audio]))
            with self.assertRaises(RuntimeError):
                mark_scene(run_dir, 1, 1, "rendering")

    def test_advanced_media_and_visual_checks_are_measurable(self):
        fake = Mock(returncode=0, stderr="black_duration:1.2\nfreeze_duration:2.0\n", stdout="")
        with patch("src.quality.video_qa._filter_report", return_value=fake.stderr):
            self.assertFalse(detect_black_frames(Path("fixture.mp4"))["passed"])
            self.assertFalse(detect_frozen_frames(Path("fixture.mp4"))["passed"])
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "one.mp4"
            second = Path(directory) / "two.mp4"
            first.write_bytes(b"same" * 500)
            second.write_bytes(b"same" * 500)
            result = check_scene_outputs([first, second])
            self.assertIn("many_scene_outputs_same_size", result["issues"])
        self.assertFalse(validate_audio_video_sync(58.0, 54.0)["passed"])
        self.assertTrue(validate_audio_video_sync(58.0, 57.7)["passed"])

    def test_audio_analysis_reports_silence_and_clipping(self):
        fake = Mock(returncode=0, stderr="silence_duration: 3.1\nmax_volume: -0.0 dB\n", stdout="")
        with patch("src.quality.audio_qa.subprocess.run", return_value=fake):
            result = __import__("src.quality.audio_qa", fromlist=["analyze_audio"]).analyze_audio(Path("fixture.mp4"))
        self.assertIn("excessive_silence", result["issues"])
        self.assertIn("possible_clipping", result["issues"])

    def test_state_conflict_guard_refuses_to_guess(self):
        import agents.supabase_sync as sync
        with tempfile.TemporaryDirectory() as directory:
            conflict = Path(directory) / "studio_sync_conflict.json"
            conflict.write_text("{}", encoding="utf-8")
            with patch.object(sync, "STATE_CONFLICT_FILE", conflict), \
                 patch.object(sync, "get_supabase_config", return_value=("https://example.invalid", "secret")), \
                 patch.object(sync.requests, "get") as get:
                with self.assertRaises(RuntimeError):
                    sync.sync_studio_state_down()
            get.assert_not_called()

    def test_state_store_records_hashes_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.json")
            topic_digest = stable_hash("A topic")
            store.record_run({"run_id": "r1", "topic_hash": topic_digest, "script_hash": "s1"})
            value = json.loads((Path(directory) / "state.json").read_text(encoding="utf-8"))
            self.assertIn(topic_digest, value["used_topic_hashes"])
            self.assertIn("s1", value["used_script_hashes"])

    def test_hook_linter_rejects_over_sixty_seconds(self):
        result = lint_script(" ".join(["But"] + ["story"] * 200), minimum_seconds=1, maximum_seconds=60)
        self.assertFalse(result["passed"])
        self.assertIn("script_exceeds_60_seconds", result["issues"])

    def test_copyright_gate_rejects_invalid_dimensions_and_duration(self):
        result = validate_artifact(
            duration_seconds=60.1,
            width=1920,
            height=1080,
            license_records=[{"license": "local"}],
            script_hash="new",
            used_script_hashes=[],
            music_path=None,
            music_root=Path("music"),
        )
        self.assertFalse(result["passed"])
        self.assertIn("duration_over_60_seconds", result["issues"])
        self.assertIn("not_1080x1920", result["issues"])

    def test_auth_guard_reports_missing_youtube_credentials_without_network(self):
        with patch.dict(os.environ, {}, clear=True):
            result = check_youtube_credentials()
        self.assertFalse(result["passed"])
        self.assertEqual(len(result["missing"]), 3)

    def test_llm_router_falls_back_to_groq_without_network(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-groq", "OPENROUTER_API_KEY": ""}, clear=False), \
             patch("src.providers.llm_router.gemini_generate_content", side_effect=RuntimeError("401")), \
             patch("src.providers.llm_router._openai_compatible", return_value='{"topic":"fallback"}') as compatible:
            value, provider = generate_json("return JSON", required_keys=("topic",))
        self.assertEqual(value, {"topic": "fallback"})
        self.assertEqual(provider, "groq")
        self.assertEqual(compatible.call_count, 1)

    def test_provider_health_reports_models_without_exposing_keys(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "gemini-secret",
            "GROQ_API_KEY": "groq-secret",
            "OPENROUTER_API_KEY": "router-secret",
            "GEMINI_MODEL": "gemini-test",
            "GROQ_MODEL": "groq-test",
            "OPENROUTER_MODEL": "router-test",
        }, clear=False):
            info = provider_health.provider_configuration()
        self.assertEqual(info["order"], ["gemini", "groq", "openrouter"])
        self.assertEqual(info["missing"], [])
        self.assertNotIn("secret", json.dumps(info))

    def test_missing_keys_are_skipped_and_reported(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "", "OPENROUTER_API_KEY": ""}, clear=False):
            info = provider_health.provider_configuration()
        self.assertEqual(set(info["missing"]), {"gemini", "groq", "openrouter"})

    def test_invalid_provider_json_fails_without_leaking_credentials(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "groq-secret", "OPENROUTER_API_KEY": "router-secret"}, clear=False), \
             patch.object(llm_router, "gemini_generate_content", side_effect=RuntimeError("bad gemini")), \
             patch.object(llm_router, "_openai_compatible", side_effect=ValueError("invalid JSON groq-secret")):
            with self.assertRaisesRegex(RuntimeError, "All LLM providers failed") as raised:
                generate_json("return JSON", required_keys=("topic",))
        self.assertNotIn("groq-secret", str(raised.exception))

    def test_openai_compatible_provider_uses_configured_timeout(self):
        response = Mock()
        response.read.return_value = b'{"choices":[{"message":{"content":"{}"}}]}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        with patch.dict(os.environ, {"PROVIDER_TIMEOUT_SECONDS": "17"}, clear=False), \
             patch("src.providers.llm_router.urllib.request.urlopen", return_value=response) as urlopen:
            llm_router._openai_compatible("prompt", "https://example.test", "secret", "model")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 17.0)

    def test_tts_uses_configured_voice_and_validates_output(self):
        async def fake_edge(text, voice, rate, pitch, output, max_attempts=1):
            self.assertEqual(voice, "en-US-TestNeural")
            output.write_bytes(b"x" * 900)
            return "edge-tts:en-US-TestNeural"

        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"TTS_VOICE": "en-US-TestNeural"}, clear=False), \
             patch.object(tts_router, "edge_tts_once", side_effect=fake_edge):
            result = tts_router.synthesize("hello", Path(directory))
            self.assertTrue(Path(result["audio_path"]).exists())
        self.assertEqual(result["provider"], "edge-tts:en-US-TestNeural")

    def test_supervisor_runs_private_pipeline_in_order_with_mocks(self):
        import src.main_boss as boss

        events = []
        brief = BrainBrief(topic="Clock", angle="A twist", format_mode="everyday_twist_fable", content_pillar="everyday_twist_fable")
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.json")
            with patch.object(boss, "StateStore", return_value=store), \
                 patch.object(boss, "sync_studio_state_down"), \
                 patch.object(boss, "sync_studio_state_up"), \
                 patch.object(boss, "sync_run_to_supabase"), \
                 patch.object(boss, "check_youtube_credentials", return_value={"passed": True, "missing": []}), \
                 patch.object(boss, "select_brief", side_effect=lambda **_: events.append("script") or brief), \
                 patch.object(boss, "create_shorts_run", side_effect=lambda **_: events.append("render") or {"run_id": "integration-run"}), \
                 patch.object(boss, "judge_run", side_effect=lambda **_: events.append("qa") or {"winner": "take_1.mp4", "winner_score": 90, "winner_duration_sec": 58}), \
                 patch.object(boss, "check_video", return_value={"passed": True, "issues": [], "duration_seconds": 58}), \
                 patch.object(boss, "publish_run", side_effect=lambda **_: events.append("upload") or {"privacy_status": "private", "video_id": "video-1"}), \
                 patch.object(boss, "collect_analytics_snapshot", side_effect=lambda **_: events.append("analytics")), \
                 patch.object(boss, "emit_event"):
                self.assertEqual(boss.run_once("run-once", topic="Clock", run_id="integration-run"), 0)
        self.assertEqual(events, ["script", "render", "qa", "upload", "analytics"])

    def test_supervisor_resumes_from_rendered_checkpoint_without_duplicate_render_or_upload(self):
        import src.main_boss as boss

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output"
            run_dir = output / "resume-run"
            run_dir.mkdir(parents=True)
            brief = BrainBrief(topic="Resume", angle="Stored", format_mode="everyday_twist_fable", content_pillar="everyday_twist_fable")
            (run_dir / "run_meta.json").write_text(json.dumps({"run_id": "resume-run"}), encoding="utf-8")
            (run_dir / "decision.json").write_text(json.dumps({"winner": "take_1.mp4", "winner_score": 88, "winner_duration_sec": 58}), encoding="utf-8")
            store = StateStore(root / "state.json")
            store.record_run({"run_id": "resume-run", "stage": "rendered", "brief": brief.model_dump(), "topic": "Resume"})
            with patch.object(boss, "OUTPUT_DIR", output), \
                 patch.object(boss, "StateStore", return_value=store), \
                 patch.object(boss, "sync_studio_state_down"), \
                 patch.object(boss, "sync_studio_state_up"), \
                 patch.object(boss, "sync_run_to_supabase"), \
                 patch.object(boss, "create_shorts_run") as create, \
                 patch.object(boss, "judge_run", return_value={"winner": "take_1.mp4", "winner_score": 88, "winner_duration_sec": 58}) as judge, \
                 patch.object(boss, "check_video", return_value={"passed": True, "issues": [], "duration_seconds": 58}), \
                 patch.object(boss, "publish_run") as publish, \
                 patch.object(boss, "emit_event"):
                self.assertEqual(boss.run_once("dry-run", run_id="resume-run", niche="default"), 0)
            create.assert_not_called()
            judge.assert_called_once_with(run_dir="resume-run")
            publish.assert_not_called()

    def test_supervisor_reuses_research_checkpoint_and_stored_brief(self):
        import src.main_boss as boss

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output"
            run_dir = output / "research-run"
            run_dir.mkdir(parents=True)
            brief = BrainBrief(topic="Stored topic", angle="Stored angle", format_mode="everyday_twist_fable", content_pillar="everyday_twist_fable")
            (run_dir / "run_meta.json").write_text(json.dumps({"run_id": "research-run"}), encoding="utf-8")
            store = StateStore(root / "state.json")
            store.record_run({"run_id": "research-run", "stage": "researched", "brief": brief.model_dump(), "topic": "Stored topic"})
            with patch.object(boss, "OUTPUT_DIR", output), \
                 patch.object(boss, "StateStore", return_value=store), \
                 patch.object(boss, "sync_studio_state_down"), \
                 patch.object(boss, "sync_studio_state_up"), \
                 patch.object(boss, "sync_run_to_supabase"), \
                 patch.object(boss, "run_scout") as scout, \
                 patch.object(boss, "select_brief", return_value=brief) as select, \
                 patch.object(boss, "create_shorts_run", return_value={"run_id": "research-run"}), \
                 patch.object(boss, "judge_run", return_value={"winner": "take_1.mp4", "winner_score": 88, "winner_duration_sec": 58}), \
                 patch.object(boss, "check_video", return_value={"passed": True, "issues": [], "duration_seconds": 58}), \
                 patch.object(boss, "emit_event"):
                self.assertEqual(boss.run_once("dry-run", run_id="research-run"), 0)
            scout.assert_not_called()
            select.assert_called_once()

    def test_video_qa_failure_stops_before_upload_and_records_failure(self):
        import src.main_boss as boss

        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.json")
            brief = BrainBrief(topic="QA", angle="Failure", format_mode="everyday_twist_fable", content_pillar="everyday_twist_fable")
            with patch.object(boss, "StateStore", return_value=store), \
                 patch.object(boss, "sync_studio_state_down"), \
                 patch.object(boss, "check_youtube_credentials", return_value={"passed": True, "missing": []}), \
                 patch.object(boss, "select_brief", return_value=brief), \
                 patch.object(boss, "create_shorts_run", return_value={"run_id": "qa-run"}), \
                 patch.object(boss, "judge_run", return_value={"winner": "take_1.mp4", "winner_score": 88, "winner_duration_sec": 58}), \
                 patch.object(boss, "check_video", return_value={"passed": False, "issues": ["duration_over_60_seconds"]}), \
                 patch.object(boss, "publish_run") as publish, \
                 patch.object(boss, "emit_event"):
                with self.assertRaises(RuntimeError):
                    boss.run_once("run-once", topic="QA", run_id="qa-run")
            publish.assert_not_called()
            record = next(item for item in store.load()["runs"] if item["run_id"] == "qa-run")
            self.assertEqual(record["stage"], "failed")


if __name__ == "__main__":
    unittest.main()

