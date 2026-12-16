import concurrent.futures
import json
import os
import sqlite3
import subprocess
from unittest.mock import patch
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "context-notifier"


class HookTests(unittest.TestCase):
    def setUp(self):
        diagnostics = patch.dict(os.environ, CONTEXT_NOTIFIER_DIAGNOSTICS="0", CONTEXT_NOTIFIER_HEALTH="1")
        diagnostics.start()
        self.addCleanup(diagnostics.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = self.root / "chat.jsonl"
        self.config = self.root / "config.toml"
        self.config.write_text("model_auto_compact_token_limit = 400000\n")

    def sample(self, used):
        info = {"last_token_usage": {"total_tokens": used}, "total_token_usage": {"total_tokens": 9000000},
                "model_context_window": 475000}
        with self.log.open("ab") as stream:
            record = {"timestamp": datetime.now(timezone.utc).isoformat(), "type": "event_msg",
                      "payload": {"type": "token_count", "info": info}}
            stream.write(json.dumps(record).encode() + b"\n")

    def output(self, name, **extra):
        event = dict(session_id="main", hook_event_name=name, cwd=str(self.root),
                     transcript_path=str(self.log), model="example", trigger="auto")
        result = subprocess.run(
            [sys.executable, "-I", PLUGIN / "hooks/notify.py"], check=True,
            input=json.dumps(event | extra), capture_output=True, text=True,
            env=os.environ | {"CODEX_HOME": str(self.root), "PLUGIN_DATA": str(self.root / "data")})
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout else {}

    def fire(self, name, **extra):
        return self.output(name, **extra).get("systemMessage")

    def test_short_tail_fallback_and_health_sampling(self):
        self.sample(380000)
        with self.log.open("ab") as stream:
            stream.write(b'{"test":"' + b'x'*65536 + b'"}\n')
        self.assertIsNotNone(self.fire("PreToolUse"))
        with sqlite3.connect(self.root/"data/health.sqlite3") as db:
            query = "SELECT last_ok FROM outcomes WHERE hook='PreToolUse'"
            before = db.execute(query).fetchone()[0]
            self.assertIsNone(self.fire("PreToolUse"))
            self.assertEqual(db.execute(query).fetchone()[0], before)
        db.close()

    def test_resume_and_recommendation_hooks(self):
        def ask(prompt,**extra):
            return self.output("UserPromptSubmit",prompt=prompt,**extra)["hookSpecificOutput"]["additionalContext"]
        with sqlite3.connect(self.root/"state_1.sqlite") as db:
            db.execute("CREATE TABLE threads(id,name,title,creator_account_id,creator_user_id,cwd,archived)")
            for sid in ("main","source"):
                db.execute("INSERT INTO threads VALUES(?,?,NULL,1,1,?,0)",(sid,sid,str(self.root)))
        db.close()
        self.assertIn("저장했습니다",ask("인수인계 저장\n가상 작업 설명",session_id="source"))
        self.assertIn("source",ask("이전 작업 이어가기"))
        self.assertIn("가상 작업 설명",ask("이전 작업 이어가기 1"))
        self.assertIn("0건",ask("자동 보관 내역"))
        self.sample(380000)
        self.assertIn("작업 인수인계",self.fire("Stop"))
        self.assertIsNone(self.fire("Stop"))
        self.assertNotIn("작업 인수인계",self.fire("Stop",session_id="source"))

    def test_handoff_request_stop_and_history(self):
        import re
        def ask(prompt,**extra):
            return self.output("UserPromptSubmit",prompt=prompt,**extra)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("없다고",ask("인수인계 내역"))
        note=ask("작업 인수인계",turn_id="test")
        tag=re.search(r"\[인수인계 끝 [0-9a-f]+\]",note).group()
        answer="## 작업 인수인계\n목적 · 새 화면 검증\n다음 · 테스트\n"+tag
        self.assertIsNone(self.fire("Stop",turn_id="other",last_assistant_message=answer))
        self.assertIn("저장했습니다",self.fire("Stop",turn_id="test",last_assistant_message=answer))
        self.assertIsNone(self.fire("Stop",turn_id="test",last_assistant_message=answer))
        self.assertIn("새 화면 검증",ask("인수인계 내역 1"))
        self.assertNotIn("새 화면 검증",ask("인수인계 내역",session_id="other"))
        self.assertIn("없다고",ask("인수인계 내역 2"))
        ask("작업 인수인계")
        self.assertIn("저장되지",self.fire("Stop",last_assistant_message="일반 답변"))
        self.assertNotIn("일반 답변",ask("인수인계 내역"))
        self.assertIn("못했습니다",ask("인수인계 저장\npassword=example"))
        for i in range(6):
            self.assertIn("저장했습니다",ask("인수인계 저장\n요약-"+str(i)))
        self.assertIn("요약-1",ask("인수인계 내역 5"))
        self.assertNotIn("요약-0",ask("인수인계 내역"))
        self.assertNotIn("example",ask("인수인계 내역"))

    def profile(self, scope=0, sid="main", **fields):
        import runpy
        policy=runpy.run_path(str(PLUGIN/"hooks/archive_policy.py"))
        data=self.root/"data"
        data.mkdir(exist_ok=True)
        key=policy["scope_keys"](self.root,sid)[scope]
        rule=policy["validate_rule"](dict(policy["RULE"],**fields))
        db=sqlite3.connect(data/"archive.sqlite3")
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS alert_profiles(scope TEXT PRIMARY KEY,value TEXT)")
            db.execute("INSERT OR REPLACE INTO alert_profiles VALUES (?,?)",(key,json.dumps(rule)))
        db.close()

    def test_staged_cycle_and_jump(self):
        self.profile(multi=True)
        self.sample(280000)
        self.assertIsNone(self.fire("Stop"))
        self.sample(340000)
        self.assertIn("85%", self.fire("PreToolUse"))
        self.assertIsNone(self.fire("Stop"))
        status=self.output("UserPromptSubmit",prompt="토큰 현황")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("경고선: 380,000",status)
        self.sample(380000)
        self.assertIn("95%",self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))
        self.assertIn("완료",self.fire("PostCompact"))
        self.sample(390000)
        self.assertIsNone(self.fire("Stop"))
        self.sample(300000)
        self.sample(385000)
        self.assertIn("95%",self.fire("Stop"))
        self.sample(355000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))

    def test_notification_scope_and_mute(self):
        self.profile(1,multi=True,early=80)
        self.profile(2,warning=False,completion=False)
        self.sample(325000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PostCompact"))
        self.assertIn("80%",self.fire("Stop",session_id="second"))
        self.assertIsNone(self.fire("Stop",session_id="other",cwd=str(self.root/"other")))
        self.profile(2,"third",multi=True,showEarly=False)
        self.assertIsNone(self.fire("Stop",session_id="third"))
        self.sample(390000)
        self.assertIn("95%",self.fire("Stop",session_id="third"))
        self.assertIsNone(self.fire("Stop",session_id="third"))

    def test_opt_in_watch_alert_and_history(self):
        from datetime import timedelta
        now=datetime.now(timezone.utc)
        with self.log.open("w") as f:
            for i in range(20):
                amount=20000 if i>=15 else 2000
                info=dict(total_token_usage=dict(total_tokens=(i+1)*20000),
                          last_token_usage=dict(total_tokens=amount,input_tokens=1000,
                                                cached_input_tokens=300 if i>=15 else 900))
                f.write(json.dumps(dict(timestamp=(now-timedelta(seconds=21-i)).isoformat(),
                            type="event_msg",payload=dict(type="token_count",info=info)))+"\n")
        self.assertIsNone(self.fire("Stop"))
        db=sqlite3.connect(self.root/"data/archive.sqlite3")
        self.addCleanup(db.close)
        with db:
            db.execute("CREATE TABLE usage_watch(id INTEGER PRIMARY KEY,since INTEGER)")
            db.execute("INSERT INTO usage_watch VALUES(1,?)",(int(now.timestamp())-100,))
        msg=self.fire("Stop")
        self.assertIn("캐시 입력",msg)
        self.assertIn("기록당 평균",msg)
        self.assertIsNone(self.fire("Stop"))
        history=self.output("UserPromptSubmit",prompt="알림 내역")
        self.assertIn("이상 징후 1건",history["hookSpecificOutput"]["additionalContext"])
        with db:
            db.execute("DELETE FROM usage_watch")
        self.assertIsNone(self.fire("Stop"))

    def test_smart_burst_and_cooldown(self):
        self.profile(smart=True)
        from datetime import timedelta
        def populate(age):
            self.log.write_bytes(b"")
            for i in range(3):
                self.sample(200000+30000*i)
            rows=[json.loads(line) for line in self.log.read_bytes().splitlines()]
            for i,row in enumerate(rows):
                row["timestamp"]=(datetime.now(timezone.utc)-timedelta(seconds=age+120*(2-i))).isoformat()
            self.log.write_text("".join(json.dumps(r)+"\n" for r in rows))
        populate(180)
        self.assertIsNone(self.fire("Stop"))
        populate(0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
            notices=list(ex.map(self.fire,["Stop","PreToolUse","Stop"]))
        self.assertEqual(sum("빠른 증가" in (m or "") for m in notices),1)
        self.assertIsNone(self.fire("Stop"))
        self.sample(360000)
        self.assertIn("가까워졌습니다",self.fire("Stop"))
        history=self.output("UserPromptSubmit",prompt="알림 내역")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("스마트 알림",history)
        self.assertIn("사전 2건",history)

    def test_custom_alerts(self):
        import runpy
        m = runpy.run_path(str(PLUGIN.parent/"context-notifier-tray/manager.py"))
        data = self.root/"data"
        old = m["load"](data)
        values = dict(old, percent=80, completion=False, days=45)
        m["save"](data,values,m["revision"](old),True)
        self.sample(320000)
        first = self.output("UserPromptSubmit",prompt="토큰 현황")
        self.assertIn("320,000",first["hookSpecificOutput"]["additionalContext"])
        self.assertIn("가까워졌습니다",first["systemMessage"])
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PostCompact"))
        self.sample(250000)
        self.assertIsNone(self.fire("Stop"))
        self.sample(330000)
        self.assertIn("가까워졌습니다",self.fire("Stop"))
        m["save"](data,dict(values,warning=False),m["revision"](values),True)
        self.assertIsNone(self.fire("PreCompact",session_id="second"))
        self.assertIn("hookSpecificOutput",self.output("UserPromptSubmit",prompt="토큰 현황",session_id="second"))

    def test_status_and_warning_share_boundary(self):
        self.config.write_text("model_auto_compact_token_limit = 400001")
        self.sample(360000)
        self.assertIn("오늘은 보관하지 않습니다", self.fire("UserPromptSubmit", prompt="안녕"))
        self.assertEqual(self.output("UserPromptSubmit", prompt="토큰 현황 기능 설명"), {})
        def query():
            return self.output("UserPromptSubmit", prompt="토큰 현황")
        first = query()
        self.assertNotIn("systemMessage", first)
        reply = first["hookSpecificOutput"]
        self.assertEqual(reply["hookEventName"], "UserPromptSubmit")
        for value in ("360,000", "360,001", "400,001"):
            self.assertIn(value, reply["additionalContext"])
        self.sample(360001)
        self.assertIn("systemMessage", query())
        self.assertEqual(set(query()), {"hookSpecificOutput"})
        self.fire("PostCompact")
        self.assertIn("최근 측정값 없음", query()["hookSpecificOutput"]["additionalContext"])
        self.sample(370000)
        self.assertNotIn("systemMessage", query())
        self.sample(300000)
        query()
        self.sample(370000)
        self.assertIn("systemMessage", query())

    def test_status_missing_measurements(self):
        def report():
            return self.output("UserPromptSubmit", prompt="토큰 현황")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("최근 측정값 없음", report())
        self.assertIn("360,000", report())
        self.config.write_text('model_auto_compact_token_limit_scope = "body_after_prefix"')
        self.sample(12345)
        self.assertIn("12,345", report())
        self.assertIn("추정할 수 없음", report())

    def detail(self, **extra):
        return self.output("UserPromptSubmit", prompt="컨텍스트 상세", **extra)["hookSpecificOutput"]["additionalContext"]

    def test_detail_breakdown(self):
        usage = dict(total_tokens=237500, input_tokens=237000, cached_input_tokens=210000,
                     output_tokens=500, reasoning_output_tokens=0)
        record = dict(type="event_msg", timestamp="2026-01-01T00:00:00Z",
                      payload=dict(type="token_count", info=dict(model_context_window=475000,
                                   last_token_usage=usage, total_token_usage=dict(total_tokens=9999999))))
        self.log.write_bytes(json.dumps(record).encode()+b"\n")
        report = self.detail()
        for value in ("실측", "계산", "추정", "합계: 237,500", "입력: 237,000", "캐시 입력: 210,000",
                      "출력: 500", "추론 출력: 0", "50.0%", "여유: 237,500", "남은 양: 162,500",
                      "360,000", "400,000", "475,000", "항목별 기록 없음"):
            self.assertIn(value, report)
        self.assertNotIn("9,999,999", report)
        self.assertNotIn("hookSpecificOutput", self.output("UserPromptSubmit", prompt="컨텍스트 상세 개발"))

    def test_detail_after_compaction(self):
        self.sample(420000)
        self.assertIn("남은 양: 0토큰", self.detail())
        self.assertIn("420,000", self.detail())
        self.fire("PostCompact")
        report = self.detail()
        self.assertIn("최근 측정값 없음", report)
        self.assertNotIn("420,000", report)
        self.assertNotIn("압축 완료 기록: 기록 없음", report)
        self.assertIn("압축 완료 기록: 기록 없음", self.detail(session_id="other", transcript_path=""))
        self.sample(410000)
        self.assertNotIn("systemMessage", self.output("UserPromptSubmit", prompt="컨텍스트 상세"))

    def test_detail_no_estimate_or_window(self):
        self.sample(17000)
        self.config.write_text("broken = [")
        report = self.detail()
        self.assertIn("17,000", report)
        self.assertIn("예상 자동 압축 기준: 확인 불가", report)
        self.assertIn("캐시 입력: 확인 불가", report)
        self.assertIn("사용률: 확인 불가", self.detail(transcript_path=""))

    def test_two_cycles(self):
        self.sample(359999)
        self.assertIsNone(self.fire("Stop"))
        self.sample(360000)
        self.assertIn("400,000", self.fire("PreToolUse"))
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.assertIsNone(self.fire("PreCompact"))
        self.assertIn("완료", self.fire("PostCompact"))
        self.assertIsNone(self.fire("Stop"))  # pre-compaction sample is still on disk
        self.sample(410000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))
        self.sample(360000)
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.sample(359999)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))
        self.sample(360000)
        self.assertIn("360,000", self.fire("Stop"))
        self.assertIsNone(self.fire("UserPromptSubmit"))

    def test_crossing_between_hooks(self):
        self.sample(2000)  # This low predates compaction and cannot rearm the warning.
        self.fire("PostCompact")
        self.sample(365000)
        self.assertIsNone(self.fire("Stop"))
        self.sample(359000)
        self.sample(361000)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            messages = list(pool.map(self.fire, ["PreToolUse"] * 3))
        self.assertEqual(sum(bool(message) for message in messages), 1)

    def test_default_window_and_project_override(self):
        self.config.write_text("")
        self.sample(405000)
        self.assertIn("450,000", self.fire("Stop"))
        project_config = self.root / ".codex"
        project_config.mkdir()
        (project_config / "config.toml").write_text("model_auto_compact_token_limit = 20000")
        self.sample(18000)
        self.assertIn("20,000", self.fire("Stop", session_id="second"))

    def test_transcript_unavailable_at_completion(self):
        self.sample(5000)
        self.fire("PostCompact", transcript_path=None)
        self.sample(380000)
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.sample(350000)
        self.sample(370000)
        self.assertIsNotNone(self.fire("Stop"))

    def test_parallel_and_subagent(self):
        self.sample(370000)
        self.assertIsNone(self.fire("Stop", agent_id="child"))
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = list(pool.map(self.fire, ["PreToolUse"] * 4))
        self.assertEqual(sum(bool(message) for message in results), 1)
        self.assertIsNotNone(self.fire("Stop", session_id="second"))

    def test_fallback_and_manual_compaction(self):
        self.assertIsNone(self.fire("UserPromptSubmit"))
        self.assertIsNone(self.fire("PreCompact", trigger="manual"))
        self.assertIn("시작", self.fire("PreCompact"))
        self.assertIsNone(self.fire("PreCompact"))
        self.assertIn("완료", self.fire("PostCompact", trigger="manual"))
        self.config.write_text('model_auto_compact_token_limit_scope = "body_after_prefix"')
        self.sample(495000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PreCompact"))

    def test_writer_contention_and_private_diagnostics(self):
        self.sample(100)
        self.fire("Stop")
        stats = self.root / "data/timings.sqlite3"
        self.assertFalse(stats.exists())
        db = sqlite3.connect(self.root / "data/notifications.sqlite3")
        try:
            db.execute("BEGIN IMMEDIATE")
            with patch.dict(os.environ, CONTEXT_NOTIFIER_DIAGNOSTICS="1"):
                # No state transition means no writer lock is required.
                self.assertIsNone(self.fire("PreToolUse"))
                self.assertIn("저장하지 못했습니다", self.fire("PostCompact"))
        finally:
            db.close()
        diag = sqlite3.connect(stats)
        try:
            rows = dict(diag.execute("SELECT hook, result FROM stats"))
            self.assertEqual(rows, {"PreToolUse": "ok", "PostCompact": "SQLITE_BUSY"})
            self.assertNotIn("main", " ".join(diag.iterdump()))
        finally:
            diag.close()
        self.assertIsNone(self.fire("Stop"))
        self.assertIsNone(self.fire("PostCompact"))
        with sqlite3.connect(self.root / "data/notifications.sqlite3") as check:
            row = check.execute("SELECT warned,offset FROM cycles WHERE session='main'").fetchone()
            self.assertEqual(row, (0, self.log.stat().st_size))
            self.assertEqual(check.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 1)
        check.close()

    def test_history_and_parallel_completion(self):
        def ask(prompt, sid="main"):
            return self.output("UserPromptSubmit", prompt=prompt, session_id=sid)["hookSpecificOutput"]["additionalContext"]
        self.sample(365000)
        self.assertIsNotNone(self.fire("Stop"))
        with self.log.open("a") as stream:
            stream.write(json.dumps(dict(type="compacted", timestamp="2026-12-01T12:00:00Z")) + "\n")
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            messages = list(pool.map(self.fire, ["PostCompact"] * 4))
        self.assertEqual(sum(bool(m) for m in messages), 1)
        self.sample(20000)
        self.assertIsNone(self.fire("PostCompact"))
        self.assertIsNone(self.fire("Stop"))
        self.sample(370000)
        self.assertIsNotNone(self.fire("PreToolUse"))
        with self.log.open("a") as stream:
            stream.write(json.dumps(dict(type="compacted", timestamp="2026-12-01T12:01:00Z")) + "\n")
        self.assertIn("완료", self.fire("PostCompact", trigger="manual"))
        report = ask("알림 내역")
        self.assertEqual(report.count("사전 알림"), 2)
        self.assertEqual(report.count("자동 압축 완료"), 1)
        self.assertEqual(report.count("수동 압축 완료"), 1)
        self.assertIn("기록 없음", ask("알림 내역", "other"))
        self.assertIn("본체 0.22.0", ask("컨텍스트 진단"))
        ask("자동 보관 끄기")
        self.assertIn("자동 보관 꺼짐", ask("컨텍스트 진단"))
        self.assertNotIn(str(self.root), report)

    def test_damaged_recovery_store(self):
        self.sample(123)
        self.fire("Stop")
        (self.root / "data/recovery.sqlite3").write_bytes(b"unreadable journal")
        self.assertIn("완료", self.fire("PostCompact"))
        self.assertIsNone(self.fire("PostCompact"))
        self.assertIn("자동 압축 완료", self.output("UserPromptSubmit", prompt="알림 내역")
                      ["hookSpecificOutput"]["additionalContext"])

    def test_history_limit_and_no_content(self):
        import runpy
        helper = runpy.run_path(str(PLUGIN / "hooks/alerts.py"))
        db = sqlite3.connect(":memory:")
        try:
            with db:
                for i in range(40):
                    helper["record"](db, "mock", "warning", f"2026-12-14T12:00:{i:02d}+00:00")
            self.assertEqual(db.execute("SELECT count(*) FROM alerts").fetchone()[0], 32)
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(alerts)")],
                             ["session", "kind", "stamp"])
        finally:
            db.close()

    def test_existing_cycle_and_offset_fallback(self):
        data = self.root / "data"
        data.mkdir()
        db = sqlite3.connect(data / "notifications.sqlite3")
        try:
            with db:
                db.execute("CREATE TABLE cycles(session TEXT PRIMARY KEY, warned INTEGER, offset INTEGER)")
                db.execute("INSERT INTO cycles VALUES('main',1,0)")
        finally:
            db.close()
        self.sample(370000)
        self.assertIsNone(self.fire("Stop"))
        self.assertIn("완료", self.fire("PostCompact"))
        self.assertIsNone(self.fire("PostCompact"))
        self.sample(20000)
        self.assertIsNone(self.fire("Stop"))
        self.sample(375000)
        self.assertIn("가까워", self.fire("Stop"))
        self.assertIn("완료", self.fire("PostCompact"))

    def test_missing_transcript_duplicate(self):
        self.assertIn("완료", self.fire("PostCompact", transcript_path=None))
        self.assertIsNone(self.fire("PostCompact", transcript_path=None))

    def test_health_scope_and_recovery(self):
        self.sample(300)
        self.fire("PreToolUse", transcript_path=str(self.root / "private-title.jsonl"))
        self.fire("PreToolUse")
        self.fire("Stop", agent_id="child")
        self.fire("PreCompact", trigger="manual")
        result = self.output("UserPromptSubmit", prompt="컨텍스트 진단")
        text = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("채팅 기록 읽기 (FileNotFoundError)", text)
        self.assertIn("Stop · 기록 없음", text)
        self.assertIn("PreCompact · 기록 없음", text)
        self.assertNotIn("private-title", text)
        db = sqlite3.connect(self.root / "data/health.sqlite3")
        try:
            ok, failed = db.execute("SELECT last_ok,last_issue FROM outcomes WHERE hook='PreToolUse'").fetchone()
            self.assertGreater(ok, failed)
            self.assertEqual(db.execute("SELECT count(*) FROM outcomes").fetchone()[0], 2)
            for secret in ("private-title", "main", "컨텍스트 진단", str(self.root)):
                self.assertNotIn(secret, " ".join(db.iterdump()))
        finally:
            db.close()

    def test_optional_health_faults_are_isolated(self):
        self.sample(365000)
        with patch.dict(os.environ, CONTEXT_NOTIFIER_HEALTH="0"):
            self.assertIn("가까워", self.fire("Stop"))
        data = self.root / "data"
        self.assertFalse((data / "health.sqlite3").exists())
        (data / "health.sqlite3").write_bytes(b"bad")
        self.assertIn("완료", self.fire("PostCompact"))
        self.assertIsNone(self.fire("PostCompact"))
        report = self.output("UserPromptSubmit", prompt="컨텍스트 진단")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("훅 상태 기록을 읽지 못했습니다", report)

    def test_input_format_and_uninitialized_queue(self):
        for payload in (b"", b"[]", b'{"private-name":'):
            result = subprocess.run([sys.executable, "-I", PLUGIN / "hooks/notify.py"],
                                    input=payload, capture_output=True, check=True)
            self.assertFalse(result.stderr)
            self.assertIn("입력 형식", json.loads(result.stdout)["systemMessage"])
            self.assertNotIn(b"private-name", result.stdout)
        data = self.root / "data"
        data.mkdir()
        db = sqlite3.connect(data / "recovery.sqlite3")
        db.execute("CREATE TABLE unrelated(id)")
        db.close()
        self.sample(365000)
        self.assertIn("가까워", self.fire("Stop"))

    def test_contention_does_not_block_alerts(self):
        self.sample(10)
        self.fire("Stop")
        db = sqlite3.connect(self.root / "data/health.sqlite3")
        try:
            db.execute("BEGIN EXCLUSIVE")
            self.sample(365000)
            self.assertIn("가까워", self.fire("PreToolUse"))
            self.assertIsNone(self.fire("PreToolUse"))
        finally:
            db.close()

    def test_hook_registration(self):
        market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf-8"))
        package = ROOT / market["plugins"][0]["source"]["path"]
        manifest = json.loads((package / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(market["plugins"][0]["name"], manifest["name"])
        hooks_path = package / manifest["extensions"]["com.openai"]["hooks"]
        hooks = json.loads(hooks_path.read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(set(hooks), {"UserPromptSubmit", "Stop", "PreToolUse", "PreCompact", "PostCompact"})
        self.assertEqual(hooks["PreCompact"][0]["matcher"], "^auto$")
        if os.name == "nt":
            # Run the manifest's actual command through the Windows shell with a spaced path.
            command = hooks["PostCompact"][0]["hooks"][0]["commandWindows"]
            result = subprocess.run(command, shell=True, check=True, capture_output=True,
                                    input=b'{"session_id":"demo","hook_event_name":"PostCompact","trigger":"auto"}',
                                    env=os.environ | {"PLUGIN_ROOT": str(package), "PLUGIN_DATA": str(self.root)})
            self.assertIn("완료", json.loads(result.stdout)["systemMessage"])


if __name__ == "__main__":
    unittest.main()
