from contextlib import closing
from datetime import date
from pathlib import Path
import json
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

HOOKS=Path(__file__).resolve().parents[1]/"plugins/context-notifier/hooks"
notes=runpy.run_path(str(HOOKS/"handoff.py"))
policy=runpy.run_path(str(HOOKS/"archive_policy.py"))


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.data=self.home/"data"
        self.data.mkdir()
        self.path=self.data/"handoff.sqlite3"
        self.source=str(uuid4())
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db, db:
            db.execute("CREATE TABLE threads(id,creator_account_id,creator_user_id,cwd,name,title,archived)")
            for sid,account,user,folder in [("here",1,1,"a"),(self.source,1,1,"a"),("other",1,1,"b"),
                                            ("private",2,1,"a"),("other_user",1,2,"a")]:
                db.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,0)",(sid,account,user,str(self.home/folder),sid,""))

    def save(self,sid,text):
        return notes["submit"]({"session_id":sid},self.data,"인수인계 저장\n"+text)["hookSpecificOutput"]["additionalContext"]

    def resume(self,suffix=""):
        return notes["resume"](self.data,self.home,"here","이전 작업 이어가기"+suffix)["hookSpecificOutput"]["additionalContext"]

    def manage(self,**payload):
        return notes["manage"](self.data,self.home,"here",dict({"scope":"project"},**payload))

    def test_scope_selection_and_delete(self):
        for sid in (self.source,"other","private","other_user"):
            self.save(sid,"old task "+sid)
        self.assertIn("다시 조회",self.resume(" 1"))
        listing=self.resume()
        self.assertIn(self.source,listing)
        self.assertNotIn("old task",listing)
        self.assertEqual(len(json.loads(listing.splitlines()[-1])),1)
        self.save(self.source,"new task")
        self.assertIn("old task",self.resume(" 1"))
        self.assertEqual(self.manage(scope="account")["total"],3)
        self.assertEqual(self.manage(query="private")["total"],0)
        key=self.manage(page=1)["notes"][0]["noteId"]
        self.manage(operation="delete",noteId=key)
        self.assertIn("다시 조회",self.resume(" 1"))

    def test_legacy_atomic_encryption(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE notes(session,stamp,body)")
            db.execute("INSERT INTO notes VALUES('here','2026-01-01','legacy demo secret')")
        with patch.dict(notes["seal"].__globals__,crypt=lambda *_: (_ for _ in ()).throw(OSError())):
            with self.assertRaises(OSError):
                self.manage()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT body FROM notes").fetchone()[0],"legacy demo secret")
        self.assertEqual(self.manage()["notes"][0]["body"],"legacy demo secret")
        self.assertNotIn(b"legacy demo secret",self.path.read_bytes())
        self.assertIn("못했습니다",self.save("here","client_secret=abcdef"))

    def test_protection_and_reminders(self):
        self.assertTrue(notes["suggest"](self.data,"here"))
        self.save("here","keep")
        self.assertFalse(notes["suggest"](self.data,"here"))
        key=self.manage()["notes"][0]["noteId"]
        self.manage(operation="pin",noteId=key)
        for i in range(7):
            self.save("here","task "+str(i))
        self.assertEqual(self.manage()["total"],6)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE vault SET stamp='2020-01-01'")
        self.assertTrue(notes["suggest"](self.data,"here"))
        result=self.manage(operation="settings",retention=30,recommend=False)
        self.assertEqual(result["total"],1)
        self.assertEqual(result["notes"][0]["body"],"keep")
        self.assertFalse(notes["suggest"](self.data,"here"))

    def test_audit(self):
        with closing(sqlite3.connect(self.data/"archive.sqlite3")) as db, db:
            db.execute("CREATE TABLE policy(id,enabled,day,permit)")
            db.execute("INSERT INTO policy VALUES(1,1,?,'valid')",(date.today().isoformat(),))
        for _ in range(2):
            policy["record_batch"](self.data,"here","valid","log-ok."+self.source)
        result=policy["archive_history"](self.data,self.home,"here")
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["body"],"보관 완료")
        self.assertEqual(policy["archive_history"](self.data,self.home,"private"),[])
        with self.assertRaises(ValueError):
            policy["record_batch"](self.data,"here","expired","log-scan.none")
