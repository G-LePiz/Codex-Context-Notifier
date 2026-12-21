"""Isolated UI Automation observations. Never inspect the user's desktop."""
import ctypes
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform=="win32","Windows UI Automation")
class WindowSelectionTests(unittest.TestCase):
    def setUp(self):
        script=Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray/window_selection.py"
        self.reader=runpy.run_path(str(script))["Selection"](None)
        self.api=self.reader.read.__globals__

    def test_transient_failure_retries_once_on_same_window(self):
        find=Mock(side_effect=[OSError(),123])
        with patch.dict(self.api,codex_window=lambda:1,find_row=find,
                        active_row=lambda _:{"header":"A"},invoke=Mock()):
            self.assertEqual(self.reader.read(),{"header":"A"})
            self.assertEqual(find.call_count,2)
            self.reader.clear()
            find.side_effect=[ValueError(),OSError()]
            self.assertIsNone(self.reader.read())
            self.assertEqual(self.reader.miss,"uia")
            self.assertEqual(find.call_count,4)

    def test_ambiguous_or_switched_window_does_not_retry(self):
        for result,code in [(None,"element"),(OSError(),"window"),(123,"window")]:
            find=Mock(side_effect=[result])
            with patch.dict(self.api,codex_window=Mock(side_effect=[1,2]),find_row=find,
                            active_row=lambda _:{"header":"A"},invoke=Mock()):
                self.assertIsNone(self.reader.read())
                self.assertEqual(self.reader.miss,code)
                self.assertIsNone(self.reader.row)
                find.assert_called_once()

    def test_offscreen_and_changing_labels_are_rejected(self):
        for classes in ("text-conversation-title conversation-header-control",
                        "sidebar-item sidebar-thread-selected"):
            for visible in (True,False):
                labels=iter(["A","B"] if visible else ["A","A"])
                def prop(_,key,cached):
                    if key==self.api["CLASS"]:
                        return classes
                    return "current=page" if key==self.api["ARIA"] else next(labels)
                with patch.dict(self.api,prop=prop,visible=lambda _:visible):
                    self.assertIsNone(self.api["active_row"](1))

    def test_cloaked_requires_successful_dwm_result(self):
        for result,value,expected in [(0,1,True),(0,0,False),(-1,1,False)]:
            def query(hwnd,key,out,size):
                ctypes.cast(out,ctypes.POINTER(ctypes.wintypes.DWORD))[0]=value
                return result
            with patch.dict(self.api,dwm=Mock(DwmGetWindowAttribute=query)):
                self.assertEqual(self.api["cloaked"](1),expected)
