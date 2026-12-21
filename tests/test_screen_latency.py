import runpy
import os
from unittest.mock import Mock, patch
import unittest
from pathlib import Path


class ScreenLatency(unittest.TestCase):
    def test_complete_answer_after_deadline_is_discarded(self):
        path = Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray/snapshot.py"
        probe = runpy.run_path(str(path))["WindowProbe"]()
        proc = probe.process = Mock()
        proc.poll.return_value = None
        proc.stdout.readline.return_value = b'{"header":"late"}\n'
        clock = Mock()
        clock.monotonic.side_effect = [0, 0, 0, 1.6, 1.6]
        with patch.dict(os.environ, CONTEXT_NOTIFIER_SYNTHETIC="0"), patch("threading.Timer"), \
                patch.dict(probe.__call__.__globals__, time=clock, sys=Mock(platform="win32")):
            self.assertIsNone(probe())
        self.assertEqual(probe.miss, "timeout")
        self.assertIsNone(probe.process)
        self.assertEqual(list(probe.durations), [1600])
        proc.kill.assert_called_once()

    def test_bounded_window_and_nearest_rank(self):
        path = Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray/snapshot.py"
        api = runpy.run_path(str(path))
        values = api["WindowProbe"]().durations
        summary = api["latency_summary"]
        self.assertEqual(summary(values), "")
        values.extend([9999]*5 + list(range(1,101)))
        self.assertEqual(len(values), 100)
        self.assertIn("95백분위 95ms", summary(values))
        self.assertIn("평균 100ms", summary([1,199]))
        self.assertIn("95백분위 1500ms", summary([1500]))
