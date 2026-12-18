"""Read local Codex token counters on demand. No persistent cache or transcript output."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import time
from uuid import UUID

MAX_RECORD = 256 * 1024
TOKEN = re.compile(rb'"token_count"')
FIELDS = ("total_tokens", "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens")


def token_events(stream):
    """Scan fixed file length; don't materialize tool output or half-written final lines."""
    if not os.fstat(stream.fileno()).st_size:
        return
    with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        last_end = -1
        for match in TOKEN.finditer(buf):
            pos = match.start()
            if pos <= last_end:
                continue
            start = buf.rfind(b"\n", max(0, pos-1024), pos)+1
            if not start and pos > 1024:
                continue
            end = buf.find(b"\n", match.end(), match.end()+MAX_RECORD)
            if end < 0:
                continue
            last_end = end
            if b'"event_msg"' not in buf[start:pos]:
                continue
            try:
                item = json.loads(buf[start:end])
                payload = item["payload"]
                if item["type"] != "event_msg" or payload["type"] != "token_count":
                    continue
                stamp = datetime.fromisoformat(item["timestamp"])
                if stamp.tzinfo is None:
                    continue
                yield stamp.timestamp(), payload.get("info")
            except (KeyError, TypeError, ValueError, RecursionError, OverflowError, OSError):
                continue


def amount(obj, key):
    value = obj.get(key) if isinstance(obj,dict) else None
    return value if type(value) is int and 0 <= value < 2**63 else None


def samples(events, start, end, created, issues):
    previous = None
    for timestamp, info in events:
        if not isinstance(info,dict):
            continue
        total = amount(info.get("total_token_usage"),"total_tokens")
        last = info.get("last_token_usage")
        before = previous
        if total is not None:
            previous = total
        # Prior samples establish the baseline even across a local date boundary.
        if timestamp < max(start,created-1) or timestamp > end:
            continue
        if total is not None and total == before:
            issues["duplicates"] += 1
            continue
        if not amount(last,"total_tokens"):
            issues["skipped"] += 1
            continue
        values = [amount(last,key) for key in FIELDS]
        if total is None:
            issues["skipped"] += 1
            continue
        # Never attribute a gap or an inherited cumulative balance to a single request.
        if total-(before or 0) != values[0]:
            issues["discontinuities"] += 1
        yield datetime.fromtimestamp(timestamp), values


def sources(policy,home,data,sid,automatic):
    state = policy["latest_store"](home,"state")
    if not state or (not automatic and not sid):
        raise ValueError("Missing account anchor")
    with closing(policy["readonly"](data/"notifications.sqlite3")) as log, closing(policy["readonly"](state)) as db:
        db.execute("BEGIN")
        recent = [r[0] for r in log.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 32")]
        # Older snapshot readers may skip a new rollout filename and fall back to an
        # unrelated account. Derive automatic scope from hook order, never that fallback.
        if not recent:
            raise ValueError("No recent activity")
        owner = db.execute("SELECT creator_account_id,creator_user_id FROM threads WHERE id=?",(recent[0],)).fetchone()
        if not owner or not all(owner):
            raise ValueError("Unknown account")
        if not automatic:
            pinned = db.execute("SELECT creator_account_id,creator_user_id FROM threads WHERE id=? AND archived=0",(sid,)).fetchone()
            if sid not in recent or pinned!=owner:
                raise ValueError("Account changed")
        columns = {r[1] for r in db.execute("PRAGMA table_info(threads)")}
        conditions = ["creator_account_id=?", "creator_user_id=?"]
        if "source" in columns:
            conditions.append("coalesce(source,'') NOT LIKE '%subagent%'")
        if "attached_thread_parent_id" in columns:
            conditions.append("attached_thread_parent_id IS NULL")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='thread_spawn_edges'").fetchone():
            conditions.append("id NOT IN (SELECT child_thread_id FROM thread_spawn_edges WHERE child_thread_id IS NOT NULL)")
        return db.execute("SELECT id,cwd,rollout_path,created_at FROM threads WHERE "+" AND ".join(conditions),owner).fetchall()


def collect(core,home,rows,now,issues):
    start = (datetime.fromtimestamp(now).date()-timedelta(days=29))
    midnight = datetime.combine(start,datetime.min.time()).timestamp()
    roots = [(home/name).resolve() for name in ("sessions","archived_sessions")]
    for sid,cwd,raw,created in rows:
        try:
            if not raw or str(UUID(sid))!=sid:
                raise ValueError()
            path = core["local_path"](raw)
            if not any(path.is_relative_to(root) for root in roots) or path.suffix!=".jsonl":
                raise ValueError()
            with path.open("rb") as stream:
                if not path.name.endswith(sid+".jsonl"):
                    # Desktop can append a second UUID to the rollout filename.
                    if not re.search(re.escape(sid)+r"_[0-9a-f-]{36}\.jsonl$",path.name):
                        raise ValueError()
                    meta=json.loads(stream.readline(MAX_RECORD))
                    if meta["type"]!="session_meta" or meta["payload"]["id"]!=sid:
                        raise ValueError()
                    stream.seek(0)
                project = os.path.normcase(os.path.normpath(cwd.removeprefix("\\\\?\\"))) if cwd and os.path.isabs(cwd) else ""
                for stamp,values in samples(token_events(stream),midnight,now,created or 0,issues):
                    yield project,sid,stamp,values
                issues["files"] += 1
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,OverflowError):
            issues["unavailable"] += 1


