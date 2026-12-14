"""Daily archive eligibility. Only the desktop's registered tool can archive chats."""
import hashlib
import json
import os
import shlex
import sqlite3
import sys
import time
from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

DAYS = 30
ON = "자동 보관 켜기"
OFF = "자동 보관 끄기"
INTRO = "채팅 자동 보관이 켜져 있습니다. 오늘은 보관하지 않습니다. 다음 날부터 30일 이상 사용하지 않은 채팅을 확인합니다. 고정하거나 작업 중인 채팅은 제외합니다. 원하지 않으면 ‘자동 보관 끄기’를 보내세요."
SETTINGS = "SELECT enabled, day, permit FROM policy WHERE id=1"


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)


RULE = dict(percent=90, warning=True, completion=True, multi=False, smart=False,
            caution=70, early=85, urgent=95, showCaution=True, showEarly=True, showUrgent=True)


def chat_key(sid):
    return "c:"+hashlib.sha256(sid.encode()).hexdigest()


def scope_keys(cwd=None, sid=None):
    keys = ["global"]
    if cwd and sid:
        project = os.path.normcase(os.path.normpath(str(cwd).removeprefix("\\\\?\\")))
        keys.extend(["p:"+hashlib.sha256(project.encode()).hexdigest(),
                     chat_key(sid)])
    elif sid:
        keys.append(chat_key(sid))
    return keys


def validate_rule(rule):
    if (not isinstance(rule,dict) or set(rule)!=set(RULE)
            or any(type(rule[k]) is not type(v) for k,v in RULE.items())
            or not 50 <= rule["percent"] <= 99
            or not 1 <= rule["caution"] < rule["early"] < rule["urgent"] <= 99):
        raise ValueError("Invalid notification profile")
    return rule


def profiles(db, keys, base):
    values = [None]*len(keys)
    if db and db.execute("SELECT 1 FROM sqlite_master WHERE name='alert_profiles' AND type='table'").fetchone():
        for i,key in enumerate(keys):
            row = db.execute("SELECT value FROM alert_profiles WHERE scope=?", (key,)).fetchone()
            if row:
                values[i] = validate_rule(json.loads(row[0]))
    # Old trays may still change these global values.
    values[0] = dict(values[0] or RULE, **{k:base[k] for k in ("percent","warning","completion")})
    return values


def preferences(data, cwd=None, sid=None):
    defaults = dict(RULE, days=DAYS)
    path = data / "archive.sqlite3"
    if not path.is_file():
        return defaults
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.08)) as db:
            db.execute("BEGIN")
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='options' AND type='table'").fetchone():
                row = db.execute("SELECT percent,warning,completion,days FROM options WHERE id=1").fetchone()
                if row and all(type(x) is int for x in row) and 50 <= row[0] <= 99 and 1 <= row[3] <= 365:
                    defaults.update(percent=row[0], warning=bool(row[1]), completion=bool(row[2]), days=row[3])
            rules = profiles(db, scope_keys(cwd,sid), defaults)
            return dict(defaults, **next(r for r in reversed(rules) if r))
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return defaults


def thresholds(rule, limit):
    def line(percent):
        return (limit*percent+99)//100 if limit else None
    if not rule["multi"]:
        return None, line(rule["percent"]), None
    return tuple(line(rule[k]) if rule["show"+k.capitalize()] else None
                 for k in ("caution","early","urgent"))


def latest_store(home, name):
    versions = [(int(p.stem.split("_")[-1]), p) for p in home.glob(name + "_*.sqlite")
                if p.stem.split("_")[-1].isdigit()]
    return max(versions)[1] if versions else None


def groups(home, current, cutoff):
    # Read only metadata. Account visibility, live activity and desktop pins are
    # checked separately by the desktop immediately before each archive call.
    store = latest_store(home, "state")
    if store is None:
        raise OSError("Codex state database unavailable")
    with closing(readonly(store)) as db:
        db.execute("BEGIN")
        rows = db.execute("""SELECT id, created_at, updated_at, recency_at, archived,
                             is_pinned, attached_thread_parent_id FROM threads""").fetchall()
        edges = db.execute("SELECT parent_thread_id, child_thread_id FROM thread_spawn_edges").fetchall()
    protected = {current}
    goals = latest_store(home, "goals")
    if goals is not None:  # Codex creates the goal store on first use.
        with closing(readonly(goals)) as db:
            protected.update(r[0] for r in db.execute(
                "SELECT thread_id FROM thread_goals WHERE status IS NOT 'complete'"))
    children = defaultdict(set)
    parents = set()
    for parent, child in edges + [(row[6], row[0]) for row in rows if row[6]]:
        children[parent].add(child)
        parents.add(child)
    metadata = {r[0]: r for r in rows}
    candidates = {}
    for root in metadata.keys() - parents:
        if metadata[root][4] != 0:
            continue
        visited, members, pending = set(), [], [root]
        while pending:
            member = pending.pop()
            row = metadata.get(member)
            if not row or member in visited:
                break
            visited.add(member)
            pending.extend(children[member])
            if row[4] == 1:
                continue
            if (member in protected or row[4] != 0 or row[5] != 0
                    or not all(type(t) is int and 0 < t <= cutoff for t in row[1:4])):
                break
            if str(UUID(member)) != member:
                break
            members.append(member)
        else:
            candidates[root] = sorted(members)
    return candidates


