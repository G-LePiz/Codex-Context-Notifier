"""Local hook outcomes, independent of optional detailed timing statistics."""
from contextlib import closing
from datetime import datetime, timezone
import os
import sqlite3

HOOKS = ("UserPromptSubmit", "PreToolUse", "PreCompact", "PostCompact", "Stop")
LABELS = {
    "settings": "압축 기준 설정", "transcript": "채팅 기록 읽기",
    "recovery": "복구 대기열", "archive": "보관 정책", "store": "알림 DB",
    "runtime": "실행 환경", "advice": "추천 동기화", "recommendation_log": "추천 저장",
}


def trace(db, event, name, stage, now):
    import hashlib
    sid = (event or {}).get("session_id")
    if not isinstance(sid,str) or not sid:
        return
    turn = event.get("turn_id")
    digest = lambda value: hashlib.sha256(value.encode()).hexdigest()
    session = digest(sid)
    key = digest(sid+"\0"+turn) if isinstance(turn,str) and turn else ""
    label = LABELS.get(stage,"기타") if stage else "성공"
    db.execute("""CREATE TABLE IF NOT EXISTS hook_trace(
        session TEXT, request TEXT, hook TEXT, status TEXT, stamp TEXT,
        PRIMARY KEY(session,request,hook,status))""")
    if name=="PreToolUse" and not stage:
        prev = db.execute("SELECT stamp FROM hook_trace WHERE session=? AND request=? AND hook=? AND status=?",
                          (session,key,name,label)).fetchone()
        if prev and (datetime.fromisoformat(now)-datetime.fromisoformat(prev[0])).total_seconds()<60:
            return
    db.execute("INSERT OR REPLACE INTO hook_trace VALUES(?,?,?,?,?)",(session,key,name,label,now))
    db.execute("DELETE FROM hook_trace WHERE rowid <= (SELECT rowid FROM hook_trace ORDER BY rowid DESC LIMIT 1 OFFSET 512)")


def record(data, name, problem, event=None):
    if not data or name not in HOOKS or os.environ.get("CONTEXT_NOTIFIER_HEALTH") == "0":
        return False
    instant = datetime.now(timezone.utc)
    now = instant.isoformat(timespec="milliseconds")
    stage, reason = problem or (None, None)
    try:
        with closing(sqlite3.connect(data / "health.sqlite3", timeout=.01 if name=="PreToolUse" else .04)) as db, db:
            if event:
                trace(db,event,name,stage,now)
            if name=="PreToolUse" and not problem:
                # Never request a writer lock for a repeated success within a minute.
                try:
                    row = db.execute("SELECT last_ok,last_issue FROM outcomes WHERE hook=?", (name,)).fetchone()
                except sqlite3.OperationalError as exc:
                    if getattr(exc,"sqlite_errorcode",None)!=sqlite3.SQLITE_ERROR:
                        raise
                    row = None
                if row and row[0] and (not row[1] or row[1]<row[0]):
                    if 0 <= (instant-datetime.fromisoformat(row[0])).total_seconds() < 60:
                        return True
            db.execute("""CREATE TABLE IF NOT EXISTS outcomes(
                hook TEXT PRIMARY KEY, last_ok TEXT, last_issue TEXT, stage TEXT, reason TEXT)""")
            if problem:
                db.execute("""INSERT INTO outcomes(hook,last_issue,stage,reason) VALUES(?,?,?,?)
                    ON CONFLICT(hook) DO UPDATE SET last_issue=excluded.last_issue,
                    stage=excluded.stage,reason=excluded.reason
                    WHERE last_issue IS NULL OR last_issue<=excluded.last_issue""",
                           (name, now, stage, reason))
            else:
                db.execute("""INSERT INTO outcomes(hook,last_ok) VALUES(?,?)
                    ON CONFLICT(hook) DO UPDATE SET last_ok=excluded.last_ok
                    WHERE last_ok IS NULL OR last_ok<excluded.last_ok""", (name, now))
        return True
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return False


def summary(data, local_time):
    if os.environ.get("CONTEXT_NOTIFIER_HEALTH") == "0":
        return "훅 상태 기록 꺼짐"
    lines = ["이 PC의 컨텍스트 알림 훅 · 마지막 정상 처리 / 최근 문제"]
    try:
        with closing(sqlite3.connect((data / "health.sqlite3").resolve().as_uri() + "?mode=ro",
                                     uri=True, timeout=.04)) as db:
            records = {row[0]: row[1:] for row in db.execute(
                "SELECT hook,last_ok,last_issue,stage,reason FROM outcomes LIMIT 5")}
    except (OSError, sqlite3.Error):
        return "훅 상태 기록을 읽지 못했습니다."
    for hook in HOOKS:
        ok, issue, stage, reason = records.get(hook, (None,) * 4)
        text = f"{hook} · {local_time(ok)}"
        if issue:
            safe = reason if isinstance(reason, str) and reason.isascii() and reason.replace("_", "").isalnum() else "Error"
            text += f" / {local_time(issue)} {LABELS.get(stage, '기타')} ({safe[:40]})"
        lines.append(text)
    return "\n".join(lines)
