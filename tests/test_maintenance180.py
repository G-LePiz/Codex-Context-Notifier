from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

plugins = Path(__file__).resolve().parents[1]/"plugins"
tray = plugins/"context-notifier-tray"
m = runpy.run_path(str(tray/"manager.py"))
p = runpy.run_path(str(tray/"portable.py"))
personal = runpy.run_path(str(plugins/"context-notifier"/"hooks"/"personal.py"))


class Maintenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)

    def test_settings(self):
        with patch.dict(m["load"].__globals__,startup=lambda:False):
            def transfer(**extra):
                return p["transfer"]({},None,self.data,dict(kind="settings",**extra),m)
            text = transfer()["portableJson"]
            self.assertNotIn("autoInstall",text)
            self.assertFalse(transfer(body=text)["options"]["autoInstall"])
            for k,v in (("quietStart",1440),("eco",1),("autoInstall",True)):
                fields = p["decode"]("settings",text)
                fields[k] = v
                with self.assertRaises(ValueError):
                    transfer(body=p["encode"]("settings",fields))

    def test_restore(self):
        rows = {"rules":[["",1]], "exclude":[],"usage":[["일반","Astra","Medium",1]],"votes":[["일반",0]]}
        restore = lambda r:p["restore"](self.data,personal,"A",r)
        restore(rows)
        with self.assertRaises(ValueError):
            restore(dict(rows,votes=[["일반",7]]))
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            self.assertEqual(p["read_project"](db,"A"),rows)
        restore(dict(rows,votes=[]))
        backup = next(self.data.glob("before-import-*.json")).read_text(encoding="utf8")
        self.assertEqual(p["decode"]("project",backup),rows)

    def test_cleanup(self):
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            db.execute("CREATE TABLE recommendation_gaps(stamp INTEGER)")
            db.execute("INSERT INTO recommendation_gaps VALUES(1),(?)",(int(time.time()),))
            db.commit()
            m["cleanup_history"](self.data)
            self.assertEqual(db.execute("SELECT count(*) FROM recommendation_gaps").fetchone()[0],1)