def next_action(db, command, today):
    db.execute("""CREATE TABLE IF NOT EXISTS policy
                  (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, day TEXT, permit TEXT)""")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(SETTINGS).fetchone()
        if command == OFF:
            db.execute("INSERT OR REPLACE INTO policy VALUES (1, 0, ?, '')", (today,))
            return "채팅 자동 보관을 껐습니다. ‘자동 보관 켜기’로 다시 켤 수 있습니다.", None
        if row is None or (command == ON and not row[0]):
            db.execute("INSERT OR REPLACE INTO policy VALUES (1, 1, ?, '')", (today,))
            return INTRO, None
        if command == ON:
            return "채팅 자동 보관이 이미 켜져 있습니다.", None
        if not row[0] or row[1] >= today:
            return None, None
        permit = uuid4().hex
        db.execute("UPDATE policy SET day=?, permit=? WHERE id=1", (today, permit))
        return None, permit


def archive_days(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='options' AND type='table'").fetchone():
        return DAYS
    row = db.execute("SELECT days FROM options WHERE id=1").fetchone()
    if not row or type(row[0]) is not int or not 1 <= row[0] <= 365:
        raise ValueError("Invalid archive period")
    return row[0]


def eligible_now(data, home, current, permit):
    with closing(readonly(data / "archive.sqlite3")) as db:
        row = db.execute(SETTINGS).fetchone()
        if row != (1, date.today().isoformat(), permit) or not permit:
            return {}
        days = archive_days(db)
    return groups(home, current, int(time.time()) - days * 86400)


def archive_hook(event, data, home):
    session = event.get("session_id")
    prompt = event.get("prompt")
    if (event.get("hook_event_name") != "UserPromptSubmit" or not isinstance(prompt, str)
            or not session or event.get("agent_id") not in (None, session)):
        return {}
    command = prompt.strip()
    data.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(data / "archive.sqlite3", timeout=2)) as db:
        note, permit = next_action(db, command, date.today().isoformat())
        days = archive_days(db) if permit or note == INTRO else DAYS
        if note == INTRO:
            note = note.replace("30일", f"{days}일")
    if note:
        if command in (ON, OFF):
            return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                          "additionalContext": "컨텍스트 알림 설정 결과를 그대로 알려주세요. " + note}}
        return {"systemMessage": note}
    if not permit:
        return {}
    if not eligible_now(data, home, session, permit):
        return {}
    # Encode only fixed, trusted installation paths and the generated permit as shell arguments.
    args = list(map(str, (sys.executable, "-I", Path(__file__).resolve(), data, home, session, permit)))
    if os.name == "nt":
        check = "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in args)
    else:
        check = shlex.join(args)
    script = Path(__file__).with_name("archive-desktop.js").read_text(encoding="utf-8")
    script += "\ntext(await archiveIdleChats(tools, " + json.dumps(check) + ", " + str(days) + "));"
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
            "컨텍스트 알림의 하루 한 번 자동 보관 점검입니다. 일반 도구 권한을 사용해 다음 JavaScript를 "
            "functions.exec에서 실행하세요. 별도 검색이나 다른 방법으로 대체하지 마세요. 도구가 없거나 incomplete이면 "
            "확인하지 못한 대상은 보관을 건너뛰었다고 알려주세요. 실제 보관 건수가 있으면 건수와 "
            "설정의 보관된 채팅에서 복원할 수 있음을 알려주고 사용자의 원래 요청을 계속하세요.\n" + script}}


if __name__ == "__main__":
    data, home, current, permit, target = sys.argv[1:]
    available = eligible_now(Path(data), Path(home), current, permit)
    if target.startswith("after-"):
        cursor = target.removeprefix("after-")
        print(json.dumps(sorted(key for key in available if key > cursor)[:50]))
    else:
        print(json.dumps(available.get(target, [])))
