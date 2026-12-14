"""On-demand project dashboard. Read only metadata and a bounded page of token samples."""
from contextlib import closing
from datetime import datetime
from uuid import UUID
import os
import sqlite3

PAGE_SIZE = 4


def note_sessions(policy, data):
    path = data/"handoff.sqlite3"
    if not path.exists():
        return set()
    with closing(policy["readonly"](path)) as db:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        sessions = set()
        if "notes" in tables:
            sessions.update(row[0] for row in db.execute("SELECT DISTINCT session FROM notes"))
        if "vault" in tables:
            days = db.execute("SELECT days FROM options WHERE id=1").fetchone()[0]
            sessions.update(row[0] for row in db.execute("""SELECT DISTINCT session FROM vault
                WHERE pinned=1 OR ?=0 OR julianday(stamp)>=julianday('now')-?""",(days,days)))
        return sessions


def measurement(core,home,root,raw,sid,model,offset):
    notify = core["notify"]
    try:
        if str(UUID(sid))!=sid or not raw:
            return {}
        path = core["local_path"](raw)
        if not path.is_relative_to((home/"sessions").resolve()) or not path.name.endswith(sid+".jsonl"):
            return {}
        sample = next(notify["recent_samples"](path,offset),None)
        if not sample:
            return {}
        used,window,_,stamp = sample
        result = dict(used=used,measured=notify["local_time"](stamp))
        if not notify["positive"](window):
            return result
        result["window"] = window
    except (OSError,ValueError,TypeError,AttributeError,RuntimeError,OverflowError):
        return {}
    try:
        limit = notify["estimate_limit"](home,root,model,window)
        if notify["positive"](limit):
            result["remaining"] = max(0,limit-used)
    except (OSError,ValueError,TypeError,AttributeError,OverflowError):
        pass
    return result


def overview(core,home,data,payload):
    policy = core.get("archive",{})
    if "exclusions" not in policy or "scope_keys" not in policy:
        return {"error":"프로젝트 보기는 본체 0.10.1 이상에서 사용할 수 있습니다."}
    sid = payload.get("sid")
    unavailable = {"error":"계정과 프로젝트를 확인할 수 없습니다. 최근 채팅을 다시 선택하세요."}
    state = policy["latest_store"](home,"state")
    if not sid or not state:
        return unavailable
    with closing(policy["readonly"](data/"notifications.sqlite3")) as log, closing(policy["readonly"](state)) as meta:
        log.execute("BEGIN")
        meta.execute("BEGIN")
        recent = [r[0] for r in log.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 12")]
        if sid not in recent:
            return unavailable
        owner = meta.execute("SELECT creator_account_id,creator_user_id,cwd FROM threads WHERE id=? AND archived=0",
                             (sid,)).fetchone()
        if not owner or not all(owner) or not os.path.isabs(owner[2]):
            return unavailable
        latest = next((row for key in recent if (row:=meta.execute(
            "SELECT creator_account_id,creator_user_id FROM threads WHERE id=?",(key,)).fetchone())),None)
        if latest!=owner[:2]:
            return unavailable
        root = core["local_path"](owner[2])
        project = policy["scope_keys"](owner[2],sid)[1]
        # Codex also stores internal guardian sessions without a parent or agent role.
        columns = {r[1] for r in meta.execute("PRAGMA table_info(threads)")}
        conditions = ["creator_account_id=?", "creator_user_id=?", "archived=0"]
        if "source" in columns:
            conditions.append("coalesce(source,'') NOT LIKE '%subagent%'")
        if "attached_thread_parent_id" in columns:
            conditions.append("attached_thread_parent_id IS NULL")
        if meta.execute("SELECT 1 FROM sqlite_master WHERE name='thread_spawn_edges'").fetchone():
            conditions.append("id NOT IN (SELECT child_thread_id FROM thread_spawn_edges WHERE child_thread_id IS NOT NULL)")
        rows = meta.execute("SELECT id,name,title,cwd,rollout_path,model FROM threads WHERE "
                            + " AND ".join(conditions)
                            + " ORDER BY max(coalesce(recency_at,0),coalesce(updated_at,0),coalesce(created_at,0)) DESC,id",
                            owner[:2])
        chats = [(key," ".join((name or title or "제목 없음").split())[:100],path,model)
                 for key,name,title,cwd,path,model in rows if cwd and os.path.isabs(cwd)
                 and policy["scope_keys"](cwd,key)[1]==project]
        if sid not in {row[0] for row in chats}:
            return unavailable
    try:
        notes = note_sessions(policy,data)
    except (OSError,sqlite3.Error,TypeError):
        notes = None
    try:
        excluded = set()
        if (data/"archive.sqlite3").is_file():
            with closing(policy["readonly"](data/"archive.sqlite3")) as db:
                excluded = policy["exclusions"](db)
    except (OSError,sqlite3.Error):
        excluded = None
    keys = {c[0] for c in chats}
    query = (payload.get("query") or "").strip().casefold()
    group = payload.get("group") or "all"
    subset = {"all":keys,"notes":notes,"excluded":excluded}[group]
    if subset is None:
        return {"error":"필터에 필요한 저장소를 읽지 못했습니다. 새로고침해 주세요."}
    filtered = [c for c in chats if c[0] in subset and query in c[1].casefold()]
    pages = (len(filtered)+PAGE_SIZE-1)//PAGE_SIZE
    page = max(0,min(pages-1,int(payload.get("page",0))))
    items = []
    visible = filtered[page*PAGE_SIZE:(page+1)*PAGE_SIZE]
    with closing(policy["readonly"](data/"notifications.sqlite3")) as log:
        offsets = {key:(log.execute("SELECT offset FROM cycles WHERE session=?",(key,)).fetchone() or (0,))[0]
                   for key,_,_,_ in visible}
    for key,title,path,model in visible:
        stats = measurement(core,home,root,path,key,model,offsets[key] or 0)
        items.append(dict(title=title,suffix=key[-6:],selected=key==sid,
                          hasNote=notes is not None and key in notes,
                          excluded=excluded is not None and key in excluded,**stats))
    return dict(project=root.name or str(root),page=page,pages=pages,matched=len(filtered),
                chatCount=len(chats),noteCount=None if notes is None else len(keys & notes),
                excludedCount=None if excluded is None else len(keys & excluded),projectRows=items,
                checkedAt=datetime.now().strftime("%H:%M:%S"))
