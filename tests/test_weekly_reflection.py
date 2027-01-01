import unittest
from unittest.mock import patch

import src.weekly_reflector as reflector


class WeeklyReflectionTests(unittest.TestCase):
    def test_collects_then_reflects_then_syncs(self):
        events = []
        with patch.object(reflector, "sync_studio_state_down", side_effect=lambda: events.append("pull")), \
             patch.object(reflector, "load_channel_config", return_value=None), \
             patch.object(reflector, "collect_analytics_snapshot", side_effect=lambda **k: events.append("analytics")), \
             patch.object(reflector, "reflect", side_effect=lambda: events.append("reflect")), \
             patch.object(reflector, "sync_studio_state_up", side_effect=lambda: events.append("push") or {}):
            self.assertEqual(reflector.run_reflection(analyze=True), 0)
        self.assertEqual(events, ["pull", "analytics", "reflect", "push"])

    def test_sync_failure_is_reported(self):
        with patch.object(reflector, "sync_studio_state_down"), \
             patch.object(reflector, "reflect"), \
             patch.object(reflector, "sync_studio_state_up", return_value={"lessons_learned": False}):
            with self.assertRaisesRegex(RuntimeError, "lessons_learned"):
                reflector.run_reflection()
