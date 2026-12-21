"""Verified recovered turns may be absent from the recent input list."""
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
import unittest
import test_model_advice as advice


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.fx = advice.AdviceTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.options(suggest=True)
        self.sid = self.fx.ids[0]
        self.path = self.fx.home / "sessions" / (self.sid+".jsonl")
        self.fx.sample("foreground",1)

    def hook(self, turn, hook="PreToolUse", large=False):
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            ("session_meta",dict(id=self.sid)),
            ("event_msg",dict(type="task_started",turn_id=turn)),
            ("turn_context",dict(turn_id=turn,model="gpt-6.3-astra",effort="medium")),
            ("event_msg",dict(type="item_completed",thread_id=self.sid,turn_id=turn,
                item=dict(type="UserMessage",content=[dict(type="text",text="검증해 줘.")])))]
        if large:
            rows.append(("response_item",dict(output="x"*(1024*1024+500))))
        self.path.write_bytes(b"".join((json.dumps(dict(timestamp=now,type=k,payload=v))+"\n").encode() for k,v in rows))
        advice.core["notify"]["handle"](dict(hook_event_name=hook,session_id=self.sid,turn_id=turn,
            cwd=str(self.fx.home),transcript_path=str(self.path)),self.fx.data,self.fx.home)

    def test_new_and_rapid_verified_turns_do_not_steal_selection(self):
        self.hook("first")
        with closing(sqlite3.connect(self.fx.data/"notifications.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT turn FROM advice_turn WHERE session=?",(self.sid,)).fetchone(),("first",))
            self.hook("second")
            self.assertEqual(db.execute("SELECT turn FROM advice_turn WHERE session=?",(self.sid,)).fetchone(),("second",))
            self.assertEqual(db.execute("SELECT session FROM tray_input").fetchone(),(self.fx.ids[1],))

    def test_long_tool_output_stop(self):
        self.hook("long","Stop",True)
        with closing(sqlite3.connect(self.fx.data/"notifications.sqlite3")) as db:
            key = advice.core["turn_key"](self.sid,"long")
            self.assertEqual(db.execute("SELECT turn_hash FROM recommendation_log").fetchall(),[(key,)])
