import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agents.analyst_community import _draft_replies_with_gemini
from agents.config import load_channel_config, record_quota_usage
from agents.creator import _pick_story_package
from agents.storage import write_json


class ReliabilityTests(unittest.TestCase):
    @patch("agents.creator.gemini_generate_content")
    def test_generated_takes_are_numbered_and_match_spoken_scenes(self, generate):
        cfg = load_channel_config().model_copy(update={"takes_per_short": 2})
        take = {"take_number": 1, "style": "test", "title": "Clock", "description": "Story",
                "hook": "Listen", "narration": "Different text", "scenes": [
                    {"scene_number": i, "character_id": "a", "voiceover": f"Line {i}"}
                    for i in range(1, 5)]}
        generate.return_value = json.dumps({"topic": "Clock", "angle": "Mystery", "takes": [take, take]})
        cast = [{"id": "a", "name": "Aarav", "age_group": "kid", "gender": "male", "role": "lead"}]
        package = _pick_story_package(cfg, {}, "Clock", cast)
        self.assertEqual([t.take_number for t in package.takes], [1, 2])
        self.assertEqual(package.takes[0].narration, "Line 1 Line 2 Line 3 Line 4")

    def test_failed_write_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            write_json(path, {"old": True})
            with self.assertRaises(TypeError):
                write_json(path, {"invalid": object()})
            self.assertEqual(json.loads(path.read_text()), {"old": True})
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_parallel_quota_updates_are_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "quota.json"
            with patch("agents.config.QUOTA_LOG_PATH", path):
                with ThreadPoolExecutor(max_workers=4) as pool:
                    list(pool.map(lambda _: record_quota_usage("test", 1), range(20)))
            days = json.loads(path.read_text())["days"]
            self.assertEqual(sum(day["units_used"] for day in days.values()), 20)

    @patch("agents.analyst_community._draft_reply_batch", side_effect=lambda cfg, batch: {
        c["comment_id"]: "draft" for c in batch
    })
    def test_all_comments_are_batched(self, batch):
        comments = [{"comment_id": str(i)} for i in range(31)]
        self.assertEqual(len(_draft_replies_with_gemini(None, comments)), 31)
        self.assertEqual([len(call.args[1]) for call in batch.call_args_list], [15, 15, 1])


if __name__ == "__main__":
    unittest.main()
