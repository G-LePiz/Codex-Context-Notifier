"""UIA recovery must warm an element, never a previous response."""
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

TRAY = Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray"


class PrimeTests(unittest.TestCase):
    def test_only_replace_timed_out_default_helper(self):
        probe = runpy.run_path(str(TRAY/"snapshot.py"))["WindowProbe"]
        for script,miss in [(None,"timeout"),(None,"cooldown"),("custom","timeout")]:
            p = probe(script)
            p.start = Mock()
            p.miss = miss
            p.after_reply()
            p.process = Mock()
            p.after_reply()
            if script is None and miss == "timeout":
                p.start.assert_called_once_with(prime=True)
            else:
                p.start.assert_not_called()

    @unittest.skipUnless(sys.platform=="win32","Windows")
    def test_prime_requires_live_header_on_same_window(self):
        selection = runpy.run_path(str(TRAY/"window_selection.py"))["Selection"]
        for original,same in [(True,True),(True,False),(False,True)]:
            state = selection(None)
            find = Mock(side_effect=[12,13])
            active = Mock(return_value={"header":"current"})
            cls = "text-conversation-title conversation-header-control" if original else "sidebar-item"
            window = Mock(return_value=1)
            with patch.dict(state.read.__globals__,codex_window=window,find_row=find,
                            prop=lambda *_:cls,active_row=active,invoke=Mock()):
                state.prime()
                active.assert_not_called()
                window.return_value = 1 if same else 2
                self.assertEqual(state.read(),{"header":"current"})
                active.assert_called_once_with(12 if same and original else 13)
                state.clear()
