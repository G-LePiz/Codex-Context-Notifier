"""Verify that prompt recovery and history respect both conversation and turn."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sqlite3
import unittest

fixtures = runpy.run_path(str(Path(__file__).with_name("test_model_advice.py")))
core = fixtures["core"]


class MultiChatHistoryTests(unittest.TestCase):
    setUp = fixtures["AdviceTests"].setUp
    options = fixtures["AdviceTests"].options
    sample = fixtures["AdviceTests"].sample

    def write(self, sid, owner, turn, prompt):
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            ("session_meta", dict(id=sid)),
            ("event_msg", dict(type="task_started", turn_id=turn)),
            ("turn_context", dict(turn_id=turn, model="gpt-6.3-astra", effort="medium")),
            ("event_msg", dict(type="item_completed", thread_id=owner, turn_id=turn,
                               item=dict(type="UserMessage", content=[dict(type="text", text=prompt)]))),
        ]
        path = self.home / "sessions" / (sid + ".jsonl")
        path.write_text("".join(json.dumps(dict(timestamp=now, type=k, payload=v)) + "\n"
                                for k, v in rows), encoding="utf8")

    def hook(self, sid, turn, name="Stop", prompt=None):
        event = dict(hook_event_name=name, session_id=sid, turn_id=turn,
                     cwd=str(self.home), transcript_path=str(self.home / "sessions" / (sid + ".jsonl")))
        if prompt:
            event.update(prompt=prompt, model="gpt-6.3-astra")
        core["notify"]["handle"](event, self.data, self.home)

    def db(self):
        return closing(sqlite3.connect(self.data / "notifications.sqlite3"))

    def test_identical_turn_ids_in_different_threads(self):
        self.options(suggest=True)
        a, b = self.ids
        turn = "shared-turn-key"
        expected = {}
        for sid, prompt in [(a, "세 줄 요약"), (b, "정상적으로 동작하는지 확인해 줘.")]:
            self.write(sid, sid, turn, prompt)
            self.hook(sid, turn, "UserPromptSubmit", prompt)
            d = self.sample(index=self.ids.index(sid))
            self.assertTrue(d.get("advice"))
            expected[core["turn_key"](sid, turn)] = (d["advice"], d["adviceTask"])
        self.assertEqual(len(expected), 2)
        self.assertEqual(len({task for _, task in expected.values()}), 2)
        for sid in [b, a, b, a]:
            self.hook(sid, turn)
        with self.db() as db:
            rows = db.execute("SELECT turn_hash, choice, task FROM recommendation_log "
                              "JOIN recommendation_metrics USING(turn_hash)").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual({h: (choice, task) for h, choice, task in rows}, expected)
            self.assertEqual(db.execute("SELECT session FROM tray_input").fetchone(), (b,))

    def test_foreign_message_rejected_then_repaired_without_stealing_input(self):
        self.options(suggest=True)
        a, b = self.ids
        self.sample("세 줄 요약")
        self.sample("세 줄 요약", 1)
        with self.db() as db, db:
            db.execute("UPDATE advice_context SET stamp=stamp-100 WHERE session=?", (a,))
        turn = "late-turn"
        key = core["turn_key"](a, turn)
        prompt = "정상적으로 동작하는지 확인해 줘."
        self.write(a, b, turn, prompt)
        self.hook(a, turn, "PreToolUse")
        self.hook(a, turn)
        d = self.sample()
        self.assertFalse(d.get("advice"))
        self.assertIn("대화 ID 불일치", d["adviceStatus"])
        with self.db() as db:
            self.assertEqual(db.execute("SELECT turn_hash, reason FROM recommendation_gaps").fetchall(), [(key,"session")])
        self.write(a, a, turn, prompt)
        self.hook(a, turn)
        self.hook(a, turn)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT turn_hash FROM recommendation_log").fetchall(), [(key,)])
            self.assertEqual(db.execute("SELECT turn_hash FROM recommendation_gaps").fetchall(), [])
            self.assertEqual(db.execute("SELECT session FROM tray_input").fetchone(), (b,))
