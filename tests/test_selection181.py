"""A cached accessibility heading cannot confirm its own stale title."""
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/context-notifier-tray"


@unittest.skipUnless(sys.platform == "win32", "Windows UIA")
class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.reader = runpy.run_path(str(PLUGIN / "window_selection.py"))["Selection"](None)
        self.api = self.reader.read.__globals__

    def test_detached_heading_requires_an_independent_second_probe(self):
        find = Mock(side_effect=[10, 11, 12])
        with patch.dict(self.api, codex_window=lambda: 1, find_row=find, invoke=Mock(),
                        active_row=lambda row: {"header": "old" if row == 10 else "current"}):
            self.assertEqual(self.reader.read(), {"header": "old"})
            for _ in range(8):
                self.assertEqual(self.reader.read(), {"header": "current"})
            self.assertEqual(find.call_count, 3)
            self.reader.clear()

    def test_ambiguous_recheck_does_not_confirm_cached_heading(self):
        with patch.dict(self.api, codex_window=lambda: 1, find_row=Mock(side_effect=[10, None]),
                        invoke=Mock(), active_row=lambda _: {"header": "old"}):
            self.assertEqual(self.reader.read(), {"header": "old"})
            self.assertIsNone(self.reader.read())
            self.assertIsNone(self.reader.row)

    def test_tray_focus_preserves_last_foreground_window(self):
        user = Mock()
        user.GetForegroundWindow.return_value = None
        def enumerate_windows(visit, _):
            visit(2, 0)
            visit(3, 0)
        user.EnumWindows.side_effect = enumerate_windows
        # Exercise the final selection rule with the same class/path checks
        # as production by mocking only the OS boundaries.
        def window_class(_, buf, size):
            buf.value = "Chrome_WidgetWin_1"
        def path(_, flags, buf, size):
            buf.value = "C:/WindowsApps/OpenAI.Codex_1/app/Codex.exe"
            return True
        user.GetClassNameW.side_effect = window_class
        user.IsIconic.side_effect = lambda h: h.value == 1
        kernel = Mock()
        kernel.OpenProcess.return_value = 100
        kernel.QueryFullProcessImageNameW.side_effect = path
        with patch.dict(self.api, user=user, kernel=kernel, cloaked=lambda _: False, _last_front=2):
            window = self.api["codex_window"]
            self.assertEqual(window(), 2)
            user.EnumWindows.side_effect = lambda visit, _: visit(3, 0)
            self.api["_last_front"] = 1
            self.assertIsNone(window())
            user.IsWindow.return_value = False
            self.assertEqual(window(), 3)
