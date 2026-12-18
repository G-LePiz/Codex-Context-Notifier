"""Synthetic daily/weekly counter checks. No live app or account required."""
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import json
import os
import sys
import subprocess
import runpy
import sqlite3
import tempfile
import unittest
from uuid import uuid4

P = Path(__file__).resolve().parents[1]/"plugins"
CORE = runpy.run_path(str(P/"context-notifier/dashboard.py"))
STATS = runpy.run_path(str(P/"context-notifier/hooks/usage_stats.py"))
REPORT = STATS["report"]


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.data = self.home/"data"
        for d in ("data","sessions","archived_sessions"):
            (self.home/d).mkdir()
        self.now = datetime(2026,12,15,12)
        self.meta = sqlite3.connect(self.home/"state_1.sqlite")
        self.addCleanup(self.meta.close)
        self.meta.execute("""CREATE TABLE threads(id,creator_account_id,creator_user_id,cwd,
            archived,source,attached_thread_parent_id,rollout_path,created_at)""")
        self.meta.execute("CREATE TABLE thread_spawn_edges(child_thread_id)")
        self.sid,self.path = self.chat()
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("CREATE TABLE tray_recent(session)")
            db.execute("INSERT INTO tray_recent VALUES(?)",(self.sid,))

    def chat(self,folder="team/project",account=1,user=2,archive=0,source="vscode",parent=None,suffix=False):
        key = str(uuid4())
        name = key+("_"+str(uuid4()) if suffix else "")+".jsonl"
        path = self.home/("archived_sessions" if archive else "sessions")/name
        path.write_text(json.dumps(dict(type="session_meta",payload=dict(id=key)))+"\n")
        self.meta.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)",
                          (key,account,user,str(self.home/folder),archive,source,parent,str(path),
                           (self.now-timedelta(days=60)).timestamp()))
        self.meta.commit()
        return key,path

    def append(self,path,when,cumulative,used):
        info=dict(total_token_usage=dict(total_tokens=cumulative),
                  last_token_usage=dict(total_tokens=used,input_tokens=used-1,output_tokens=1,
                                        cached_input_tokens=2,reasoning_output_tokens=1))
        with path.open("a") as f:
            f.write(json.dumps(dict(timestamp=when.astimezone().isoformat(),type="event_msg",ordinal=2,
                                   payload=dict(type="token_count",info=info)))+"\n")

    def report(self):
        return REPORT(CORE,self.home,self.data,self.sid,self.now.timestamp())

    def test_model_turns_and_scenario(self):
        def event(kind, payload):
            with self.path.open("a") as stream:
                stream.write(json.dumps(dict(type=kind,timestamp=self.now.astimezone().isoformat(),payload=payload))+"\n")
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db, db:
            db.execute("CREATE TABLE recommendation_log(turn_hash PRIMARY KEY,stamp,choice)")
            total=0
            for turn,model,effort,choice in [
                ("a","astra","high","Astra Medium"),("b","sol","medium","Sol Medium"),
                ("c","sol","low","Astra High"),("d","terra","high","Sol Low"),
                ("e","astra","medium",None)]:
                event("turn_context",dict(turn_id=turn,model="gpt-6-"+model,effort=effort))
                if choice:
                    db.execute("INSERT INTO recommendation_log VALUES(?,?,?)",
                               (CORE["turn_key"](self.sid,turn),self.now.timestamp(),choice))
                for _ in range(2):
                    total+=10
                    self.append(self.path,self.now,total,10)
                    self.append(self.path,self.now,total,10)
            event("event_msg",dict(type="task_started"))
            self.append(self.path,self.now,110,10)
        result=self.report()
        for period in result["reports"]:
            for view in [period["overall"]]+period["projects"]:
                for field in ("models","efforts"):
                    self.assertEqual(sum(x["tokens"] for x in view["routing"][field]),view["values"][0])
        r=result["reports"][0]["overall"]["routing"]
        self.assertEqual((r["turns"],r["compared"],r["matchPct"]),(5,4,25))
        for key in ("same","higher","lower","mixed"):
            self.assertEqual(r[key],1)
        self.assertEqual((r["eligible"],r["scenario"]),(2,[0,1]))
        self.assertEqual(r["models"][-1]["name"],"미확인")
        query=STATS["query"]("오늘 추천 일치율 알려줘")
        self.assertEqual(query,(0,None,"routing"))
        self.assertIn("25.0%",STATS["describe"](result,query,None))

        self.assertIn("버전 미상  25.0% (1/4) · 버전 간 비교 제외",r["performance"])
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("CREATE TABLE recommendation_metrics(turn_hash PRIMARY KEY,version,baseline,task)")
            for turn,version,baseline in [("a","1.2.9","Astra High"),("b","1.2.12","Sol High"),
                                          ("c","1.2.12",None)]:
                db.execute("INSERT INTO recommendation_metrics VALUES(?,?,?,?)",
                           (CORE["turn_key"](self.sid,turn),version,baseline,"검증"))
        result=self.report()
        for view in (result["reports"][0]["overall"],result["reports"][0]["projects"][0]):
            r=view["routing"]
            lines="\n".join(r["performance"])
            self.assertEqual(r["compared"],4)
            for expected in ("v1.2.9  0.0% (0/1)","v1.2.12  50.0% (1/2) · 이전 대비 +50.0%p",
                             "버전 미상  0.0% (0/1)","보정 전 50.0% (1/2) → 최종 50.0% (1/2)",
                             "불일치 → 일치 1건 · 일치 → 불일치 1건","검증  33.3% (1/3)",
                             "모델 50.0% (2/4) · 추론 25.0% (1/4)","표본 부족 (4/10)"):
                self.assertIn(expected,lines)
        for phrase in ("추천 성과","버전별 추천 일치율","개인화 보정 효과"):
            q=STATS["query"]("오늘 "+phrase+" 알려줘")
            self.assertEqual(q,(0,None,"routing"))
            self.assertIn("보정 전 50.0%",STATS["describe"](result,q,None))

    def test_recent_completed_order_and_invalid_details(self):
        rows=[((i,i,"1.2.12",None,"개발"),"Sol High","Sol High" if i>=90 else "Sol Low")
              for i in reversed(range(100))]
        rows.append(((0,0,"private","secret","secret"),"Sol Low","Sol Medium"))
        lines="\n".join(STATS["performance"](rows))
        self.assertIn("최근 10건  100.0% (10/10)",lines)
        self.assertIn("최근 50건  20.0% (10/50)",lines)
        self.assertIn("최근 100건  10.0% (10/100)",lines)
        self.assertNotIn("private",lines)
        self.assertNotIn("secret",lines)

    def test_no_recommendations_no_savings_estimate(self):
        self.append(self.path,self.now,80,80)
        r=self.report()["reports"][0]["overall"]["routing"]
        self.assertIsNone(r["matchPct"])
        self.assertIsNone(r["scenario"])
        self.assertEqual(r["models"][0]["name"],"미확인")

    def test_dates_and_sums(self):
        total=0
        for day in (30,29,9,8,7,6,2,1,0):
            total+=10
            self.append(self.path,self.now-timedelta(days=day,hours=12),total,10)
        self.append(self.path,self.now+timedelta(seconds=1),total+5,5)
        periods=self.report()["reports"]
        self.assertEqual([p["overall"]["values"][0] for p in periods],[10,40,20,40,80,70])
        self.assertEqual(periods[0]["overall"]["bars"][0],10)
        self.assertEqual(periods[3]["first"],"2026-12-07")
        self.assertEqual(periods[3]["last"],"2026-12-13")
        self.assertEqual(periods[3]["overall"]["bars"],[10,10,10,0,0,0,10])
        for p in periods:
            v=p["overall"]
            self.assertEqual(v["values"][0],sum(v["bars"]))
            self.assertEqual(v["values"][0],sum(g["values"][0] for g in p["projects"]))

    def test_duplicate_reset_partial_and_long_values(self):
        for total,last in [(3000000000,3000000000),(3000000000,3000000000),(9,9),(20,11),(900,13)]:
            self.append(self.path,self.now,total,last)
        with self.path.open("ab") as f:
            f.write(b'{"type":"event_msg","payload":{"type":"token_count","info":{}}}')
        r=self.report()
        o=r["reports"][0]["overall"]
        self.assertEqual(o["values"],[3000000033,3000000029,4,8,4])
        self.assertEqual(o["requests"],4)
        self.assertEqual(r["coverage"]["duplicates"],1)
        self.assertEqual(r["coverage"]["discontinuities"],2)

    def test_compressed_rollout(self):
        def pack(data):
            # Single-segment Zstandard frame with raw blocks.
            blocks=[data[i:i+65536] for i in range(0,len(data),65536)]
            return b"\x28\xb5\x2f\xfd\xa0"+len(data).to_bytes(4,"little")+b"".join(
                (8*len(b)+(i==len(blocks)-1)).to_bytes(3,"little")+b for i,b in enumerate(blocks))
        self.append(self.path,self.now,15,15)
        raw=self.path.read_bytes()
        packed=self.path.with_suffix(".jsonl.zst")
        packed.write_bytes(pack(raw))
        expected=self.report()
        self.assertEqual(expected["coverage"]["compressed"],0)
        self.path.unlink()
        packed.write_bytes(pack(raw.splitlines(True)[0]+b" "*524288+b"\n"+raw.splitlines(True)[1]))
        actual=self.report()
        self.assertEqual(actual["coverage"]["compressed"],1)
        self.assertEqual(actual["reports"],expected["reports"])
        for bad in (pack(raw)[:-1],pack(raw.replace(self.sid.encode(),str(uuid4()).encode())),b"bad"):
            packed.write_bytes(bad)
            result=self.report()
            self.assertEqual(result["coverage"]["unavailable"],1)
            self.assertEqual(result["coverage"]["files"],0)

    def test_coverage_scope_and_paths(self):
        self.append(self.path,self.now,15,15)
        key,arch=self.chat("second/project",archive=1,suffix=True)
        self.append(arch,self.now,12,12)
        for kwargs in (dict(account=3),dict(user=4),dict(source='{"subagent":{}}'),dict(parent=self.sid)):
            self.append(self.chat(**kwargs)[1],self.now,900,900)
        child,path=self.chat()
        self.append(path,self.now,555,555)
        self.meta.execute("INSERT INTO thread_spawn_edges VALUES(?)",(child,))
        self.chat()[1].unlink()
        other,unused=self.chat()
        self.meta.execute("UPDATE threads SET rollout_path=? WHERE id=?",(str(self.path),other))
        self.meta.commit()
        before={p:p.stat().st_mtime_ns for p in self.home.rglob("*") if p.is_file()}
        r=self.report()
        self.assertEqual(before,{p:p.stat().st_mtime_ns for p in self.home.rglob("*") if p.is_file()})
        self.assertEqual(r["coverage"]["unavailable"],2)
        self.assertNotIn(str(self.home),json.dumps(r))
        self.assertNotIn(self.sid,json.dumps(r))
        p=r["reports"][0]
        self.assertEqual(p["overall"]["values"][0],27)
        self.assertEqual(len({v["label"] for v in p["projects"]}),2)
        self.assertEqual(p["overall"]["chats"],2)

    def test_latest_hook_owner_not_legacy_snapshot_fallback(self):
        self.append(self.path,self.now,15,15)
        latest,path=self.chat(account=3,suffix=True)
        self.append(path,self.now,27,27)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("INSERT INTO tray_recent VALUES(?)",(latest,))
        self.assertIn("error",self.report())
        for stale in (None,self.sid):
            auto=REPORT(CORE,self.home,self.data,stale,self.now.timestamp(),automatic=True)
            self.assertEqual(auto["reports"][0]["overall"]["values"][0],27)
        self.meta.execute("UPDATE threads SET creator_account_id=NULL WHERE id=?",(latest,))
        self.meta.commit()
        self.assertIn("error",REPORT(CORE,self.home,self.data,None,self.now.timestamp(),automatic=True))

    def test_missing_latest_requires_matching_desktop_owner(self):
        other,_=self.chat(account=9)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
            db.execute("INSERT INTO tray_recent VALUES(?)",(str(uuid4()),))
        self.assertIn("error", self.report())
        with closing(sqlite3.connect(self.home/".codex-global-state.sqlite")) as screen:
            screen.execute("CREATE TABLE settings(key,value)")
            screen.execute("INSERT INTO settings VALUES('desktop-last-route-v1',?)",
                           (json.dumps({"route":"/local/"+self.sid}),))
            screen.commit()
            self.assertIn("reports", self.report())
            with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as db,db:
                db.execute("INSERT INTO tray_recent VALUES(?)",(other,))
                db.execute("INSERT INTO tray_recent VALUES(?)",(str(uuid4()),))
            self.assertIn("error", REPORT(CORE,self.home,self.data,None,self.now.timestamp(),automatic=True))

    def test_unlisted_screen_confirms_owner_across_missing_inputs(self):
        active,path=self.chat()
        self.append(path,self.now,24,24)
        self.append(self.path,self.now,15,15)
        alien,private=self.chat(account=3)
        other_user,other_path=self.chat(user=7)
        self.append(private,self.now,500,500)
        self.append(other_path,self.now,900,900)
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as log,log:
            log.executemany("INSERT INTO tray_recent VALUES(?)",[(str(uuid4()),) for _ in range(3)])
        def run(screen,pin=None):
            return REPORT(dict(CORE,screen_thread=lambda home:screen),self.home,self.data,pin,
                          self.now.timestamp(),automatic=pin is None)
        for pin in (None,self.sid):
            result=run(active,pin)
            self.assertEqual(result["coverage"]["accountSkipped"],3)
            self.assertEqual(result["reports"][0]["overall"]["values"][0],39)
            self.assertEqual(result["coverage"]["files"],2)
            self.assertNotIn(active,json.dumps(result))
        for invalid in (alien,other_user,None,str(uuid4()),self.chat(archive=1)[0]):
            self.assertIn("error",run(invalid))
        self.assertIn("error",run(active,alien))
        self.assertIn("error",run(active,active))
        self.meta.execute("UPDATE threads SET creator_user_id=NULL WHERE id=?",(self.sid,))
        self.meta.commit()
        self.assertIn("error",run(active))

    def recent(self,*keys):
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as log,log:
            log.executemany("INSERT INTO tray_recent VALUES(?)",[(key,) for key in keys])

    def test_missing_route_uses_distinct_confirmed_threads(self):
        peer,path=self.chat()
        self.append(self.path,self.now,12,12)
        self.append(path,self.now,30,30)
        for params in (dict(account=3),dict(user=3)):
            _,other=self.chat(**params)
            self.append(other,self.now,700,700)
        self.recent(peer,str(uuid4()),str(uuid4()))
        for pin in (None,self.sid,peer):
            result=REPORT(CORE,self.home,self.data,pin,self.now.timestamp(),automatic=pin is None)
            self.assertEqual(result["coverage"]["accountEvidence"],2)
            self.assertEqual(result["coverage"]["accountSkipped"],2)
            self.assertEqual(result["reports"][0]["overall"]["values"][0],42)
            self.assertIn("최근 대화 2개",STATS["describe"](result,(0,None),None))
            self.assertNotIn(self.sid,json.dumps(result))
        self.assertIn("error",REPORT(CORE,self.home,self.data,str(uuid4()),self.now.timestamp()))

    def test_missing_route_rejects_ambiguous_history(self):
        peer,_=self.chat()
        self.recent(peer,str(uuid4()))
        for field,value in (("creator_account_id",2),("creator_user_id",7),("creator_account_id",None)):
            self.meta.execute(f"UPDATE threads SET creator_account_id=1,creator_user_id=2 WHERE id=?",(peer,))
            self.meta.execute(f"UPDATE threads SET {field}=? WHERE id=?",(value,peer))
            self.meta.commit()
            self.assertIn("error",self.report())

    def test_duplicate_archived_and_child_not_evidence(self):
        child,_=self.chat()
        self.meta.execute("INSERT INTO thread_spawn_edges VALUES(?)",(child,))
        self.meta.commit()
        self.recent(self.sid,self.chat(archive=1)[0],self.chat(parent=self.sid)[0],
                    self.chat(source="subagent")[0],child,str(uuid4()))
        self.assertIn("error",self.report())
        self.recent(self.chat()[0],str(uuid4()))
        self.assertEqual(self.report()["coverage"]["accountEvidence"],2)

    def test_conflicting_screen_even_with_known_latest(self):
        for other in (self.chat(account=4)[0],self.chat(user=4)[0]):
            result=REPORT(dict(CORE,screen_thread=lambda home:other),self.home,self.data,None,
                          self.now.timestamp(),automatic=True)
            self.assertIn("error",result)

    def test_account_switch_during_scan_discards_result(self):
        other,_=self.chat(account=9)
        calls=[]
        def screen(home):
            if calls:
                self.recent(other)
            calls.append(True)
            return None
        result=REPORT(dict(CORE,screen_thread=screen),self.home,self.data,None,
                      self.now.timestamp(),automatic=True)
        self.assertIn("변경",result["error"])
        self.assertNotIn("reports",result)

    def test_route_alone_cannot_choose_account(self):
        with closing(sqlite3.connect(self.data/"notifications.sqlite3")) as log,log:
            log.executemany("INSERT INTO tray_recent VALUES(?)",[(str(uuid4()),) for _ in range(12)])
        result=REPORT(dict(CORE,screen_thread=lambda home:self.sid),self.home,self.data,None,
                      self.now.timestamp(),automatic=True)
        self.assertIn("error",result)
        self.assertNotIn("reports",result)

    def test_unknown_owner_and_empty_period(self):
        self.assertFalse(self.report()["reports"][0]["projects"])
        self.meta.execute("UPDATE threads SET creator_user_id=NULL")
        self.meta.commit()
        self.assertIn("error",self.report())

    def test_window_baseline_and_replayed_history(self):
        self.append(self.path,self.now-timedelta(days=31),20,20)
        self.append(self.path,self.now-timedelta(days=29),20,20)
        self.append(self.path,self.now-timedelta(days=5),120,100)
        self.append(self.path,self.now,128,8)
        self.meta.execute("UPDATE threads SET created_at=?",((self.now-timedelta(days=2)).timestamp(),))
        self.meta.commit()
        self.assertEqual(self.report()["reports"][4]["overall"]["values"][0],8)

    def test_queries_and_efficiency(self):
        query = STATS["query"]
        for index,text in enumerate(("오늘 사용량","토큰 사용 리포트","이번 주 토큰 사용량 알려줘?",
                                     "지난주 토큰 효율 분석","최근 30일 통계","이번 달 사용량 보여주세요")):
            self.assertEqual(query(text),(index,None))
        for text in ("오늘 사용량 기능 구현해줘","토큰 현황","사용량","토큰 사용량\n삭제","통계"):
            self.assertIsNone(query(text))
        self.append(self.path,self.now,30,30)
        def marker(kind):
            with self.path.open("a") as f:
                item = dict(timestamp=self.now.astimezone().isoformat(),ordinal=5,type=kind,
                            payload=dict(type="context_compacted"))
                f.write(json.dumps(item)+"\n")
        marker("compacted")
        marker("event_msg")
        self.append(self.path,self.now,30,30)
        self.append(self.path,self.now,40,10)
        marker("compacted")
        result=self.report()
        e=result["reports"][0]["overall"]["efficiency"]
        self.assertEqual(e,dict(cachePct=10.5,average=20,peak=40,busiest=self.sid[-6:],
                                compactions=2,pairs=1,meanChange=-20))
        scope=query("현재 프로젝트 토큰 효율 분석")
        self.assertIn("10.5%",STATS["describe"](result,scope,str(self.home/"team/project")))
        self.assertIn("없습니다",STATS["describe"](result,scope,str(self.home/"other")))
        self.assertIn("project",STATS["describe"](result,query("프로젝트별 사용량"),None))

    def test_month_day_24_and_31(self):
        for day in (24,31):
            self.now = self.now.replace(day=day)
            self.append(self.path,self.now.replace(day=1),day,day)
            month=self.report()["reports"][5]["overall"]
            self.assertEqual(len(month["bars"]),day)
            self.assertEqual(month["bars"][0],month["values"][0])

    def test_no_readings(self):
        e = self.report()["reports"][0]["overall"]["efficiency"]
        for field in ("average","cachePct","peak","meanChange"):
            self.assertIsNone(e[field])

    def test_hook_query(self):
        self.append(self.path,datetime.now(),120,120)
        event=dict(session_id=self.sid,hook_event_name="UserPromptSubmit",
                   prompt="- `오늘 토큰을 얼마나 썼는지 알려줘?`\n",cwd=str(self.home/"team/project"))
        out=subprocess.check_output([sys.executable,"-I","-B",str(P/"context-notifier/hooks/notify.py")],
                                    env=dict(os.environ,CODEX_HOME=str(self.home),PLUGIN_DATA=str(self.data)),
                                    input=json.dumps(event).encode(),timeout=20)
        message=json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("컨텍스트 알림 · 플러그인 집계",message)
        self.assertIn("처리 120 토큰",message)
        self.assertNotIn(self.sid,message)
        self.assertNotIn(str(self.home),message)

    def test_pasted_questions(self):
        query = STATS["query"]
        for prompt in ("\x60지난주 토큰 사용량 알려줘\x60\n","- \x60지난주 토큰 효율 분석\x60\n",
                       "• “지난주 토큰 효율을 분석해 주세요”", "1. **지난 주 토큰 사용량을 알려 줄래?**",
                       "'지난주 토큰 얼마나 썼나요?'","- \"지난주 토큰 사용 효율 분석 부탁해요\"",
                       "\x60\x60\x60\n지난주 통계\n\x60\x60\x60","지난주 토큰 사용량 좀 보여주실 수 있나요？"):
            with self.subTest(prompt=prompt):
                self.assertEqual(query(prompt),(3,None))
        self.assertEqual(query("2) ‘이번 달 현재 프로젝트 토큰 효율 분석’"),(5,"현재프로젝트"))
        for prompt in ("- 지난주 통계\n- 오늘 통계","'지난주 통계","지난주 토큰 사용량 알려줘 그리고 삭제",
                       "예시 \x60지난주 통계\x60", "오늘 토큰\n사용량","지난주 통계 버그 수정","- 자동 보관 끄기"):
            self.assertIsNone(query(prompt))

    def test_report_matches_tray_for_both_questions(self):
        self.append(self.path,self.now-timedelta(days=7),120,120)
        self.append(self.path,self.now,240,120)
        self.chat()[1].unlink()
        result=self.report()
        week=result["reports"][3]["overall"]
        for prompt in ("\x60지난주 토큰 사용량 알려줘\x60","- \x60지난주 토큰 효율 분석\x60"):
            reply=STATS["describe"](result,STATS["query"](prompt),None)
            self.assertIn("부분 집계",reply)
            self.assertIn(f'처리 {sum(week["bars"]):,} 토큰',reply)
            self.assertIn(f'캐시 입력 비율 {week["efficiency"]["cachePct"]}%',reply)
            self.assertIn(f'기록당 평균 {week["efficiency"]["average"]:,}',reply)

    def test_equal_week_cutoff_ranking_and_handoff(self):
        # Tuesday at noon. Tuesday afternoon of the preceding week must not leak in.
        self.append(self.path,self.now-timedelta(days=7),10,10)
        self.append(self.path,self.now-timedelta(days=7)+timedelta(seconds=1),90,80)
        self.append(self.path,self.now-timedelta(hours=1),110,20)
        for i in range(3):
            stamp=self.now-timedelta(minutes=30-i)
            with self.path.open("a") as f:
                f.write(json.dumps(dict(type="compacted",timestamp=stamp.astimezone().isoformat()))+"\n")
            self.append(self.path,stamp,120+10*i,10)
        other,path=self.chat("other")
        self.append(path,self.now,20,20)
        result=self.report()
        section=result["reports"][2]
        analysis=section["overall"]["analysis"]
        self.assertIn("10 → 70",analysis["comparison"][0])
        self.assertIn("+600.0%",analysis["comparison"][0])
        self.assertIn("10 → 50",section["projects"][0]["analysis"]["comparison"][0])
        self.assertEqual(analysis["ranking"][0]["share"],71.4)
        self.assertTrue(analysis["ranking"][0]["handoff"])
        self.assertEqual(analysis["ranking"][0]["trend"],"+400.0%")
        self.assertEqual(analysis["ranking"][1]["trend"],"—")
        self.assertIn("인수인계 후보",analysis["tips"][0])
        self.assertEqual(result["reports"][3]["overall"]["values"][0],90)
        for q,kind in (("지난주랑 이번 주 사용량 비교해줘","compare"),
                       ("토큰을 가장 많이 사용하는 채팅방 알려줘","rank"),
                       ("토큰 낭비하는 부분이 있는지 분석해줘","tips"),
                       ("토큰 사용량을 줄이려면 어떻게 해야해?","tips"),
                       ("새 채팅으로 넘어가는 게 좋은 채팅방 알려줘","handoff")):
            selection=STATS["query"](q)
            self.assertEqual(selection[2],kind)
            message=STATS["describe"](result,selection,None)
            self.assertIn("[실측",message)
            self.assertIn("[계산]",message)
            self.assertIn("[추정]" if kind!="compare" else "비교 기간",message)
            self.assertNotIn(self.sid,message)
        self.meta.execute("UPDATE threads SET archived=1 WHERE id=?",(self.sid,))
        self.meta.commit()
        archived=REPORT(CORE,self.home,self.data,other,self.now.timestamp(),automatic=True)
        self.assertFalse(archived["reports"][2]["overall"]["analysis"]["ranking"][0]["handoff"])

    def test_short_month_and_empty_comparison(self):
        self.now = datetime(2027,3,31,14)
        self.append(self.path,self.now,12,12)
        r=self.report()
        monthly=r["reports"][5]["overall"]["analysis"]
        self.assertIn("같은 날짜 없음",monthly["baseline"])
        self.assertIn("부족",monthly["comparison"][0])
        self.assertEqual(STATS["delta"](10,0),"—")
        self.assertEqual(STATS["delta"](55,60,True),"-5.0%p")
        self.assertIsNone(STATS["query"]("토큰 사용량을 줄이려면 어떻게 해야해? 파일 변경해줘"))

    def test_watch_windows_and_cooldown(self):
        watch=runpy.run_path(str(P/"context-notifier/hooks/usage_watch.py"))
        alerts=runpy.run_path(str(P/"context-notifier/hooks/alerts.py"))
        now=datetime.now().timestamp()
        rows=[(now-3600*i-5,i,10000,500,300) for i in (3,2,1)]
        self.assertFalse(watch["signals"](rows,now))
        rows.append((now,4,100000,500,300))
        self.assertIn("1시간",watch["signals"](rows,now)[0])
        markers=[(now-i,-i,0,None,None) for i in (330,310,300)]
        self.assertIn("압축",watch["signals"](markers,now)[0])
        with closing(sqlite3.connect(":memory:")) as db:
            def check(sid,allow=True):
                return watch["observe"](db,sid,now-86400,now,markers,alerts,allow)
            self.assertIsNone(check("a",False))
            self.assertIn("압축",check("a"))
            self.assertIsNone(check("a"))
            alerts["record"](db,"b","warning",alerts["now"]())
            self.assertIsNone(check("b"))
            self.assertEqual(db.execute("SELECT count(*) FROM usage_samples").fetchone()[0],6)
