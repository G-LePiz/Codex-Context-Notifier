"""Tray-side repair after missing input and completion hooks."""
from datetime import datetime,timezone
import json
import runpy
import sqlite3
import unittest

import test_model_advice as advice

sync = runpy.run_path(str(advice.PLUGINS/"context-notifier/hooks/resync.py"))["sync"]


class TrayRecovery(unittest.TestCase):
    def setUp(self):
        self.fx = advice.AdviceTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.options(suggest=True)
        self.sid,self.other = self.fx.ids
        self.fx.sample("foreground",1)
        self.db = sqlite3.connect(self.fx.data/"notifications.sqlite3")
        self.addCleanup(self.db.close)
        self.path = self.fx.home/"sessions"/(self.sid+".jsonl")
        self.write()

    def write(self, complete=False):
        now = datetime.now(timezone.utc).isoformat()
        rows = [("session_meta",dict(id=self.sid)),
                ("event_msg",dict(type="task_started",turn_id="first")),
                ("turn_context",dict(turn_id="first",model="gpt-6.3-astra",effort="medium")),
                ("event_msg",dict(type="item_completed",thread_id=self.sid,turn_id="first",
                 item=dict(type="UserMessage",content=[dict(type="text",text="검증해 줘.")])))]
        if complete:
            rows.append(("event_msg",dict(type="task_complete",turn_id="first")))
        self.path.write_bytes(b"".join((json.dumps(dict(timestamp=now,type=k,payload=v))+"\n").encode() for k,v in rows))

    def repair(self,visible=False):
        return sync(self.fx.home,self.fx.data,self.sid,visible)

    def test_recover_then_complete_once(self):
        result = self.repair()
        self.assertTrue(result["recovered"],result)
        self.assertFalse(result["saved"])
        self.assertEqual(self.repair()["reason"],"unchanged")
        self.assertTrue(self.repair(True)["promoted"])
        self.write(True)
        self.assertTrue(self.repair()["saved"])
        self.assertFalse(self.repair()["saved"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM recommendation_log").fetchone(),(1,))

    def test_newer_input_and_completed_background(self):
        self.fx.sample("newer",1)
        self.assertFalse(self.repair(True)["promoted"])
        self.write(True)
        self.assertTrue(self.repair(True)["saved"])
        self.assertEqual(self.db.execute("SELECT session FROM tray_input").fetchone(),(self.other,))

    def test_real_tray_pipe_and_isolated_hook_history(self):
        import os, sys, subprocess
        from unittest.mock import patch
        tray = advice.PLUGINS/"context-notifier-tray"
        core = advice.PLUGINS/"context-notifier"
        health = runpy.run_path(str(core/"hooks/health.py"))
        trace = runpy.run_path(str(tray/"sync_worker.py"))["history"]
        with patch.dict(os.environ, CONTEXT_NOTIFIER_HEALTH="1"):
            self.assertTrue(health["record"](self.fx.data,"Stop",None,
                {"session_id":self.sid,"turn_id":"secret-turn"}))
        self.assertIn("종료",trace(self.fx.data,self.sid))
        self.assertEqual("",trace(self.fx.data,self.other))
        with sqlite3.connect(self.fx.data/"health.sqlite3") as db:
            dump = "".join(db.iterdump())
        db.close()
        self.assertNotIn(self.sid,dump)
        self.assertNotIn("secret-turn",dump)
        env = dict(os.environ,CODEX_HOME=str(self.fx.home))
        env.pop("CONTEXT_NOTIFIER_SYNTHETIC",None)
        cmd = [sys.executable,"-I","-B",str(tray/"snapshot.py"),str(core/"dashboard.py")]
        def read(*args):
            p = subprocess.run(cmd+list(args),input=(self.sid+"\n").encode(),env=env,
                               timeout=25,check=True,capture_output=True)
            return json.loads(p.stdout)["current"]
        self.assertFalse(read().get("advice"))
        read("--tray-sync")
        sample = read()
        self.assertTrue(sample.get("adviceRecovered"),sample.get("adviceStatus"))
        self.write(True)
        read("--tray-sync")
        self.assertEqual(self.db.execute("SELECT count(*) FROM recommendation_log").fetchone(),(1,))
