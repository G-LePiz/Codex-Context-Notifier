"""No access to real Windows login keys, links or tray signals."""
import ctypes
import runpy
import sys
import unittest
import uuid
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]/"plugins/context-notifier-tray"


@unittest.skipUnless(sys.platform == "win32", "Windows tray")
class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.m = runpy.run_path(str(ROOT/"manager.py"))["launch_state"].__globals__
        self.reg = {}
        api = Mock(KEY_QUERY_VALUE=1,KEY_SET_VALUE=2)
        api.OpenKey.side_effect = lambda hive,path,*args:nullcontext(path)
        def read(path,name):
            if path not in self.reg:
                raise FileNotFoundError
            return self.reg[path],1
        api.QueryValueEx.side_effect=read
        api.SetValueEx.side_effect=lambda path,name,flags,kind,value:self.reg.update({path:value})
        api.DeleteValue.side_effect=lambda path,name:self.reg.pop(path)
        fake=patch.dict(sys.modules,winreg=api)
        fake.start()
        self.addCleanup(fake.stop)
        self.state=self.m["launch_state"]
        self.key=self.m["RUN_KEY"]

    def test_first_run_disable_and_repair(self):
        self.assertEqual("ok",self.state(first=True))
        self.assertIn("--background",self.reg[self.key])
        self.reg[self.key]="old location"
        self.assertEqual("stale",self.state())
        self.assertEqual("ok",self.state(repair=True))
        self.m["startup"](False)
        self.assertEqual("off",self.state(repair=True))
        self.assertFalse(self.reg)

    def test_respect_disabled(self):
        self.reg[r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"]=bytes([3])
        self.assertEqual("blocked",self.state(first=True))
        self.assertEqual("blocked",self.state(repair=True))
        self.assertNotIn(self.key,self.reg)

    def test_duplicate_signal(self):
        show=runpy.run_path(str(ROOT/"tray.pyw"))["show_existing"]
        name="Local\\Test-"+uuid.uuid4().hex
        self.assertFalse(show(name))
        k=ctypes.windll.kernel32
        k.CreateEventW.restype=ctypes.c_void_p
        event=ctypes.c_void_p(k.CreateEventW(None,False,False,name))
        self.assertTrue(event)
        try:
            self.assertTrue(show(name))
            self.assertEqual(0,k.WaitForSingleObject(event,1000))
            self.assertEqual(258,k.WaitForSingleObject(event,0))
        finally:
            k.CloseHandle(event)
