import json
import runpy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

PLUGINS=Path(__file__).resolve().parents[1]/"plugins"
CORE=runpy.run_path(str(PLUGINS/"context-notifier/dashboard.py"))
PROJECT=runpy.run_path(str(PLUGINS/"context-notifier-tray/project.py"))


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=self.home=Path(temp.name)
        data=self.data=home/"data"
        data.mkdir()
        (home/"sessions").mkdir()
        self.ids=[str(uuid4()) for _ in range(11)]
        with closing(sqlite3.connect(home/"state_1.sqlite")) as meta, meta:
            meta.execute("""CREATE TABLE threads(id,name,title,creator_account_id,creator_user_id,cwd,
                archived,recency_at,created_at,updated_at,rollout_path,model)""")
            for i,sid in enumerate(self.ids):
                path=(home if i==1 else home/"sessions")/(sid+".jsonl")
                info=dict(model_context_window=258400,last_token_usage=dict(total_tokens=40000+i))
                path.write_text(json.dumps(dict(type="event_msg",payload=dict(type="token_count",info=info)))+"\n")
                if i==2:
                    path.write_text('{"type":"compacted"}\n')
                if i==3:
                    path.unlink()
                meta.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                             (sid,None,"항목 "+str(i),1+(i==7),1+(i==8),str(home/("else" if i==9 else "here")),
                              int(i==10),20-i,0,0,str(path),"test"))
        with closing(sqlite3.connect(data/"notifications.sqlite3")) as log, log:
            log.execute("CREATE TABLE tray_recent(session)")
            log.execute("INSERT INTO tray_recent VALUES(?)",(self.ids[0],))
            log.execute("CREATE TABLE cycles(session,offset,warned)")
        with closing(sqlite3.connect(data/"handoff.sqlite3")) as notes, notes:
            notes.execute("CREATE TABLE notes(session,stamp,body)")
            notes.executemany("INSERT INTO notes VALUES(?,?,?)",[(self.ids[i],"","private") for i in [0,0,1,7,8,9,10]])
        with closing(sqlite3.connect(data/"archive.sqlite3")) as archive, archive:
            archive.execute("CREATE TABLE exclusions(session)")
            archive.executemany("INSERT INTO exclusions VALUES(?)",[(self.ids[i],) for i in [1,7,8,9,10]])

    def show(self,**params):
        return PROJECT["overview"](CORE,self.home,self.data,{"sid":self.ids[0],**params})

    def test_project_counts_filters_pagination(self):
        result=self.show()
        self.assertEqual((result["chatCount"],result["noteCount"],result["excludedCount"]),(7,2,1))
        self.assertNotIn("private",str(result))
        self.assertNotIn(str(self.home),str(result))
        self.assertEqual(self.show(group="notes")["matched"],2)
        self.assertEqual(self.show(group="excluded")["matched"],1)
        self.assertEqual(self.show(query="항목 1")["matched"],1)
        self.assertEqual(self.show(query="없음")["projectRows"],[])
        last=self.show(page=100)
        self.assertEqual((last["page"],last["pages"],len(last["projectRows"])),(1,2,3))
        self.assertEqual(last["projectRows"][0]["used"],40004)

    def test_rank_before_pagination_and_keep_unknown_last(self):
        ranked=self.show(order="usage")
        self.assertEqual([row["used"] for row in ranked["projectRows"]],[40006,40005,40004,40000])
        self.assertNotIn("usage",ranked["projectRows"][0])
        self.assertTrue(all("used" not in row for row in self.show(order="remaining",page=1)["projectRows"]))
        self.assertEqual(self.show(order="usage",query="항목 0")["matched"],1)
        small=self.home/"sessions"/(self.ids[0]+".jsonl")
        info=dict(model_context_window=50000,last_token_usage=dict(total_tokens=20000,input_tokens=19900,
                   output_tokens=100,discard="sensitive"))
        small.write_text(json.dumps(dict(type="event_msg",payload=dict(type="token_count",info=info)))+"\n")
        for order in ("usage","remaining"):
            self.assertEqual(self.show(order=order)["projectRows"][0]["id"],self.ids[0])
        row=self.show(detail=self.ids[0])["projectRows"][0]
        self.assertEqual(row["usage"],dict(input_tokens=19900,output_tokens=100))
        self.assertTrue(row["selected"])
        self.assertEqual(row["warning"],(row["limit"]*90+99)//100)

    def test_detail_respects_scope(self):
        for sid in self.ids[7:]:
            self.assertIn("error",self.show(detail=sid))
        self.assertIn("error",self.show(group="notes",detail=self.ids[4]))
        row=self.show(detail=self.ids[6])["projectRows"][0]
        self.assertFalse(row["selected"])
        self.assertEqual(row["used"],40006)

    def test_no_writes_and_missing_samples(self):
        before={p:p.read_bytes() for p in self.data.iterdir()}
        rows=self.show()["projectRows"]
        self.assertEqual(rows[0]["used"],40000)
        self.assertEqual(rows[0]["window"],258400)
        self.assertEqual(rows[0]["remaining"],204800)
        for row in rows[1:]:
            self.assertNotIn("used",row)
        self.assertEqual(before,{p:p.read_bytes() for p in self.data.iterdir()})

    def test_stale_selection_and_bounded_log_reads(self):
        with patch.dict(CORE["notify"],recent_samples=lambda *args: self.fail("opened log")):
            self.assertIn("error",self.show(sid=self.ids[7]))
            self.assertEqual(self.show(query="항목 9")["matched"],0)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as log, log:
            log.execute("INSERT INTO tray_recent VALUES(?)",(self.ids[7],))
        self.assertIn("error",self.show())

    def test_internal_guardians_and_children_are_not_user_chats(self):
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as meta, meta:
            meta.execute("ALTER TABLE threads ADD COLUMN source")
            meta.execute("ALTER TABLE threads ADD COLUMN attached_thread_parent_id")
            meta.execute("UPDATE threads SET source=? WHERE id=?",
                         (json.dumps({"subagent":{"other":"guardian"}}),self.ids[1]))
            meta.execute("UPDATE threads SET attached_thread_parent_id=? WHERE id=?",(self.ids[0],self.ids[2]))
            meta.execute("CREATE TABLE thread_spawn_edges(child_thread_id)")
            meta.execute("INSERT INTO thread_spawn_edges VALUES(?)",(self.ids[3],))
        r=self.show()
        self.assertEqual((r["chatCount"],r["noteCount"],r["excludedCount"]),(4,1,0))
        self.assertEqual([i["used"] for i in r["projectRows"]],[40000,40004,40005,40006])

    def test_missing_account_and_broken_notes(self):
        (self.data/"handoff.sqlite3").write_bytes(b"unavailable")
        self.assertIsNone(self.show()["noteCount"])
        self.assertIn("error",self.show(group="notes"))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as meta, meta:
            meta.execute("UPDATE threads SET creator_user_id=NULL")
        self.assertIn("error",self.show())
