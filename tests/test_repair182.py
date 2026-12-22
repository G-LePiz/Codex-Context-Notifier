"""Recover a live turn even after long tool output without saving it early."""
from datetime import datetime, timezone
import json
import unittest

import test_resync162 as fixtures


class Recovery(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.TrayRecovery()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def append(self, kind, **payload):
        row = dict(timestamp=datetime.now(timezone.utc).isoformat(),
                   type="event_msg", payload=dict(type=kind, **payload))
        with self.fx.path.open("ab") as file:
            file.write(json.dumps(row).encode()+b"\n")

    def test_large_tool_output(self):
        self.append("exec_command_end", output="."*(1024*1024+512))
        first = self.fx.repair()
        self.assertTrue(first["recovered"], first)
        self.assertFalse(first["saved"])
        self.append("task_complete", turn_id="first")
        self.assertTrue(self.fx.repair()["saved"])
        self.assertFalse(self.fx.repair()["saved"])
        self.assertEqual(self.fx.db.execute("SELECT count(*) FROM recommendation_log").fetchone(), (1,))

    def test_conflicting_completions(self):
        self.fx.write(True)
        self.append("task_complete", turn_id="another")
        self.assertEqual(self.fx.repair()["reason"], "unverified")
