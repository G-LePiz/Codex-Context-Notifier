import runpy
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"
core = runpy.run_path(str(PLUGINS / "context-notifier/dashboard.py"))
manager = runpy.run_path(str(PLUGINS / "context-notifier-tray/manager.py"))


class AdviceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.data = self.home / "plugins/data/context-notifier-context-notifier-local"
        self.data.mkdir(parents=True)
        self.ids = [str(uuid4()), str(uuid4())]
        (self.home / "sessions").mkdir()
        with closing(sqlite3.connect(self.home / "state_1.sqlite")) as db, db:
            db.execute("CREATE TABLE threads(id,creator_account_id,creator_user_id,archived,name,title,rollout_path,cwd,model)")
            for sid in self.ids:
                path = self.home / "sessions" / (sid+".jsonl")
                path.touch()
                db.execute("INSERT INTO threads VALUES(?,1,1,0,NULL,'test',?,?,'test')",
                           (sid, str(path), str(self.home)))

    def options(self, **changes):
        with patch.dict(manager["load"].__globals__, startup=lambda: False):
            old = manager["load"](self.data)
            manager["save"](self.data, dict(old, **changes), manager["revision"](old), True)
            self.assertEqual(manager["load"](self.data), dict(old, **changes))

    def sample(self, prompt=None, index=0):
        sid = self.ids[index]
        if prompt:
            core["notify"]["handle"](dict(hook_event_name="UserPromptSubmit", session_id=sid,
                model="gpt-6.3-astra", prompt=prompt, cwd=str(self.home),
                transcript_path=str(self.home / "sessions" / (sid+".jsonl"))), self.data, self.home)
        return core["request"](self.home,"snapshot",[sid])["current"]

    def route(self, value, scope="local"):
        with closing(sqlite3.connect(self.home/".codex-global-state.sqlite")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS settings(scope TEXT PRIMARY KEY,key,value)")
            db.execute("INSERT OR REPLACE INTO settings VALUES(?, 'desktop-last-route-v1',?)",
                       (scope, json.dumps({"route":value})))

    def after_guard(self):
        # Navigation-only cases start after the explicit input hold.
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            db.execute("UPDATE tray_input SET stamp=stamp-35")

    def screen(self):
        return core["request"](self.home, "snapshot", ["@screen"])["current"]

    def test_alerts_follow_prompt_across_screen_and_pin(self):
        self.options(suggest=True)
        self.route("/local/"+self.ids[1])
        self.sample("세 줄로 요약해 줘", 1)
        self.after_guard()
        self.route("/local/"+self.ids[0])
        for target in ("@screen",self.ids[0],str(uuid4())):
            result = core["request"](self.home,"snapshot",[target])
            self.assertEqual([i["sid"] for i in result["pending"]],[self.ids[1]])
            self.assertNotIn("title",result["pending"][0])
            if not result.get("missing"):
                self.assertEqual(result["current"]["sid"],self.ids[0])
        self.sample("정상 동작하는지 확인해 줘")
        snapshot = lambda: core["request"](self.home,"snapshot",[])["pending"]
        self.assertEqual({i["sid"] for i in snapshot()},set(self.ids))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db, db:
            db.execute("UPDATE threads SET creator_user_id=2 WHERE id=?",(self.ids[1],))
        self.assertEqual([i["sid"] for i in snapshot()],[self.ids[0]])
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            db.execute("UPDATE advice_context SET stamp=stamp-100")
        self.assertFalse(snapshot())
        self.options(suggest=False)
        self.assertFalse(snapshot())

    def test_stale_route_yields_to_input_until_navigation(self):
        self.sample("first",1)
        self.route("/local/"+self.ids[1])
        self.sample("new prompt",0)
        self.after_guard()
        now=self.screen()
        self.assertEqual(now["sid"],self.ids[0])
        self.assertTrue(now["inputPreferred"])
        self.assertFalse(now["screenMatched"])
        self.assertEqual(self.sample(index=1)["sid"],self.ids[1])
        self.route("/local/"+self.ids[0])
        self.assertTrue(self.screen()["screenMatched"])
        self.route("/local/"+self.ids[1])
        self.assertEqual(self.screen()["sid"],self.ids[1])
        self.assertTrue(self.screen()["screenMatched"])
        self.sample("another",0)
        self.assertTrue(self.screen()["inputPreferred"])
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            db.execute("UPDATE tray_input SET stamp=stamp-121")
        self.assertEqual(self.screen()["sid"],self.ids[0])
        self.assertTrue(self.screen()["inputPreferred"])

    def test_repeated_stale_sidebar_and_route_do_not_prove_switch(self):
        a,b=self.ids
        row=(a,b,10)
        state=None
        def read(now,window,route=b):
            nonlocal state
            with patch("time.time",return_value=now):
                chosen,_,state=core["choose_screen"](row,route,window,{a,b},state)
            return chosen
        self.assertEqual(read(39,b),a)
        self.assertEqual(read(40,b),a)
        self.assertEqual(read(41,None),a)
        self.assertEqual(read(42,b),a)
        self.assertEqual(read(43,b),a)
        self.assertEqual(read(3600,b),a)
        row=(a,b,44)
        self.assertEqual(read(44,b),a)
        self.assertEqual(read(500,None),a)

    def test_verified_chat_survives_background_inputs_and_weak_signals(self):
        a,b=self.ids
        state=None
        def read(row,route,title,header=True,valid=None):
            nonlocal state
            sid,_,state=core["choose_screen"](row,route,title,valid or {a,b},state,header)
            return sid
        first=(a,a,time.time())
        other=(b,b,time.time())
        self.assertEqual([read(first,a,a),read(first,a,a)],[a,a])
        self.assertEqual(read(other,b,a),a)
        self.assertEqual(read(other,b,None),a)
        self.assertEqual(read(other,a,None,False),a)
        self.assertEqual(read(other,b,None,False),a)
        self.assertEqual(read(other,b,b),a)
        self.assertEqual(read(other,b,None),a)
        self.assertEqual([read(other,b,b),read(other,b,b)],[a,b])
        self.assertEqual(read(first,a,a,valid={a}),a)

    def test_confirmed_chat_accepts_correlated_sidebar_navigation(self):
        a,b=self.ids
        row=(a,a,100)
        state=None
        for w,header,expected in [(a,True,a),(a,True,a),(b,False,a),(b,False,b)]:
            sid,_,state=core["choose_screen"](row,w,w,{a,b},state,header)
            self.assertEqual(sid,expected)

    def test_screen_lock_without_input_and_owner_change(self):
        a,b=self.ids
        self.sample("second",1)
        self.route("/local/"+a)
        self.sample("first",0)
        def read(signal):
            result,_,stable=core["screen_snapshot"](self.home,core["screen_thread"](self.home),signal)
            self.assertTrue(stable)
            self.assertEqual(result["current"]["sid"],result["choices"][0][0])
            return result["current"]["sid"]
        self.assertEqual([read({"header":a}) for _ in range(2)],[a,a])
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("DELETE FROM tray_input")
        self.route("/local/"+b)
        self.assertEqual(read(None),a)
        self.assertEqual(read({"header":b}),a)
        self.assertEqual(read({"header":None}),a)
        self.sample("background",1)
        self.assertEqual(read({"header":b}),a)
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET creator_account_id=2 WHERE id=?",(a,))
        self.assertEqual(read({"header":a}),b)

    def test_screen_lock_route_before_sidebar_and_stale_route(self):
        a,b=self.ids
        for initial in (a,b):
            with self.subTest(initial=initial):
                row=(a,initial,100)
                state=None
                for route,window,header,expected in [
                        (initial,a,True,a),(initial,a,True,a),
                        (b,None,False,a),(b,b,False,a),(b,b,False,b if initial==a else a)]:
                    sid,_,state=core["choose_screen"](row,route,window,{a,b},state,header)
                    self.assertEqual(sid,expected)

    def test_screen_lock_discard_unstable_snapshot(self):
        a,b=self.ids
        self.sample("second",1)
        self.route("/local/"+a)
        self.sample("first",0)
        def read(before,sid):
            result,_,stable=core["screen_snapshot"](self.home,before,{"header":sid})
            return result["current"]["sid"],stable
        self.assertEqual(read(a,a),(a,True))
        self.assertEqual(read(a,a),(a,True))
        self.assertFalse(read(b,b)[1])
        self.assertEqual(read(a,b),(a,True))
        self.assertEqual(read(a,b),(b,True))

    def test_header_overrides_stale_route_and_rechecks_switch(self):
        a,b=self.ids
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.executemany("UPDATE threads SET name=? WHERE id=?",[("A",a),("B",b)])
        self.route("/local/"+b)
        self.sample("new",0)
        select=runpy.run_path(str(PLUGINS/"context-notifier-tray/snapshot.py"))["read_selection"]
        def read(title):
            result=select(core["request"],self.home,"@screen",lambda:{"header":title} if title else None)
            self.assertEqual(result["current"]["sid"],result["choices"][0][0])
            return result["current"]["sid"]
        self.assertEqual([read("B"),read("B")],[a,a])
        self.after_guard()
        self.assertEqual([read("A"),read("A")],[a,a])
        self.route("/local/"+a)
        self.assertEqual(read("A"),a)
        self.route("/local/"+b)
        self.assertEqual(read(None),a)
        self.assertEqual([read("A"),read("B"),read("A")],[a,a,a])
        self.route("/local/"+a)
        self.assertEqual([read("B"),read("B")],[a,b])
        self.assertEqual([read("A"),read("A")],[b,a])
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name='B'")
        self.route("/local/"+b)
        self.assertEqual([read("B"),read("B")],[a,a])
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name='A' WHERE id=?",(a,))
            db.execute("UPDATE threads SET creator_account_id=2 WHERE id=?",(b,))
        self.assertEqual([read("B"),read("B")],[a,a])

    def test_retained_advice_outside_recent_and_bounded(self):
        a,b=self.ids
        self.options(suggest=True)
        self.sample("세 줄로 요약해 줘")
        path=self.data/"notifications.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            core["personal"]["schema"](db)
            db.execute("INSERT OR REPLACE INTO personal_state VALUES(1,1)")
        self.sample("세 줄로 요약해 줘")
        def more(count):
            for _ in range(count):
                sid=str(uuid4())
                (self.home/"sessions"/(sid+".jsonl")).touch()
                core["notify"]["handle"](dict(hook_event_name="UserPromptSubmit",session_id=sid,
                    prompt="test",cwd=str(self.home),model="astra",
                    transcript_path=str(self.home/"sessions"/(sid+".jsonl"))),self.data,self.home)
        more(31)
        self.route("/local/"+b)
        self.sample("another",1)
        self.after_guard()
        self.route("/local/"+a)
        view=self.screen()
        self.assertEqual(view["sid"],a)
        self.assertTrue(view["outsideRecent"])
        self.assertTrue(view.get("advice"),view.get("adviceStatus"))
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tray_recent").fetchone()[0],32)
            self.assertTrue(db.execute("SELECT 1 FROM personal_current WHERE sid=?",(a,)).fetchone())
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET creator_account_id=2 WHERE id=?",(a,))
        self.assertEqual(self.screen()["sid"],b)
        more(96)
        with closing(sqlite3.connect(path)) as db:
            for table in ("advice_context","advice_turn","personal_current"):
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],128,table)
                self.assertFalse(db.execute("SELECT 1 FROM "+table+" WHERE "+("sid" if table=="personal_current" else "session")+"=?",(a,)).fetchone())

    def test_early_route_and_window_changes_cannot_steal_input(self):
        a,b=self.ids
        row=(a,a,100)
        for route,window in ((b,None),(None,b),(b,b)):
            with self.subTest(route=route,window=window):
                state=None
                for second,r,w in [(14,a,a),(18,route,window),(24,route,window),(29.99,route,window)]:
                    with patch("time.time",return_value=100+second):
                        selected,_,state=core["choose_screen"](row,r,w,{a,b},state)
                    self.assertEqual(selected,a)
                with patch("time.time",return_value=130):
                    _,_,state=core["choose_screen"](row,route,window,{a,b},state)
                with patch("time.time",return_value=132):
                    self.assertEqual(core["choose_screen"](row,route,window,{a,b},state)[0],b)

    def test_early_input_restart_pin_and_replacement(self):
        a,b=self.ids
        self.route("/local/"+a)
        self.sample("first")
        self.route("/local/"+b)
        for _ in range(2):
            with patch.dict(core["request"].__globals__,_selection=None):
                snap=core["request"](self.home,"snapshot",["@screen"])
                self.assertEqual(snap["current"]["sid"],a)
                self.assertEqual(snap["choices"][0][0],a)
                self.assertIn("30초",snap["current"]["selectionReason"])
                self.assertEqual(self.sample(index=1)["sid"],b)
        self.sample("second",1)
        self.route("/local/"+a)
        self.assertEqual(self.screen()["sid"],b)

    def test_elapsed_time_is_not_navigation(self):
        self.sample("first",1)
        self.route("/local/"+self.ids[1])
        self.sample("background",0)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            stamp=db.execute("SELECT stamp FROM tray_input").fetchone()[0]
        with patch("time.time",return_value=stamp+2):
            self.assertTrue(self.screen()["inputPreferred"])
        with patch("time.time",return_value=stamp+3):
            view=core["request"](self.home,"snapshot",["@screen"])
            self.assertTrue(view["current"]["inputPreferred"])
            self.assertEqual(view["choices"][0][0],self.ids[0])
            self.assertEqual(core["request"](self.home,"snapshot",[])["current"]["sid"],self.ids[0])
            self.assertEqual(self.sample()["sid"],self.ids[0])

    def test_input_survives_static_sidebar_until_verified_change(self):
        select=runpy.run_path(str(PLUGINS/"context-notifier-tray/snapshot.py"))["read_selection"]
        self.sample("first",1)
        self.route("/local/"+self.ids[1])
        self.sample("new",0)
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name='Visible' WHERE id=?",(self.ids[0],))
            db.execute("UPDATE threads SET name='Second' WHERE id=?",(self.ids[1],))
        def read(title):
            return select(core["request"],self.home,"@screen",lambda:title)["current"]
        self.assertTrue(read("Second")["inputPreferred"])
        self.assertEqual(read("Second")["sid"],self.ids[0])
        self.assertEqual(read(None)["sid"],self.ids[0])
        self.assertEqual(read("Second")["sid"],self.ids[0])
        self.after_guard()
        self.assertTrue(read("Visible")["windowMatched"])
        self.assertEqual(read("Second")["sid"],self.ids[1])
        self.sample("again",0)
        self.assertTrue(read("Second")["inputPreferred"])
        self.assertEqual(read("Visible")["sid"],self.ids[0])
        self.assertTrue(read("Visible")["windowMatched"])
        self.assertFalse(read("Visible")["inputPreferred"])
        probe=unittest.mock.Mock(side_effect=AssertionError())
        for mode in ("",self.ids[1]):
            select(core["request"],self.home,mode,probe)
        self.assertFalse(probe.called)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("INSERT INTO tray_recent VALUES(?)",(str(uuid4()),))
        self.assertTrue(read("Visible")["windowMatched"])
        self.assertFalse(read(None).get("windowMatched"))
        self.assertFalse(read("Vis").get("windowMatched"))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name='Visible'")
        self.assertFalse(read("Visible").get("windowMatched"))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name='Private',creator_user_id=3 WHERE id=?",(self.ids[1],))
        self.assertIsNone(core["window_session"](self.home,"Private"))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET archived=1 WHERE id=?",(self.ids[0],))
        self.assertIsNone(core["window_session"](self.home,"Visible"))

    def test_window_title_canonical_whitespace_and_unicode(self):
        a,b=self.ids
        self.sample("first")
        resolve=core["window_session"]
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name=?,title=? WHERE id=?",(" \t\n","가 나",a))
            db.execute("UPDATE threads SET name=?,title=? WHERE id=?",(" \u1100\u1161\t\n다 ","stale",b))
        self.assertEqual(resolve(self.home,"  \u1100\u1161\u00a0나  "),a)
        self.assertEqual(resolve(self.home,"가 다"),b)
        for bad in ("stale","가","가다","가 다…","   ","x"*513,None):
            self.assertIsNone(resolve(self.home,bad))
        self.after_guard()
        read=runpy.run_path(str(PLUGINS/"context-notifier-tray/snapshot.py"))["read_selection"]
        for _ in range(2):
            result=read(core["request"],self.home,"@screen",lambda:{"header":"가 다"})
        self.assertEqual(result["current"]["sid"],b)
        self.assertTrue(result["current"]["windowMatched"])

    def test_window_title_normalized_collision_is_not_identity(self):
        a,b=self.ids
        self.sample("first")
        resolve=core["window_session"]
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.executemany("UPDATE threads SET name=? WHERE id=?",[("가 나",a),("\u1100\u1161  나",b)])
        self.assertIsNone(resolve(self.home,"가 나"))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET creator_account_id=2 WHERE id=?",(b,))
        self.assertIsNone(resolve(self.home,"가 나"))
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.execute("UPDATE threads SET name=? WHERE id=?",("가\t다",b))
        self.assertIsNone(resolve(self.home,"가 다"))
        self.assertEqual(resolve(self.home,"가 나"),a)

    def test_window_only_navigation_and_delayed_route(self):
        select=runpy.run_path(str(PLUGINS/"context-notifier-tray/snapshot.py"))["read_selection"]
        a,b=self.ids
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db,db:
            db.executemany("UPDATE threads SET name=? WHERE id=?",[("A",a),("B",b)])
        self.route("/local/"+a)
        self.sample("new",0)
        self.after_guard()
        def read(title):
            return select(core["request"],self.home,"@screen",lambda:title)["current"]["sid"]
        self.assertEqual(read("B"),a)
        self.assertEqual(read("A"),a)
        self.assertEqual(read("B"),b)
        self.assertEqual(read(None),b)
        self.assertEqual(read("B"),b)
        self.route("/local/"+b)
        self.assertEqual(read("B"),b)
        self.route("/local/"+a)
        self.assertEqual(read("B"),a)
        self.assertEqual(read("B"),a)
        self.assertEqual(read("A"),a)
        self.sample("newer",1)
        self.assertEqual(read("A"),b)
        self.assertEqual(select(core["request"],self.home,a)["current"]["sid"],a)
        self.assertEqual(read("A"),b)

    def test_transient_input_does_not_promote_stale_route(self):
        a,b=self.ids
        self.route("/local/"+b)
        self.sample("local",0)
        self.after_guard()
        def transient():
            with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
                key=str(uuid4())
                db.execute("INSERT INTO tray_recent VALUES(?)",(key,))
                db.execute("UPDATE tray_input SET session=?,stamp=stamp+1",(key,))
        transient()
        self.assertTrue(self.screen()["inputPreferred"])
        self.assertEqual(self.screen()["sid"],a)
        self.route("/local/"+a)
        self.assertTrue(self.screen()["screenMatched"])
        self.route("/local/"+b)
        self.assertEqual(self.screen()["sid"],b)
        transient()
        self.assertEqual(self.screen()["sid"],b)

    def test_rapid_navigation_verifies_last_result(self):
        select=runpy.run_path(str(PLUGINS/"context-notifier-tray/snapshot.py"))["read_selection"]
        self.sample("first",0)
        self.route("/local/"+self.ids[1])
        self.sample("second",1)
        self.after_guard()
        a,b=self.ids
        def read(routes):
            probe=unittest.mock.Mock(side_effect=routes)
            with patch.dict(core["request"].__globals__,screen_thread=probe):
                return select(core["request"],self.home,"@screen")
        self.assertEqual(read([a,b,a,a,a])["current"]["sid"],a)
        self.assertEqual(read([a,a,b,b,a,a,a])["current"]["sid"],a)
        unstable=read([a,a,b,b,a,a,b])
        self.assertTrue(unstable["navigating"])
        self.assertIsNone(unstable["current"])

    def test_worker_missing_route_does_not_release_new_input(self):
        select = runpy.run_path(str(PLUGINS / "context-notifier-tray/snapshot.py"))["read_selection"]
        self.sample("first",1)
        self.route("/local/"+self.ids[1])
        self.sample("new",0)
        self.after_guard()
        def read():
            return select(core["request"],self.home,"@screen")["current"]
        self.assertTrue(read()["inputPreferred"])
        self.route("/")
        self.assertEqual(read()["sid"],self.ids[0])
        self.route("/local/"+self.ids[1])
        self.assertTrue(read()["inputPreferred"])
        self.route("/local/"+self.ids[0])
        self.assertTrue(read()["screenMatched"])
        self.route("/local/"+self.ids[1])
        self.assertEqual(read()["sid"],self.ids[1])
        self.assertEqual(select(core["request"],self.home,self.ids[0])["current"]["sid"],self.ids[0])

    def test_unknown_initial_route_is_not_proof_of_navigation(self):
        self.sample("prompt",0)
        self.after_guard()
        self.route("/local/"+self.ids[1])
        self.assertTrue(self.screen()["inputPreferred"])
        self.assertEqual(self.screen()["sid"],self.ids[0])
        self.route("/local/"+self.ids[0])
        self.assertTrue(self.screen()["screenMatched"])
        self.route("/local/"+self.ids[1])
        self.assertEqual(self.screen()["sid"],self.ids[1])

    def test_worker_navigation_during_read_retries_once(self):
        self.route("/local/"+self.ids[0])
        select = runpy.run_path(str(PLUGINS / "context-notifier-tray/snapshot.py"))["read_selection"]
        self.sample("first",0)
        self.after_guard()
        self.route("/local/"+self.ids[0])
        probe = unittest.mock.Mock(side_effect=[self.ids[0],self.ids[0],self.ids[1],self.ids[1],self.ids[1]])
        with patch.dict(core["request"].__globals__,screen_thread=probe):
            result = select(core["request"],self.home,"@screen")
        self.assertEqual(probe.call_count,5)
        self.assertEqual(result["current"]["sid"],self.ids[1])

    def test_diagnose_read_only_and_private(self):
        run = manager["diagnostics"]
        self.assertIn("미확인",run(self.data)["diagnosis"])
        self.assertFalse(list(self.data.iterdir()))
        with closing(sqlite3.connect(self.data/"health.sqlite3")) as db, db:
            db.execute("CREATE TABLE outcomes(hook,last_ok,last_issue)")
            db.execute("INSERT INTO outcomes VALUES('Stop','2025','2026')")
            db.execute("INSERT INTO outcomes VALUES('private-name',NULL,'private-details')")
        (self.data/"notifications.sqlite3").write_bytes(b"private-broken-file")
        text = run(self.data)["diagnosis"]
        self.assertIn("Stop · 문제",text)
        self.assertIn("notifications · 읽기 실패",text)
        self.assertNotIn("private",text)
        self.assertNotIn(str(self.home),text)

    def test_input_guard_never_selects_archived_or_other_account(self):
        self.sample("first",1)
        self.route("/local/"+self.ids[1])
        self.sample("new",0)
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db, db:
            db.execute("UPDATE threads SET archived=1 WHERE id=?",(self.ids[0],))
        self.assertEqual(self.screen()["sid"],self.ids[1])
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db, db:
            db.execute("UPDATE threads SET creator_account_id=2 WHERE id=?",(self.ids[1],))
        self.assertIsNone(self.screen())

    def test_one_hint_per_snapshot(self):
        self.options(suggest=True)
        self.sample("세 줄 요약")
        with patch.dict(core["dashboard"].__globals__,model_hint=unittest.mock.Mock(wraps=core["model_hint"])) as ctx:
            r=core["request"](self.home,"snapshot",["@screen"])
            self.assertEqual(ctx["model_hint"].call_count,1)
            self.assertEqual(r["pending"][0]["advice"],r["current"]["advice"])

    def test_limit_cache_reloads_changes(self):
        cfg=self.home/"config.toml"
        cfg.write_text('model_auto_compact_token_limit = 30000\nother = "private"')
        model=self.home/"models_cache.json"
        model.write_text(json.dumps(dict(models=[dict(slug="test",auto_compact_token_limit=10000)])))
        estimate=core["notify"]["estimate_limit"]
        self.assertEqual(estimate(self.home,self.home,"test",200000),30000)
        self.assertNotIn("other",core["notify"]["local_settings"](self.home,self.home))
        self.assertEqual(estimate(self.home,self.home,"test",200000),30000)
        cfg.unlink()
        self.assertEqual(estimate(self.home,self.home,"test",200000),10000)
        model.write_text(json.dumps(dict(models=[dict(slug="test",auto_compact_token_limit=100000)])))
        self.assertEqual(estimate(self.home,self.home,"test",200000),100000)

    def test_screen_switch_without_prompt(self):
        self.sample("test", 1)
        self.after_guard()
        self.assertFalse(self.screen()["screenMatched"])
        for sid in (self.ids[0], self.ids[1], self.ids[0]):
            self.route("/local/"+sid)
            current = self.screen()
            self.assertTrue(current["screenMatched"])
            self.assertEqual(current["sid"],sid)
            self.assertEqual(self.sample(index=1)["sid"], self.ids[1])
            self.assertEqual(core["request"](self.home,"snapshot",[])["current"]["sid"],self.ids[1])
        self.route("/local/"+self.ids[1])
        self.assertEqual(self.sample(index=0)["sid"],self.ids[0])

    def test_screen_guards(self):
        self.sample("test",1)
        for route in ("/settings", "/local/invalid", "/cloud/"+self.ids[0], None):
            self.route(route)
            self.assertFalse(self.screen()["screenMatched"])
        self.route("/local/"+self.ids[0])
        for change in ("creator_account_id=2", "creator_account_id=1,creator_user_id=2",
                       "creator_user_id=1,archived=1", "archived=0,rollout_path='outside'"):
            with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db, db:
                db.execute("UPDATE threads SET "+change+" WHERE id=?", (self.ids[0],))
            self.assertEqual(self.screen()["sid"],self.ids[1])
            self.assertTrue(core["request"](self.home,"snapshot",[self.ids[0]])["missing"])
        self.route("/local/"+self.ids[1],"other")
        self.assertIsNone(core["screen_thread"](self.home))

    def test_screen_extended_filename_requires_matching_header(self):
        self.sample("test",1)
        self.after_guard()
        sid = self.ids[0]
        self.route("/local/"+sid)
        path = self.home/"sessions"/("rollout-"+sid+"-extra.jsonl")
        with closing(sqlite3.connect(self.home/"state_1.sqlite")) as db, db:
            db.execute("UPDATE threads SET rollout_path=? WHERE id=?", (str(path),sid))
        for recorded in (self.ids[1],sid):
            path.write_text(json.dumps(dict(type="session_meta",payload=dict(id=recorded)))+"\n")
            self.assertEqual(self.screen()["screenMatched"],recorded==sid)
        path.write_text("invalid")
        self.assertEqual(self.screen()["sid"],self.ids[1])

    def test_opt_in_minimum_and_reset(self):
        self.assertNotIn("advice",self.sample("오타 수정"))
        self.options(suggest=True)
        self.assertEqual(self.sample("오타 수정")["advice"],"Terra Low")
        self.options(minModel=1)
        self.assertNotIn("advice",self.sample())
        self.assertEqual(self.sample("세 줄로 요약")["advice"],"Sol Low")
        self.options(suggest=False)
        self.assertNotIn("advice",self.sample())
        self.options(suggest=True)
        self.assertNotIn("advice",self.sample())

    def test_auto_selection_tracks_submissions_only(self):
        for enabled in (False, True):
            self.options(suggest=enabled)
            self.sample("동시성 문제 분석", 0)
            self.sample("세 줄 요약", 1)
            for event in ("Stop", "PostCompact", "PreToolUse", "Stop"):
                core["notify"]["handle"](dict(hook_event_name=event, session_id=self.ids[0],
                    cwd=str(self.home), trigger="auto",
                    transcript_path=str(self.home/"sessions"/(self.ids[0]+".jsonl"))), self.data, self.home)
                auto = core["request"](self.home, "snapshot", [])
                self.assertEqual(auto["current"]["sid"], self.ids[1])
                self.assertEqual(self.sample(index=0)["sid"], self.ids[0])
                if enabled:
                    self.assertEqual(auto["current"]["advice"], "Terra Low")
            self.sample("응, 수정해 줘", 0)
            self.assertEqual(core["request"](self.home,"snapshot",[])["current"]["sid"],self.ids[0])

    def test_custom_recommendations(self):
        choose = core["custom_recommendation"]
        for plan in (None, "plus", "pro", "self_serve_business_prolite"):
            for level in range(5):
                self.assertEqual(choose(plan,level,(1,0,2,0,2)),core["recommendation"](plan,level,False))
                for bias in range(3):
                    for lo,hi in ((0,0),(0,1),(0,2),(1,1),(1,2),(2,2)):
                        for left,right in ((0,0),(0,1),(0,2),(1,1),(1,2),(2,2)):
                            actual = choose(plan,level,(bias,lo,hi,left,right))[0]
                            model, effort = actual.split()
                            self.assertIn(model, ("Terra","Sol","Astra")[lo:hi+1])
                            self.assertIn(effort, ("Low","Medium","High")[left:right+1])
        for plan, expected in [("plus", ["Sol Low","Sol Medium","Sol High"]),
                               ("self_serve_business_prolite", ["Astra Low","Astra Medium","Astra High"])]:
            self.assertEqual([choose(plan,1,(i,0,2,0,2))[0] for i in range(3)],expected)

    def test_custom_save_limits_and_legacy(self):
        self.options(suggest=True)
        with closing(sqlite3.connect(self.data/"archive.sqlite3")) as db, db:
            db.execute("DROP TABLE advice_bounds")
            db.execute("UPDATE model_advice SET min_sol=1")
        self.assertEqual(manager["load"](self.data)["minModel"],1)
        self.assertEqual(self.sample("세 줄 요약")["advice"],"Sol Low")
        self.options(bias=2, maxModel=1, minEffort=1, maxEffort=1)
        for prompt in ("세 줄 요약","데드락 분석"):
            result = self.sample(prompt)
            self.assertEqual(result["advice"],"Sol Medium")
            self.assertEqual(result["adviceStyle"],"성능형")
        for invalid in [dict(bias=3),dict(bias=True),dict(minModel=-1),dict(minModel=2),
                        dict(minEffort=2),dict(maxEffort=3),dict(maxModel=0)]:
            with self.assertRaises(ValueError):
                self.options(**invalid)
        self.assertEqual(self.sample()["advice"],"Sol Medium")

    def test_completed_work_is_not_an_instruction(self):
        self.options(suggest=True)
        for prefix in ("", "고도화된 ", "개선된 ", "최적화한 ", "리팩터링해 둔 ", "고도화 작업을 완료한 ",
                       "고도화를 마친 ", "고도화가 끝난 ", "어제 고도화했고 ", "이미 고도화했어. ",
                       "고도화가 완료된 ", "리팩토링했던 ", "고도화 작업이 끝난 "):
            with self.subTest(prefix=prefix):
                r = self.sample("훅 5개 다 신뢰했어. 이제 실제로 이 대화에서 "+prefix+
                                "추천 엔진이 정상적으로 동작하고 추천 신뢰도도 제대로 표시되는지 확인해 줘.")
                self.assertEqual((r["advice"],r["adviceDetail"],r["adviceConfidence"]),
                                 ("Sol Medium","결과 확인·검증","높음"))

    def test_verify_preserves_focus_without_inheriting_difficulty(self):
        self.options(suggest=True)
        for text in ("방금 고도화한 기능이 정상 작동하는지 점검해 줘",
                     "방금 업데이트가 반영됐는지 알려 줘",
                     "엔진 고도화가 잘 되었는지 확인해 줘",
                     "추천 엔진 최적화가 제대로 됐는지 확인해 줘",
                     "아까 최적화했던 기능이 제대로 동작하는지 봐 줘",
                     "고도화는 하지 말고 정상 작동 여부만 확인해 줘"):
            self.sample("데드락 원인 분석")
            r = self.sample(text)
            self.assertEqual((r["advice"],r["adviceConfidence"]),("Sol Medium","높음"),text)
            self.assertEqual(self.sample("아까 문제를 수정해 줘")["advice"],"Astra High")
        self.assertEqual(self.sample("확인해 줘")["adviceConfidence"],"보통")

    def test_active_actions_survive_normalization(self):
        self.options(suggest=True)
        for text in ("고도화하고 정상 동작하는지 확인해 줘", "최적화한 뒤 테스트해 줘",
                     "리팩터링한 다음 검증해 줘", "추천 엔진을 고도화해 줘",
                     "고도화된 엔진이 왜 실패하는지 원인을 분석해 줘",
                     "최적화된 기능을 다시 최적화해 줘"):
            self.assertEqual(self.sample(text)["advice"],"Sol High",text)
        self.assertEqual(self.sample("이미 고도화된 엔진을 세 줄로 요약해 줘")["advice"],"Terra Low")
        self.assertEqual(self.sample("고도화된 엔진의 동시성 문제를 검증해 줘")["advice"],"Astra High")

    def test_phase4_scope(self):
        self.options(suggest=True)
        for prompt, choice, why in [
            ("API 뜻이 뭐야?", "Sol Low", "간단한 용어 설명"),
            ("동시성이 뭐야?", "Sol Medium", "개념 설명"),
            ("로그인 화면은 어떻게 구현해야 해?", "Sol Medium", "개념 설명"),
            ("코드 수정 없이 구현 방법만 설명해 줘", "Sol Medium", "개념 설명"),
            ("로그인 화면을 구현해 줘", "Sol Medium", "기능 구현·수정"),
            ("foo.py와 bar.py를 수정해 줘", "Sol High", "여러 파일·모듈 작업"),
            ("foo.py와 foo.py를 수정해 줘", "Sol Medium", "기능 구현·수정"),
            ("여러 파일을 수정하고 검증해 줘", "Astra High", "다중 변경과 검증"),
            ("두 파일 변경 내용을 세 줄로 요약해 줘", "Terra Low", "요약·문장 편집"),
            ("추천 엔진 고도화 개발을 진행해 줘. 기존 버전 백업하고 내 PC에도 업데이트해 줘.",
             "Astra High", "개발과 설치·배포"),
            ("다른 주제인데 알려줘", "Sol Medium", "일반 작업"),
        ]:
            with self.subTest(prompt=prompt):
                result = self.sample(prompt)
                self.assertEqual((result["advice"],result["adviceDetail"]), (choice,why))
        self.assertEqual(result["adviceConfidence"],"낮음")

    def test_followup_evidence(self):
        from datetime import datetime, timezone
        self.options(suggest=True)
        path = self.home/"sessions"/(self.ids[0]+".jsonl")
        def events(*items):
            with path.open("w") as f:
                for item in items:
                    event = dict(type="item_completed",item=item) if isinstance(item,dict) else dict(type=item)
                    f.write(json.dumps(dict(type="event_msg", timestamp=datetime.now(timezone.utc).isoformat(),
                                            payload=event))+"\n")
        failed = dict(type="CommandExecution",command="PRIVATE_CMD_8482",exit_code=1)
        passed = dict(failed,exit_code=0)
        for items in [(failed,), (failed,failed,passed), (failed,"task_started",failed),
                      (failed,dict(failed,command="other"))]:
            self.sample("기능 구현해 줘")
            events(*items)
            self.assertEqual(self.sample("그대로 진행해 줘")["advice"],"Sol Medium")
        events("task_started",failed,failed,"task_complete","task_started")
        result = self.sample("그대로 진행해 줘")
        self.assertEqual(result["adviceDetail"],"같은 명령 반복 실패")
        self.assertEqual(result["adviceConfidence"],"높음")
        self.assertEqual(result["advice"],"Astra High")
        self.assertEqual(self.sample("새 주제로 진행해 줘")["advice"],"Sol Medium")
        events(dict(type="FileChange",status="completed",changes=[dict(path="a"),dict(path="b")]))
        self.assertEqual(self.sample("이어서 진행해 줘")["advice"],"Sol High")
        self.assertEqual(self.sample("방금 작업이 맞는지 확인해 줘")["advice"],"Sol High")
        self.assertEqual(self.sample("요약해 줘")["advice"],"Terra Low")
        self.assertEqual(self.sample("그대로 진행해 줘")["advice"],"Terra Low")
        for db in self.data.glob("*.sqlite3"):
            self.assertNotIn(b"PRIVATE_CMD_8482",db.read_bytes())

    def personal(self,op,sample=None,value=0):
        s=sample or {}
        return manager["manage"](self.home,PLUGINS/"context-notifier/dashboard.py","personal",
            dict(op=op,sid=s.get("sid"),token=s.get("personalToken"),value=value))

    def explain(self,s):
        return manager["manage"](self.home,PLUGINS/"context-notifier/dashboard.py","explain",
            dict(sid=s["sid"],token=s.get("personalToken"),stamp=s["adviceStamp"],choice=s["advice"]))

    def test_explain_bounds_and_stale(self):
        self.options(suggest=True,minModel=1)
        s=self.sample("세 줄 요약")
        r=self.explain(s)
        self.assertIn("범위 적용  Sol Low",r["explanation"])
        self.assertIn("최종 추천  "+s["advice"],r["explanation"])
        self.assertIn("꺼져",r["personalAnalysis"])
        self.assertIn("error",self.explain(dict(s,adviceStamp=-1)))
        self.assertIn("error",self.explain(dict(s,advice="Terra High")))

    def test_explain_feedback_freeze_and_scope(self):
        self.options(suggest=True)
        self.personal("enable")
        one=self.sample("세 줄 요약")
        self.personal("vote",one,1)
        two=self.sample("세 줄 요약")
        self.personal("vote",two,1)
        self.assertIn("error",self.explain(one))
        result=self.explain(two)
        self.assertIn("보정 +0",result["explanation"])
        self.assertIn("한 단계 높게",result["personalAnalysis"])
        three=self.sample("세 줄 요약")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            core["personal"]["record"](db,dict(three,requestModel="Astra",requestEffort="High"))
            db.execute("INSERT INTO personal_votes VALUES('hidden','other-project','검증',1)")
        result=self.explain(three)
        self.assertIn("보정 +1",result["explanation"])
        self.assertIn("추천 일치 0/1건",result["personalAnalysis"])
        self.assertNotIn("검증",result["personalAnalysis"])
        for private in (three["sid"],three["personalToken"],str(self.home)):
            self.assertNotIn(private,str(result))

    def test_weekly_copy_and_empty(self):
        period=dict(first="2026-12-14",last="2026-12-17")
        view=dict(requests=5,chats=2,projectKey="private-id",label="private-project",
                  values=[100],bars=[10,60,30,0],
                  analysis=dict(baseline="2026-12-07 ~ 12-10 08:00",comparison=["직전 기록 없음"],
                                ranking=[dict(title="private-chat",handoff=True)]),
                  routing=dict(models=[dict(name="Sol",pct=60)],compared=4,same=2,matchPct=50))
        text=manager["weekly"](period,view,True,"08:00")
        for item in ("선택 프로젝트","부분 집계","12.15","60.0%","2/4건","활동 3일","인수인계"):
            self.assertIn(item,text)
        self.assertNotIn("private",text)
        self.assertIn("없습니다",manager["weekly"](period,dict(requests=0),False,"08:00"))
        self.assertIn("비교 기록 없음",manager["weekly"](period,dict(view,routing={}),False,"08:00"))

    def test_style_and_personal_direction(self):
        self.options(suggest=True)
        self.personal("enable")
        for style,direction in ((2,1),(0,-1)):
            self.options(bias=style)
            self.personal("bias",self.sample("세 줄 요약"),direction)
            current=self.sample("세 줄 요약")
            self.assertEqual(current["personalShift"],0)
            self.assertIn("단계 제한",self.explain(current)["explanation"])
            self.personal("bias",current,-direction)
            self.assertEqual(self.sample("세 줄 요약")["personalShift"],-direction)

    def test_personal_feedback_and_reset(self):
        self.options(suggest=True)
        self.assertFalse(self.sample("세 줄 요약")["personalEnabled"])
        self.personal("enable")
        one=self.sample("세 줄 요약")
        self.assertEqual(one["personalTask"],"요약·편집")
        for vote in (-1,1,1):
            self.assertTrue(self.personal("vote",one,vote)["saved"])
        self.assertIn("평가 1건",self.sample()["personalVotes"])
        two=self.sample("세 줄 요약")
        self.assertEqual(two["advice"],"Terra Low")
        self.assertIn("error",self.personal("vote",one,1))
        self.personal("vote",two,1)
        self.assertEqual(self.sample()["advice"],"Terra Low")
        three=self.sample("세 줄 요약",1)
        self.assertEqual(three["advice"],"Sol Medium")
        self.personal("model",three,2)
        self.personal("bias",three,1)
        self.assertEqual(self.sample(index=1)["advice"],"Sol Medium")
        limited=self.sample("세 줄 요약")
        self.assertEqual(limited["advice"],"Astra Medium")
        self.assertEqual(limited["personalShift"],1)
        other=self.sample("API 뜻이 뭐야?")
        self.assertEqual(other["personalModel"],-1)
        self.assertEqual(other["personalBias"],1)
        self.assertIn("평가 0건",other["personalVotes"])
        self.options(maxModel=1,maxEffort=1)
        self.assertEqual(self.sample("세 줄 요약")["advice"],"Sol Medium")
        self.personal("disable")
        self.assertNotIn("personalToken",self.sample("세 줄 요약"))
        self.personal("enable")
        self.assertEqual(self.sample("세 줄 요약")["personalModel"],2)
        self.personal("reset")
        self.personal("enable")
        fresh=self.sample("세 줄 요약")
        self.assertEqual(fresh["advice"],"Terra Low")
        self.assertEqual(fresh["personalModel"],-1)
        self.assertIn("평가 0건",fresh["personalVotes"])

    def test_calibration_frozen_and_bounded(self):
        self.options(suggest=True,bias=2,minModel=2)
        self.personal("enable")
        prompt="세 줄 요약"
        before=self.sample(prompt)
        self.assertEqual(before["advice"],"Astra Low")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            for i in range(5):
                db.execute("INSERT INTO personal_use SELECT ?,project,task,'Astra','Medium',0 FROM personal_current",(str(i),))
        self.assertEqual(self.sample()["advice"],"Astra Low")
        after=self.sample(prompt)
        self.assertEqual(after["advice"],"Astra Medium")
        self.assertIn("반복 사용 5/5",self.explain(after)["explanation"])
        self.options(maxEffort=0)
        self.assertEqual(self.sample(prompt)["advice"],"Astra Low")
        self.options(maxEffort=2)
        self.assertTrue(self.personal("vote",self.sample(prompt),-1)["saved"])
        self.assertEqual(self.sample(prompt)["personalCalibration"],"")
        self.personal("reset")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_pattern").fetchone()[0],0)

    def test_pattern_threshold_and_retention(self):
        personal=core["personal"]
        with closing(sqlite3.connect(":memory:")) as db:
            personal["schema"](db)
            pattern=lambda:personal["pattern"](db,"project","검증")
            for i in range(4):
                db.execute("INSERT INTO personal_use VALUES(?,'project','검증','Astra','Medium',?)",(str(i),i==3))
            self.assertIsNone(pattern())
            db.execute("INSERT INTO personal_use VALUES('4','project','검증','Sol','Low',0)")
            self.assertEqual(pattern(),("Astra","Medium",4,5))
            db.execute("UPDATE personal_use SET matched=1")
            self.assertIsNone(pattern())
            db.execute("INSERT INTO personal_pattern SELECT token,model,effort,5,5 FROM personal_use")
            self.assertEqual(pattern(),("Astra","Medium",4,5))
            db.execute("INSERT INTO personal_use VALUES('5','project','검증','Sol','Low',0)")
            self.assertIsNone(pattern())

    def test_sparse_task_requires_consistent_local_and_project_usage(self):
        personal=core["personal"]
        with closing(sqlite3.connect(":memory:")) as db:
            personal["schema"](db)
            def add(key,task,effort="Medium",project="p",match=0):
                db.execute("INSERT INTO personal_use VALUES(?,?,?,'Astra',?,?)",
                           (key,project,task,effort,match))
            trend=lambda:personal["pattern"](db,"p","검증")
            for i in range(7):
                add(str(i),"일반")
            add("other","검증",project="other")
            self.assertIsNone(trend())
            add("first","검증")
            self.assertEqual(trend(),("Astra","Medium",8,8))
            add("different","일반","High")
            self.assertIsNone(trend())
            for i in range(3):
                add("more"+str(i),"일반")
            self.assertEqual(trend(),("Astra","Medium",11,12))
            add("conflict","검증","High")
            for i in range(10):
                add("last"+str(i),"일반")
            self.assertIsNone(trend())
            db.execute("DELETE FROM personal_use WHERE task='검증'")
            self.assertIsNone(trend())

    def test_extended_calibration_preserves_complexity_and_limits(self):
        personal=core["personal"]
        with closing(sqlite3.connect(":memory:")) as db:
            personal["schema"](db)
            db.executescript("INSERT INTO personal_state VALUES(1,1); CREATE TABLE advice_context(session,reason,level);"
                             "CREATE TABLE tray_recent(session); INSERT INTO tray_recent VALUES('s');")
            def check(intent,level,expected,model="Astra",minimum=0):
                db.execute("DELETE FROM advice_context")
                db.execute("INSERT INTO advice_context VALUES('s',?,?)",(intent,level))
                personal["capture"](db,"s","p")
                advice,hint=personal["profile"](db,"s",model+" High",(2,0,2,minimum,2))
                self.assertEqual(advice,model+" "+expected,intent)
                self.assertEqual(bool(hint["personalCalibration"]),expected=="Medium")
            for task in personal["TASKS"]:
                for i in range(5):
                    db.execute("INSERT INTO personal_use VALUES(?,'p',?,'Astra','Medium',0)",(task+str(i),task))
            check("implement",1,"Medium")
            check("reason",2,"Medium")
            check("reason",2,"High",minimum=2)
            check("reason",2,"High",model="Sol")
            for reason in ("risk","delivery","wide_test","reason","failed_runs"):
                check(reason,3,"High")
            for reason in ("retry","wide","changed_files"):
                check(reason,2,"High")
            db.execute("INSERT INTO personal_votes VALUES('v','p','분석',1)")
            check("reason",2,"High")

    def test_personal_scopes_and_caps(self):
        self.options(suggest=True)
        self.personal("enable")
        for i in range(22):
            s=self.sample("세 줄 요약")
            self.personal("vote",s,0)
            with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
                core["personal"]["record"](db,dict(s,requestModel="Astra",requestEffort="High"))
        result=self.sample()
        self.assertIn("평가 5건",result["personalVotes"])
        self.assertIn("최근 20건",result["personalUsage"])
        self.assertIn("반복 불일치",result["personalUsage"])
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            core["personal"]["capture"](db,self.ids[0],"other-project")
        result=self.sample()
        self.assertIn("평가 0건",result["personalVotes"])
        self.assertIn("기록 없음",result["personalUsage"])

    def test_repair_isolated_and_idempotent(self):
        from datetime import datetime, timezone
        self.options(suggest=True)
        self.personal("enable")
        old=self.sample("세 줄 요약")
        foreground=self.sample("세 줄 요약",1)
        sid=self.ids[0]
        path=self.home/"sessions"/(sid+".jsonl")
        now=datetime.now(timezone.utc).isoformat()
        def write(owner):
            records=[
                ("session_meta",dict(id=owner)),
                ("event_msg",dict(type="task_started",turn_id="new")),
                ("turn_context",dict(turn_id="new",model="gpt-6.3-astra",effort="medium")),
                ("event_msg",dict(type="item_completed",thread_id=sid,turn_id="new",
                  item=dict(type="UserMessage",content=[dict(type="text",text="정상적으로 동작하는지 확인해 줘.")])))]
            path.write_bytes(b"".join((json.dumps(dict(timestamp=now,type=kind,payload=payload))+"\n").encode() for kind,payload in records))
        def hook(turn="new",name="PreToolUse"):
            core["notify"]["handle"](dict(hook_event_name=name,session_id=sid,turn_id=turn,
                cwd=str(self.home),transcript_path=str(path)),self.data,self.home)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("UPDATE advice_context SET stamp=stamp-100 WHERE session=?",(sid,))
        write(self.ids[1])
        hook()
        self.assertFalse(self.sample().get("advice"))
        write(sid)
        hook("wrong")
        self.assertFalse(self.sample().get("advice"))
        hook()
        recovered=self.sample()
        self.assertTrue(recovered["adviceRecovered"])
        self.assertEqual(recovered["personalTask"],"검증")
        self.assertIn("추천 복구",self.explain(recovered)["explanation"])
        self.assertNotEqual(recovered["personalToken"],old["personalToken"])
        hook()
        hook(name="Stop")
        self.assertEqual(self.sample()["personalToken"],recovered["personalToken"])
        self.assertEqual(self.sample(index=1)["personalToken"],foreground["personalToken"])
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT session FROM tray_input").fetchone()[0],self.ids[1])
            self.assertEqual(db.execute("SELECT count(*) FROM recommendation_log").fetchone()[0],1)

    def test_delayed_submission_keeps_latest_and_advice(self):
        import time
        self.options(suggest=True)
        now=time.time()
        self.sample("newer",1)
        # Simulate a hook that started before the other writer acquired SQLite.
        real_time=time.time
        with patch("time.time",side_effect=iter([now-5]+[real_time()]*1000)):
            self.sample("older",0)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT session FROM tray_input").fetchone()[0],self.ids[1])
            self.assertEqual(db.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 1").fetchone()[0],self.ids[1])
            self.assertEqual(db.execute("SELECT count(*) FROM advice_context").fetchone()[0],2)

    def test_widget_settings_and_legacy_schema(self):
        with closing(sqlite3.connect(self.data/"archive.sqlite3")) as db,db:
            db.executescript("CREATE TABLE options(id,percent,warning,completion,days,widget,motion,automatic);"
                             "INSERT INTO options VALUES(1,85,1,1,20,0,1,0);")
        with patch.dict(manager["load"].__globals__,startup=lambda:False):
            old=manager["load"](self.data)
            self.assertEqual(old["widgetMode"],0)
            self.assertFalse(old["widget"])
            self.assertFalse(old["widgetTitle"])
            self.options(widgetTitle=True)
            self.assertTrue(manager["load"](self.data)["widgetTitle"])
            self.options(widgetTitle=False)
            for change in (dict(widgetMode=3),dict(widgetTheme=-1),dict(widgetDisplay=-1),dict(widgetOpacity=0)):
                with self.assertRaises(ValueError):
                    manager["save"](self.data,dict(old,**change),manager["revision"](old),True)
            self.options(widgetMode=2,widgetTheme=2,widgetOpacity=70,widgetDisplay=3)
            self.assertEqual(manager["load"](self.data)["percent"],85)
            with self.assertRaises(ValueError):
                manager["save"](self.data,old,manager["revision"](old),True)
            with closing(sqlite3.connect(self.data/"archive.sqlite3")) as db,db:
                db.execute("UPDATE widget_layout SET opacity=0")
            self.assertEqual(manager["load"](self.data),old)

    def test_gap_diagnosis_dedup_and_recovery(self):
        self.options(suggest=True)
        sid=self.ids[0]
        path=self.home/"sessions"/(sid+".jsonl")
        from datetime import datetime,timezone
        # Only persistence is delayed. The turn started at submission.
        turn_time = datetime.now(timezone.utc).isoformat()
        self.sample("private")
        event=dict(hook_event_name="Stop",session_id=sid,turn_id="gap-key",
                   transcript_path=str(path),cwd=str(self.home))
        def stop():
            core["notify"]["handle"](event,self.data,self.home)
            return manager["diagnostics"](self.data)["diagnosis"]
        for _ in range(2):
            d=stop()
            self.assertIn("설정 1",d)
            self.assertNotIn("gap-key",d)
        path.write_text(json.dumps(dict(timestamp=turn_time,type="turn_context",
            payload=dict(turn_id="gap-key",model="gpt-6.3-astra",effort="high")))+"\n")
        d=stop()
        self.assertIn("추천 저장  1건",d)
        self.assertIn("설정 0",d)
        self.assertNotIn(b"gap-key",(self.data/"notifications.sqlite3").read_bytes())

    def test_stop_records_verified_recommendation_only_once(self):
        from datetime import datetime, timezone
        self.options(suggest=True)
        sid=self.ids[0]
        path=self.home/"sessions"/(sid+".jsonl")
        now=datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(dict(timestamp=now,type="turn_context",
            payload=dict(turn_id="turn-private",model="gpt-6.3-astra",effort="high")))+"\n")
        self.personal("enable")
        self.sample("PRIVATE_REQUEST 일반 작업")
        with path.open("a") as f:
            f.write(json.dumps(dict(timestamp=now,type="event_msg",payload=dict(type="token_count",
                rate_limits=dict(plan_type="self_serve_business_prolite"))))+"\n")
        def stop(turn):
            core["notify"]["handle"](dict(hook_event_name="Stop",session_id=sid,turn_id=turn,
                transcript_path=str(path),cwd=str(self.home)),self.data,self.home)
        stop("wrong")
        stop("turn-private")
        stop("turn-private")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT model,effort,matched FROM personal_use").fetchall(),[("Astra","High",0)])
            metrics=db.execute("SELECT turn_hash,version,baseline,task FROM recommendation_metrics").fetchall()
            self.assertEqual(metrics,[(core["turn_key"](sid,"turn-private"),"1.6.1","Astra Medium","일반")])
            rows=db.execute("SELECT turn_hash,choice FROM recommendation_log").fetchall()
            self.assertEqual(rows,[(core["turn_key"](sid,"turn-private"),"Astra Medium")])
        self.options(suggest=False)
        self.personal("reset")
        path.write_text(path.read_text().replace("turn-private","another-turn"))
        stop("another-turn")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM recommendation_log").fetchone()[0],1)
        for db in self.data.glob("*.sqlite3"):
            for marker in (b"PRIVATE_REQUEST",b"turn-private"):
                self.assertNotIn(marker,db.read_bytes())

    def test_plan_matrix(self):
        recommend = core["recommendation"]
        for plan, expected in [
            ("plus", ["Terra Low", "Sol Low", "Sol Medium", "Sol High", "Astra High"]),
            ("pro", ["Sol Low", "Astra Low", "Astra Medium", "Astra High", "Astra High"]),
        ]:
            for level, choice in zip([0, 4, 1, 2, 3], expected):
                self.assertEqual(recommend(plan, level, False), (choice, plan.title()))
        self.assertEqual(recommend("plus", 0, True), ("Sol Low", "Plus"))
        for plan in [None, "enterprise", "free", "unknown_pro"]:
            self.assertEqual(recommend(plan, 1, False), ("Sol Medium", "기본"))

    def test_business_prolite_uses_pro_policy(self):
        recommend = core["recommendation"]
        for level in range(5):
            for floor in (False, True):
                self.assertEqual(recommend("self_serve_business_prolite", level, floor),
                                 recommend("pro", level, floor))
        self.assertEqual(recommend("business", 1, False), ("Sol Medium", "기본"))

    def test_local_plan_per_request(self):
        from datetime import datetime, timezone, timedelta
        self.options(suggest=True)
        path = self.home/"sessions"/(self.ids[0]+".jsonl")
        def usage(plan, age=0):
            now = datetime.now(timezone.utc)-timedelta(seconds=age)
            with path.open("a") as stream:
                stream.write(json.dumps(dict(type="event_msg", timestamp=now.isoformat(),
                    payload=dict(type="token_count", rate_limits=dict(plan_type=plan))))+"\n")
        self.sample("API 뜻이 뭐야?")
        usage("pro", 300)
        self.assertEqual(self.sample()["advicePolicy"], "기본")
        usage("pro")
        self.assertEqual(self.sample()["advice"], "Astra Low")
        self.assertEqual(self.sample("일반 작업",1)["advicePolicy"], "기본")
        usage("self_serve_business_prolite")
        self.assertEqual(self.sample()["advicePolicy"], "Pro")
        self.assertEqual(self.sample()["advice"], "Astra Low")
        usage("plus")
        self.assertEqual(self.sample()["advice"], "Sol Low")
        self.assertEqual(self.sample()["advicePolicy"], "Plus")
        usage(None)
        self.assertEqual(self.sample()["advicePolicy"], "기본")
        usage("pro")
        with path.open("a") as stream:
            stream.write('{"type":"event_msg","payload":{"type":"task_started"}}\n')
        self.assertEqual(self.sample()["advicePolicy"], "기본")
        self.options(suggest=False)
        self.assertNotIn("advicePolicy",self.sample())

    def test_delayed_message_identity_and_skip_diagnostics(self):
        from datetime import datetime, timezone
        self.options(suggest=True)
        sid=self.ids[0]
        path=self.home/"sessions"/(sid+".jsonl")
        core["notify"]["handle"](dict(hook_event_name="UserPromptSubmit",session_id=sid,
            turn_id="verified",model="gpt-6.3-astra",prompt="정상적으로 동작하는지 확인해 줘.",
            cwd=str(self.home),transcript_path=str(path)),self.data,self.home)
        stamp=self.sample()["adviceStamp"]
        def check(delay,turn="verified",owner=sid):
            def at(delta):
                return datetime.fromtimestamp(stamp+delta,timezone.utc).isoformat()
            path.write_bytes(b"".join((json.dumps(x)+"\n").encode() for x in (
                dict(type="turn_context",timestamp=at(-120),payload=dict(turn_id=turn,model="astra",effort="medium")),
                dict(type="event_msg",timestamp=at(delay),payload=dict(type="item_completed",
                     thread_id=owner,turn_id=turn,item=dict(type="UserMessage"))))))
            return core["request"](self.home,"snapshot",[sid])
        for delay in (3,11,180):
            result=check(delay)
            self.assertEqual(result["current"]["adviceStatus"],"요청 ID 일치")
            self.assertEqual(result["current"]["requestEffort"],"Medium")
            self.assertTrue(result["pending"][0]["advice"])
        for result,reason in ((check(0,"different"),"요청 ID 불일치"),
                              (check(0,owner=self.ids[1]),"대화 ID 불일치"),
                              (check(11,None),"새 입력 감지")):
            self.assertNotIn("advice",result["current"])
            self.assertIn(reason,result["current"]["adviceStatus"])
            self.assertEqual(result["pending"],[])
        self.assertEqual(check(10,None)["current"]["adviceStatus"],"입력 시각 확인")
        self.options(suggest=False)
        self.assertIn("추천 꺼짐",self.sample()["adviceStatus"])

    def test_compare_latest_turn(self):
        from datetime import datetime, timezone, timedelta
        self.options(suggest=True)
        path = self.home/"sessions"/(self.ids[0]+".jsonl")
        now = datetime.now(timezone.utc)
        def record(effort, model="gpt-6.3-astra", age=0):
            with path.open("a") as stream:
                stream.write(json.dumps(dict(type="turn_context", timestamp=(now-timedelta(seconds=age)).isoformat(),
                                             payload=dict(model=model, effort=effort)))+"\n")
        record("medium")
        result = self.sample("동시성 분석")
        self.assertEqual(result["requestEffort"], "Medium")
        self.assertGreater(result["adviceStamp"], 0)
        self.assertEqual(result["adviceComparison"], "모델 일치 · 추론 높이기")
        record("high")
        self.assertEqual(self.sample()["adviceComparison"], "추천과 일치")
        self.assertEqual(self.sample("세 줄 요약")["adviceComparison"], "모델 낮추기 · 추론 낮추기")
        for args in [("high","sol"), ("high","astra",180), ("invalid",), (None,)]:
            record(*args)
            self.assertIsNone(self.sample()["requestEffort"])
        record("medium", age=180)
        with path.open("a") as stream:
            stream.write(json.dumps(dict(type="event_msg", timestamp=now.isoformat(),
                payload=dict(type="item_completed", item=dict(type="UserMessage"))))+"\n")
        self.assertEqual(self.sample()["requestEffort"], "Medium")
        with path.open("a") as stream:
            stream.write('{"type":"event_msg","payload":{"type":"task_started"}}\n')
        self.assertIsNone(self.sample()["requestEffort"])
        self.assertEqual(core["comparison"]("Terra", "High", "Sol Medium"), "모델 높이기 · 추론 낮추기")
        self.assertEqual(core["comparison"]("Luna", None, "Sol Medium"), "모델 비교 불가 · 추론 미확인")

    def test_isolation_and_privacy(self):
        self.options(suggest=True)
        result = self.sample("SMR_PRIVATE_7842 동시성 분석")
        self.assertEqual(result["advice"],"Astra High")
        self.assertEqual("Astra",result["requestModel"])
        self.assertEqual(self.sample("일반 기능 추가",1)["advice"],"Sol Medium")
        self.assertEqual(self.sample("응, 수정해 줘")["advice"],"Astra High")
        self.assertEqual(self.sample("세 줄 요약")["advice"],"Terra Low")
        for path in self.data.glob("*.sqlite3"):
            self.assertNotIn(b"SMR_PRIVATE_7842",path.read_bytes())

    def test_reported_intent_and_actual_question(self):
        self.options(suggest=True)
        self.sample("동시성 문제 원인 분석")
        self.sample("응, 수정해 줘")
        for text in ("그럼 지금까지 개발한 내용을 간단하게 세 줄로 요약해 줘.",
                     "그럼 일단 지금까지 작업한 내용을 간단하게 세 줄로 요약해 줘."):
            self.assertEqual(self.sample(text)["advice"], "Terra Low")
        check = self.sample("방금 세 줄로 요약해 달라고 두 번 요청했는데 실제로 추천 모델이 Terra Low로 변경됐는지 확인해 줘.")
        self.assertEqual(check["advice"], "Sol Medium")
        self.assertIn("확인", check["adviceDetail"])
        self.assertEqual(self.sample("아까 분석한 문제를 수정해 줘")["advice"], "Astra High")
        self.assertEqual(self.sample("그럼 단순 키워드 매칭이 아니라 대화의 문맥과 실제 요청 의도를 파악해서 모델이랑 추론 수준을 추천하도록 고도화해 줘.")["advice"], "Sol High")

    def test_task_focus_and_topic_reset(self):
        self.options(suggest=True)
        self.assertEqual(self.sample("재고 동시성 오류의 근본 원인을 분석해 줘")["advice"], "Astra High")
        self.assertEqual(self.sample("그러면 해결 방법은?")["advice"], "Astra High")
        self.assertEqual(self.sample("방금 동시성 분석 결과만 세 줄로 요약해 줘")["advice"], "Terra Low")
        self.assertEqual(self.sample("한 줄 더 짧게")["advice"], "Terra Low")
        self.assertEqual(self.sample("아까 분석한 문제를 수정해 줘")["advice"], "Astra High")
        self.assertEqual(self.sample("다른 주제로 넘어가자. 번역 기능을 추가해 줘")["advice"], "Sol Medium")
        self.assertEqual(self.sample("응 그대로 진행해")["advice"], "Sol Medium")
        self.assertEqual(self.sample("같은 오류가 또 발생해")["advice"], "Sol High")
        self.assertEqual(self.sample("여전히 같은 오류야")["advice"], "Astra High")

    def test_scope_and_multiple_actions(self):
        self.options(suggest=True)
        for text, expected in [
            ("‘데드락 원인 분석해 줘’라는 문장을 영어로 번역해 줘", "Terra Low"),
            ("요약하지 말고 실제 반영 여부를 검증해 줘", "Sol Medium"),
            ("동시성 문제를 분석하고 그 결과를 세 줄로 요약해 줘", "Astra High"),
            ("요약 기능이 왜 실패하는지 코드와 로그를 대조해 줘", "Sol High"),
            ("번역 결과가 맞는지 확인해 줘", "Sol Medium"),
            ("Verify that the summary was saved", "Sol Medium"),
            ("Summarize the previous architecture review", "Terra Low"),
            ("이전 작업과 무관하게 진행해 줘", "Sol Medium"),
            ("코드 샘플\n```\n동시성 분석\n```\n이걸 세 줄로 정리해 줘", "Terra Low"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.sample(text)["advice"], expected)

    def test_generation_and_chat_boundaries(self):
        self.options(suggest=True)
        self.sample("동시성 분석")
        self.assertEqual(self.sample("그대로 진행해 줘", 1)["advice"], "Sol Medium")
        self.options(minModel=1)
        self.assertEqual(self.sample("그대로 진행해 줘")["advice"], "Sol Medium")
        self.assertEqual(self.sample("아키텍처 문서를 두 줄로 요약해 줘")["advice"], "Sol Low")

    def test_expiry_and_resume_after_verification(self):
        self.options(suggest=True)
        self.sample("동시성 문제 원인 분석")
        self.assertEqual(self.sample("요약해 줘")["advice"], "Terra Low")
        self.assertEqual(self.sample("방금 요약된 게 맞는지 확인해 줘")["advice"], "Sol Medium")
        self.assertEqual(self.sample("아까 문제를 해결해 줘")["advice"], "Astra High")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            db.execute("UPDATE advice_context SET stamp=stamp-21601")
        self.assertEqual(self.sample("응, 수정해 줘")["advice"], "Sol Medium")

    def test_long_paste_and_topic_change(self):
        self.options(suggest=True)
        self.assertEqual(self.sample("데드락 분석 결과\n"+"내용 "*4000+"\n위 내용을 요약해 줘")["advice"], "Terra Low")
        self.assertEqual(self.sample("'동시성 분석'이라는 이름이 표시되는지 확인해 줘")["advice"], "Sol Medium")
        self.sample("재고 데이터 정합성 검토")
        self.assertEqual(self.sample("별개로 새 작업을 진행해 줘")["advice"], "Sol Medium")