class Totals:
    def __init__(self, size):
        self.bars = [0]*size
        self.values = [0]*len(FIELDS)
        self.chats = set()
        self.requests = 0

    def add(self,sid,index,values):
        self.chats.add(sid)
        self.requests += 1
        self.bars[index] += values[0]
        for i,value in enumerate(values):
            if value is None:
                self.values[i] = None
            elif self.values[i] is not None:
                self.values[i] += value

    def view(self,name,key=None):
        return dict(label=name,projectKey=key,bars=self.bars,values=self.values,chats=len(self.chats),requests=self.requests)


def report(core,home,data,sid,now=None,automatic=False):
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).date()
    monday = today-timedelta(days=today.weekday())
    try:
        rows = sources(core["archive"],home,data,sid,automatic)
    except ValueError:
        return {"error":"최근 채팅에서 계정을 확인한 후 다시 열어 주세요."}
    issues = dict(files=0,unavailable=0,duplicates=0,discontinuities=0,skipped=0)
    periods = [(today,today,24),(today-timedelta(days=6),today,7),
               (monday,today,today.weekday()+1),(monday-timedelta(days=7),monday-timedelta(days=1),7),
               (today-timedelta(days=29),today,30)]
    groups = [defaultdict(lambda n=n:Totals(n)) for _,_,n in periods]
    for project,key,stamp,values in collect(core,home,rows,now,issues):
        day = stamp.date()
        for (first,last,n),group in zip(periods,groups):
            if first<=day<=last:
                index = stamp.hour if n==24 else (day-first).days
                group[None].add(key,index,values)
                group[project].add(key,index,values)
    reports=[]
    for (first,last,n),group in zip(periods,groups):
        overall = group[None].view("전체 프로젝트")
        keys = sorted((p for p in group if p is not None),key=lambda p:(-group[p].values[0],p))
        names = [Path(p).name or p or "폴더 미지정" for p in keys]
        projects=[]
        for key,name in zip(keys,names):
            project_key = hashlib.sha256(key.encode()).hexdigest() if key else "unknown"
            if names.count(name)>1:
                name += " · "+project_key[-6:]
            projects.append(group[key].view(name,project_key))
        reports.append(dict(first=first.isoformat(),last=last.isoformat(),overall=overall,projects=projects))
    return dict(reports=reports,coverage=issues,checkedAt=datetime.fromtimestamp(now).strftime("%H:%M:%S"))
