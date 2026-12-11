import concurrent.futures
import json
import os
from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from uuid import uuid4

HOOKS = Path(__file__).resolve().parents[1] / "plugins/context-notifier/hooks"
policy = runpy.run_path(str(HOOKS / "archive_policy.py"))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.data = self.home / "plugin data"
        self.session = str(uuid4())
        self.old = int(time.time()) - 31 * 86400
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db, db:
            db.executescript("""CREATE TABLE threads(id, created_at, updated_at, recency_at,
                archived, is_pinned, attached_thread_parent_id);
                CREATE TABLE thread_spawn_edges(parent_thread_id, child_thread_id);""")
        with closing(sqlite3.connect(self.home / "goals_1.sqlite")) as db, db:
            db.execute("CREATE TABLE thread_goals(thread_id, status)")

    def chat(self, *, age=None, pinned=0, parent=None, chat_id=None):
        chat_id = chat_id or str(uuid4())
        stamp = self.old if age is None else age
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db, db:
            db.execute("INSERT INTO threads VALUES(?,?,?,?,0,?,?)",
                       (chat_id, stamp, stamp, stamp, pinned, parent))
        return chat_id

    def fire(self, prompt):
        event = {"hook_event_name": "UserPromptSubmit", "session_id": self.session,
                 "prompt": prompt, "cwd": str(self.home)}
        proc = subprocess.run([sys.executable, "-I", HOOKS / "notify.py"],
                              env=os.environ | {"CODEX_HOME": str(self.home), "PLUGIN_DATA": str(self.data)},
                              check=True, capture_output=True, input=json.dumps(event).encode())
        return json.loads(proc.stdout) if proc.stdout else {}

    def yesterday(self):
        with closing(sqlite3.connect(self.data / "archive.sqlite3")) as db, db:
            db.execute("UPDATE policy SET day=?", ((date.today() - timedelta(days=1)).isoformat(),))

    def test_commands_and_daily_dispatch(self):
        self.chat()
        self.assertIn("오늘은 보관하지", self.fire("안녕")["systemMessage"])
        self.assertEqual(self.fire("안녕"), {})
        self.yesterday()
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            replies = list(pool.map(self.fire, ["계속"] * 3))
        tasks = [r["hookSpecificOutput"]["additionalContext"] for r in replies if r]
        self.assertEqual(len(tasks), 1)
        self.assertIn("archiveIdleChats", tasks[0])
        with closing(sqlite3.connect(self.data / "archive.sqlite3")) as db, db:
            permit = db.execute("SELECT permit FROM policy").fetchone()[0]
        self.assertIn("껐습니다", self.fire("자동 보관 끄기")["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(policy["eligible_now"](self.data, self.home, self.session, permit), {})
        self.yesterday()
        self.assertEqual(self.fire("계속"), {})
        self.assertIn("켜져 있습니다", self.fire("자동 보관 켜기")["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.fire("계속"), {})

    def test_cutoff_and_protected_descendants(self):
        cutoff = self.old
        standalone = self.chat(age=cutoff)
        parent = self.chat()
        child = self.chat(parent=parent)
        self.chat(age=cutoff + 1)
        self.chat(pinned=1)
        self.chat(chat_id=self.session)
        active = self.chat()
        with closing(sqlite3.connect(self.home / "goals_1.sqlite")) as db, db:
            db.execute("INSERT INTO thread_goals VALUES(?, 'active')", (active,))
        self.assertEqual(policy["groups"](self.home, self.session, cutoff),
                         {standalone:[standalone], parent:sorted([parent, child])})
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db, db:
            db.execute("INSERT INTO thread_spawn_edges VALUES(?,?)", (child, active))
        self.assertEqual(policy["groups"](self.home, self.session, cutoff), {standalone:[standalone]})


if __name__ == "__main__":
    unittest.main()
