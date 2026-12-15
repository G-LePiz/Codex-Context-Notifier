"""Per-chat alert metadata. No paths, prompts or transcript content on disk."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3

KEEP = 32
REPORTS = ("알림 내역", "컨텍스트 진단")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def completion(path, trigger):
    stamp = now()
    try:
        with open(path, "rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, end - 524288))
            lines = stream.read(524288).split(b"\n")
        for line in reversed(lines[:-1]):
            if b'"compacted"' not in line[:256] and b'"context_compacted"' not in line[:320]:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(row, dict):
                continue
            payload = row.get("payload")
            if row.get("type") == "compacted" or (
                row.get("type") == "event_msg" and isinstance(payload, dict)
                and payload.get("type") == "context_compacted"
            ):
                try:
                    return "event/" + datetime.fromisoformat(row["timestamp"]).isoformat(), end, stamp
                except (ValueError, TypeError, KeyError):
                    break
        return f"offset/{end}", end, stamp
    except (OSError, TypeError):
        epoch = datetime.fromisoformat(stamp).timestamp()
        return "missing/" + str(trigger == "auto"), -int(epoch * 1000000), stamp


def enqueue(store, sid, path, trigger, enabled=True):
    # Commit the recovery record first. An independent lock on notifications.sqlite3
    # must not erase the compaction boundary or produce duplicate messages.
    key, offset, stamp = completion(path, trigger)
    kind = {"auto": "auto", "manual": "manual"}.get(trigger, "complete")
    if not enabled:
        kind = "muted"
    with closing(sqlite3.connect(store, timeout=.5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS completions
                    (session TEXT, marker TEXT, offset INTEGER, stamp TEXT, kind TEXT,
                     pending INTEGER, PRIMARY KEY(session,marker))""")
        if offset < 0:
            previous = db.execute("SELECT stamp FROM completions WHERE session=? AND marker LIKE 'missing/%' "
                                  "ORDER BY rowid DESC LIMIT 1", (sid,)).fetchone()
            if previous and (datetime.fromisoformat(stamp) - datetime.fromisoformat(previous[0])).total_seconds() < 5:
                return False
            key += "/" + stamp
        changed = db.execute("INSERT OR IGNORE INTO completions VALUES(?,?,?,?,?,1)",
                             (sid, key, offset, stamp, kind)).rowcount
        return bool(changed)


def record(db, sid, kind, stamp):
    db.execute("CREATE TABLE IF NOT EXISTS alerts(session TEXT,kind TEXT,stamp TEXT,PRIMARY KEY(session,stamp))")
    db.execute("INSERT OR IGNORE INTO alerts VALUES(?,?,?)", (sid, kind, stamp))
    db.execute("DELETE FROM alerts WHERE session=? AND stamp NOT IN "
               "(SELECT stamp FROM alerts WHERE session=? ORDER BY stamp DESC LIMIT ?)", (sid, sid, KEEP))


def recover(db, store, sid, wait_state, timeout=.5):
    if not store.exists() or store.stat().st_size == 0:
        return False
    with closing(sqlite3.connect(store, timeout=timeout)) as queue:
        if not queue.execute("SELECT 1 FROM sqlite_master WHERE name='completions' AND type='table'").fetchone():
            return False
        rows = queue.execute("SELECT rowid,offset,stamp,kind FROM completions WHERE session=? AND pending=1 "
                             "ORDER BY rowid", (sid,)).fetchall()
        if not rows:
            return False
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS last_compact(session TEXT PRIMARY KEY,stamp TEXT)")
            last = db.execute("SELECT stamp FROM last_compact WHERE session=?", (sid,)).fetchone()
            for _, offset, stamp, kind in rows:
                # A second worker may already have applied this batch.
                if last and last[0] >= stamp:
                    continue
                db.execute("INSERT OR REPLACE INTO cycles VALUES(?,?,?)", (sid, wait_state, offset))
                db.execute("INSERT OR REPLACE INTO last_compact VALUES(?,?)", (sid, stamp))
                if kind != "muted":
                    record(db, sid, kind, stamp)
                last = (stamp,)
        with queue:
            queue.execute("UPDATE completions SET pending=0 WHERE session=? AND pending=1 AND rowid<=?",
                          (sid, rows[-1][0]))
            queue.execute("DELETE FROM completions WHERE session=? AND pending=0 AND rowid NOT IN "
                          "(SELECT rowid FROM completions WHERE session=? ORDER BY rowid DESC LIMIT ?)",
                          (sid, sid, KEEP))
        return True


def reply(text):
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                   "additionalContext": "다음 조회 결과를 그대로 알려주세요.\n" + text}}


def version(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))["version"]
    except (KeyError, TypeError, ValueError, OSError):
        return "확인 불가"


def tray_status():
    if os.name != "nt":
        return "Windows 전용"
    # Query the existing instance signal without creating it or opening the UI.
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenEventW(0x00100000, False, r"Local\ContextNotifier.WPF.Open")
    if not handle:
        return "실행 신호 없음" if ctypes.get_last_error() == 2 else "확인 불가"
    kernel.CloseHandle(handle)
    return "실행 신호 확인"


def report(db, data, sid, command, local_time, measured):
    rows = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alerts'").fetchone():
        rows = db.execute("SELECT kind,stamp FROM alerts WHERE session=? ORDER BY stamp DESC LIMIT ?",
                          (sid, KEEP)).fetchall()
    if command == "알림 내역":
        names = {"anomaly":"사용량 이상 징후", "smart":"스마트 알림", "urgent":"압축 임박", "warning": "사전 알림", "auto": "자동 압축 완료",
                 "manual": "수동 압축 완료", "complete": "압축 완료"}
        lines = [local_time(stamp) + " · " + names[kind] for kind, stamp in rows]
        warnings = sum(kind in ("warning","urgent","smart") for kind, _ in rows)
        return reply("\n".join(["이 채팅의 알림 내역 · 최근 32건까지",
                                 f"표시 범위 합계 · 사전 {warnings}건 · 완료 {sum(k in ('manual','auto','complete') for k,_ in rows)}건"
                                 + f" · 이상 징후 {sum(k=='anomaly' for k,_ in rows)}건",
                                *(lines or ["기록 없음"]), "훅의 알림 생성 기록이며 화면 표시 여부는 확인할 수 없습니다."]))
    core = version(Path(__file__).resolve().parents[1] / "plugin.json")
    tray = "확인 불가"
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        tray = version(Path(os.environ["LOCALAPPDATA"]) /
                       "ContextNotifier/TraySource/plugins/context-notifier-tray/plugin.json")
    policy = "확인 불가"
    try:
        with closing(sqlite3.connect((data / "archive.sqlite3").resolve().as_uri() + "?mode=ro",
                                     uri=True, timeout=.1)) as archive:
            row = archive.execute("SELECT enabled FROM policy WHERE id=1").fetchone()
            if row:
                policy = "켜짐" if row[0] else "꺼짐"
    except (sqlite3.Error, OSError):
        pass
    return reply(f"본체 {core} · Windows 트레이 설치 파일 {tray}\n"
                 f"트레이 {tray_status()} · 최근 토큰 측정 {local_time(measured)}\n"
                 "입력 훅 실행 확인 · 전체 훅 신뢰 상태는 설정 → Hooks에서 확인하세요.\n"
                 f"알림 DB 조회 성공 · 자동 보관 {policy}\n"
                 f"최근 알림 생성 {local_time(rows[0][1]) if rows else '기록 없음'}")
