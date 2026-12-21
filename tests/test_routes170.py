"""Keep recovery and persistence provenance separate, even on replay."""
import runpy
import time
import unittest
import test_resync162 as fixture

core = fixture.advice.core
stats = runpy.run_path(str(fixture.advice.PLUGINS/"context-notifier/hooks/usage_stats.py"))


class Routes(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.TrayRecovery()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def event(self, name):
        fx = self.fx
        e = dict(session_id=fx.sid,turn_id="first",hook_event_name=name,
                 cwd=str(fx.fx.home),transcript_path=str(fx.path))
        if name=="UserPromptSubmit":
            e.update(prompt="검증해 줘.",model="gpt-6.3-astra")
        core["notify"]["handle"](e,fx.fx.data,fx.fx.home)

    def check(self, origin, writer):
        self.event("Stop")
        self.fx.repair()
        self.assertEqual(self.fx.db.execute("SELECT origin,writer FROM recommendation_routes").fetchall(),
                         [(origin,writer)])
        rows = stats["performance_records"](core["archive"],self.fx.fx.data,int(time.time()))
        record = rows[core["turn_key"](self.fx.sid,"first")]
        self.assertEqual(record[5:],(origin,writer))
        report = stats["performance"]([(record,"Astra Medium","Astra Medium"),
                                        (record[:5],"Astra Medium","Astra High")])
        self.assertIn("미기록 1", " ".join(report))
        self.assertNotIn(self.fx.sid, " ".join(report))

    def test_submit_stop(self):
        self.event("UserPromptSubmit")
        self.check("submit","stop")

    def test_tool_recovery_tray_write(self):
        self.event("PreToolUse")
        self.fx.write(True)
        self.fx.repair()
        self.check("tool","tray")

    def test_tray_recovery_stop_write(self):
        self.fx.repair()
        self.check("tray","stop")

    def test_stop_alone(self):
        self.check("stop","stop")
