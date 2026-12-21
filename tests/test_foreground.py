import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock


@unittest.skipUnless(sys.platform == "win32", "Windows")
class ForegroundTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "plugins/context-notifier-tray/window_selection.py"
        spec = importlib.util.spec_from_file_location("probe", path)
        self.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.probe)
        self.user = self.probe.user = Mock()
        kernel = self.probe.kernel = Mock()
        kernel.OpenProcess.return_value = 7
        kernel.QueryFullProcessImageNameW.side_effect = lambda _, flags, buf, size: setattr(buf, "value", r"C:\WindowsApps\OpenAI.Codex_1\app\Codex.exe") or True
        self.user.GetClassNameW.side_effect = lambda h, buf, size: setattr(buf, "value", "Chrome_WidgetWin_1")
        self.user.IsIconic.return_value = False
        self.user.EnumWindows.side_effect = lambda visit, _: [visit(i, 0) for i in (1, 2)]
        self.probe.cloaked = lambda h: False

    def test_stable_focus(self):
        self.user.GetForegroundWindow.return_value = 2
        self.assertEqual(self.probe.codex_window(), 2)
        self.user.EnumWindows.assert_not_called()
        self.probe.kernel.CloseHandle.assert_called_once()

    def test_focus_changed(self):
        self.user.GetForegroundWindow.side_effect = [1, 2, 2]
        self.assertEqual(self.probe.codex_window(), 2)
        self.user.EnumWindows.assert_called_once()

    def test_hidden_and_ambiguous(self):
        self.user.GetForegroundWindow.return_value = 3
        self.probe.cloaked = lambda h: h == 3
        self.assertIsNone(self.probe.codex_window())
        self.probe.cloaked = lambda h: h != 1
        self.assertEqual(self.probe.codex_window(), 1)
