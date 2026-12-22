"""Repair the latest verified turn without running general hooks or commands."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import UUID
import json
import runpy
import sqlite3
import time

dash = runpy.run_path(str(Path(__file__).resolve().parents[1]/"dashboard.py"))
policy = dash["archive"]
_cache = {}


def latest(path, sid):
    with path.open("rb") as stream:
        header = json.loads(stream.readline(1024*1024))
    if header.get("type") != "session_meta" or header["payload"]["id"] != sid:
        return
    source = header["payload"].get("source")
    if (isinstance(source,dict) and "subagent" in source) or source == "subagent":
        return
    completed = None
    message = None
    for line in reversed(dash["request_records"](path, extended=True)):
        if not any(key in line[:320] for key in
                   (b'"turn_context"', b'"task_started"', b'"UserMessage"', b'"task_complete"', b'"turn_aborted"')):
            continue
        record = json.loads(line)
        payload = record["payload"]
        turn = payload.get("turn_id")
        if record["type"] == "turn_context":
            if not message or message[0] != turn or not dash["turn_key"](sid, turn):
                return
            if completed is not None and completed != turn:
                return
            return turn, message[1], completed is not None
        if record["type"] != "event_msg":
            continue
        kind = payload.get("type")
        if kind in ("task_started", "turn_aborted"):
            return
        if kind == "task_complete":
            if message or not turn or payload.get("thread_id",sid) != sid or completed not in (None, turn):
                return
            completed = turn
        if kind == "item_completed" and payload.get("item",{}).get("type") == "UserMessage":
            if message or payload.get("thread_id") != sid:
                return
            when = datetime.fromisoformat(record["timestamp"])
            if not when.tzinfo or not 0 <= time.time()-when.timestamp() <= 21600:
                return
            message = (turn, when.timestamp())


def has(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def anchor(db):
    return db.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 1").fetchone()


def promote(db, sid, owner, stamp):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if anchor(db) != owner or not has(db,"tray_input"):
            return False
        current = db.execute("SELECT stamp FROM tray_input WHERE id=1").fetchone()
        if not current or stamp <= current[0] or not 0 <= time.time()-stamp < 30:
            return False
        db.execute("UPDATE tray_input SET session=?,route=?,stamp=? WHERE id=1",(sid,sid,stamp))
        db.execute("INSERT OR REPLACE INTO tray_recent VALUES (?)", (sid,))
        db.execute("DELETE FROM tray_recent WHERE rowid NOT IN "
                   "(SELECT rowid FROM tray_recent ORDER BY rowid DESC LIMIT 32)")
        return True


def repair(home, data, sid, visible, db, result):
    state = policy["latest_store"](home, "state")
    owner = anchor(db) if has(db,"tray_recent") else None
    if not state or not owner:
        return "anchor"
    with closing(policy["readonly"](state)) as meta:
        row = meta.execute("""SELECT t.rollout_path,t.cwd FROM threads t JOIN threads a
            ON t.creator_account_id=a.creator_account_id AND t.creator_user_id=a.creator_user_id
            WHERE a.id=? AND t.id=? AND t.archived=0""",(owner[0],sid)).fetchone()
    if not row or not row[0] or not row[1]:
        return "account"
    path = dash["local_path"](row[0])
    if not dash["matches_session"](home,path,sid):
        return "path"
    prefs = policy["preferences"](data,row[1],sid)
    if not prefs.get("advice"):
        return "disabled"
    key = (data,sid)
    def revision():
        stat = path.stat()
        return path,stat.st_mtime_ns,stat.st_size,owner,visible,prefs["advice"]
    signature = revision()
    def remember(reason, seconds=10):
        if len(_cache) >= 64:
            _cache.clear()
        _cache[key] = signature,time.monotonic()+seconds
        return reason
    cached = _cache.get(key)
    if cached and cached[0] == signature and time.monotonic() < cached[1]:
        return "unchanged"
    turn_info = latest(path,sid)
    if not turn_info:
        return remember("unverified")
    turn, stamp, done = turn_info
    digest = dash["turn_key"](sid,turn)
    def logged():
        return has(db,"recommendation_log") and db.execute(
            "SELECT 1 FROM recommendation_log WHERE turn_hash=?", (digest,)).fetchone()
    def marker():
        return has(db,"advice_turn") and db.execute(
            "SELECT turn,recovered FROM advice_turn WHERE session=?", (sid,)).fetchone()
    if logged():
        return remember("logged")
    if anchor(db) != owner or signature != revision():
        return "changed"
    event = dict(session_id=sid,turn_id=turn,cwd=row[1],transcript_path=str(path),
                 hook_event_name="Stop" if done else "PreToolUse")
    before = marker()
    if not before or before[0] != turn:
        dash["notify"]["recover_advice"](db,home,event,prefs,policy,tray=True)
    after = marker()
    if not after or after[0] != turn:
        return "pending"
    result["recovered"] = bool(after[1] and before != after)
    if signature != revision() or anchor(db) != owner:
        return "changed"
    if done:
        dash["record_recommendation"](db,home,event,prefs,tray=True)
        result["saved"] = bool(logged())
    elif visible and after[1]:
        result["promoted"] = promote(db,sid,owner,stamp)
    if done and not result["saved"]:
        # A delayed input hook can repair the marker without changing the transcript.
        return remember("deferred", seconds=2)
    return remember("saved" if done else "active")


def sync(home, data, sid, visible=False):
    """Called by the tray's serial worker. Never expose IDs or content in results."""
    result = dict(recovered=False,saved=False,promoted=False,reason="missing")
    try:
        log = data/"notifications.sqlite3"
        if str(UUID(sid)) == sid and log.is_file():
            with closing(sqlite3.connect(log.resolve().as_uri()+"?mode=rw",uri=True,timeout=.08)) as db:
                result["reason"] = repair(home,data,sid,visible,db,result)
    except (OSError,TypeError,ValueError,KeyError,AttributeError,OverflowError,sqlite3.Error) as exc:
        result["reason"] = getattr(exc,"sqlite_errorname",type(exc).__name__)
    return result
