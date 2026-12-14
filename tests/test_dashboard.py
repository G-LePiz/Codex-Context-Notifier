import json
import runpy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/context-notifier"
module = runpy.run_path(str(PLUGIN / "dashboard.py"))
dashboard = module["dashboard"]
read = module["read_setting"]
save = module["save_setting"]
KEY = module["KEY"]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.data = self.home / "data"
        self.data.mkdir()
        self.config = self.home / "config.toml"

    def test_set_update_clear(self):
        self.config.write_bytes(b'# hello\r\n[profiles.work]\r\nmodel_auto_compact_token_limit = 40000\r\n')
        for value in [150000, 100000, None]:
            save(self.home, read(self.home)[0], value, 258400)
            raw, current = read(self.home)
            self.assertEqual(current, value)
            self.assertIn(b'# hello\r\n[profiles.work]\r\nmodel_auto_compact_token_limit = 40000', raw)

    def test_guardrails(self):
        raw = b'model_auto_compact_token_limit = 123456 # preserve\n'
        self.config.write_bytes(raw)
        for value in [0, True, 9000, 300000]:
            with self.assertRaises(ValueError):
                save(self.home, raw, value, 258400)
        self.assertEqual(read(self.home)[0], raw)
        self.config.write_bytes(raw + b'# changed\n')
        with self.assertRaises(ValueError):
            save(self.home, raw, 100000, 258400)
        self.assertEqual(read(self.home)[1], 123456)
        save(self.home, read(self.home)[0], None, 258400)
        self.assertIn(b'# preserve', self.config.read_bytes())

    def test_select_and_protect(self):
        self.assertEqual(dashboard(self.home, self.data), ([], {}))
        sessions = self.home / "sessions"
        sessions.mkdir()
        ids = [str(uuid4()) for _ in range(5)]
        with closing(sqlite3.connect(self.home / "state_1.sqlite")) as meta, \
             closing(sqlite3.connect(self.data / "notifications.sqlite3")) as db:
            meta.execute("CREATE TABLE threads(id, creator_account_id, creator_user_id, archived, name, title, rollout_path, cwd, model)")
            db.execute("CREATE TABLE tray_recent(session TEXT UNIQUE)")
            db.execute("CREATE TABLE cycles(session, warned, offset)")
            for i, sid in enumerate(ids):
                path = (self.home if i==1 else sessions) / (sid + ".jsonl")
                info = dict(model_context_window=258400, last_token_usage=dict(total_tokens=123+i))
                path.write_text(json.dumps(dict(type="event_msg", payload=dict(type="token_count", info=info)))+"\n")
                meta.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)",
                             (sid, int(i==2), 1, int(i==3), None, "Example", str(path), str(self.home), "test"))
                db.execute("INSERT INTO tray_recent VALUES (?)", (sid,))
            meta.commit()
            db.commit()
            choices, d = dashboard(self.home, self.data)
            self.assertEqual([r[0] for r in choices], [ids[4], ids[0]])
            self.assertEqual(d["used"], 127)
            self.assertEqual(d["warning"], 220320)
            self.assertEqual(dashboard(self.home, self.data, ids[0])[1]["used"], 123)
            self.assertFalse(dashboard(self.home, self.data, ids[2])[1])
            db.execute("INSERT INTO cycles VALUES (?,0,?)", (ids[4],path.stat().st_size))
            db.commit()
            self.assertIsNone(dashboard(self.home,self.data)[1]["used"])
