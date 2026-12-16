"""Tray settings bridge. Changes require an explicit save or personalization action."""
from contextlib import closing
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
DEFAULTS = dict(percent=90, warning=True, completion=True, days=30, widget=True,
                motion=True, automatic=True, anomaly=False, archive=True, startup=False,
                suggest=False, bias=1, minModel=0, maxModel=2, minEffort=0, maxEffort=2)
ADVICE_KEYS = ("bias", "minModel", "maxModel", "minEffort", "maxEffort")


def valid_bounds(v):
    return (all(type(v[k]) is int and 0 <= v[k] <= 2 for k in ADVICE_KEYS)
            and v["minModel"] <= v["maxModel"] and v["minEffort"] <= v["maxEffort"])


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "CodexContextNotifier"


def startup(change=None):
    if os.name != "nt":
        return False
    import winreg
    access = winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if change is not None else 0)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as key:
            if change is True:
                exe = Path(sys.executable).with_name("pythonw.exe")
                if not exe.is_file():
                    raise FileNotFoundError()
                cmd = subprocess.list2cmdline([str(exe), "-I", "-B", str(ROOT / "tray.pyw"), "--background"])
                if len(cmd) > 260:
                    raise ValueError("startup path too long")
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, cmd)
            elif change is False:
                winreg.DeleteValue(key, RUN_NAME)
                return False
            return bool(winreg.QueryValueEx(key, RUN_NAME)[0])
    except FileNotFoundError:
        if change:
            raise
        return False


def read_options(db):
    values = DEFAULTS.copy()
    if db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "options" in tables:
            row = db.execute("SELECT percent,warning,completion,days,widget,motion,automatic FROM options WHERE id=1").fetchone()
            if row:
                for key, value in zip(("percent","warning","completion","days","widget","motion","automatic"), row):
                    values[key] = bool(value) if type(DEFAULTS[key]) is bool else value
        if "usage_watch" in tables:
            values["anomaly"] = bool(db.execute("SELECT 1 FROM usage_watch WHERE id=1").fetchone())
        if "model_advice" in tables:
            row = db.execute("SELECT enabled,min_sol FROM model_advice WHERE id=1").fetchone()
            if row:
                values.update(suggest=bool(row[0]), minModel=int(bool(row[1])))
                if "advice_bounds" in tables:
                    bounds = db.execute("""SELECT bias,min_model,max_model,min_effort,max_effort
                        FROM advice_bounds WHERE id=1 AND generation=(SELECT generation FROM model_advice WHERE id=1)""").fetchone()
                    if bounds:
                        custom = dict(zip(ADVICE_KEYS, bounds))
                        if valid_bounds(custom):
                            values.update(custom)
        if "policy" in tables:
            row = db.execute("SELECT enabled FROM policy WHERE id=1").fetchone()
            if row:
                values["archive"] = bool(row[0])
    values["startup"] = startup()
    return values


def load(data):
    path = data / "archive.sqlite3"
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            return read_options(db)
    return read_options(None)


def revision(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def notification_context(core,home,data,sid,base):
    policy = core.get("archive",{})
    if "profiles" not in policy:
        return None
    keys = ["global"]
    project = ""
    if sid:
        item = core["request"](home,"snapshot",[sid]).get("current") or {}
        if item.get("sid")==sid and item.get("projectKey"):
            keys += [item["projectKey"],policy["chat_key"](sid)]
            project = item["projectName"]
    if (data/"archive.sqlite3").exists():
        with closing(policy["readonly"](data/"archive.sqlite3")) as db:
            db.execute("BEGIN")
            profiles = policy["profiles"](db,keys,base)
    else:
        profiles = policy["profiles"](None,keys,base)
    return dict(keys=keys,profiles=profiles,project=project,
                ruleRevision=revision([keys,profiles]),policy=policy)


def write_profiles(db,context,profiles,expected,old):
    keys,policy = context["keys"],context["policy"]
    if (len(profiles)!=len(keys) or not profiles[0] or
            revision([keys,policy["profiles"](db,keys,old)])!=expected):
        raise ValueError("Notification settings changed")
    db.execute("CREATE TABLE IF NOT EXISTS alert_profiles(scope TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for key,rule in zip(keys,profiles):
        if rule is None:
            db.execute("DELETE FROM alert_profiles WHERE scope=?",(key,))
        else:
            db.execute("INSERT OR REPLACE INTO alert_profiles VALUES(?,?)",
                       (key,json.dumps(policy["validate_rule"](rule))))


def save(data, values, previous, modern, update=None):
    if (set(values) != set(DEFAULTS) or any(type(values[k]) is not type(v) for k, v in DEFAULTS.items())
            or not valid_bounds(values) or not 50 <= values["percent"] <= 99 or not 1 <= values["days"] <= 365):
        raise ValueError("invalid preferences")
    data.mkdir(parents=True, exist_ok=True)
    changed = False
    with closing(sqlite3.connect(data / "archive.sqlite3", timeout=1)) as db:
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                old = read_options(db)
                if revision(old) != previous:
                    raise ValueError("settings changed")
                if not modern and any(values[k] != old[k] for k in ("warning","completion","percent","days","archive")):
                    raise ValueError("requires core 0.8")
                if update:
                    write_profiles(db,*update,old)
                db.execute("""CREATE TABLE IF NOT EXISTS options(id INTEGER PRIMARY KEY CHECK(id=1),
                    percent INTEGER,warning INTEGER,completion INTEGER,days INTEGER,widget INTEGER,
                    motion INTEGER,automatic INTEGER)""")
                db.execute("""INSERT OR REPLACE INTO options VALUES
                    (1,:percent,:warning,:completion,:days,:widget,:motion,:automatic)""", values)
                if any(old[k] != values[k] for k in ("suggest",) + ADVICE_KEYS):
                    db.execute("""CREATE TABLE IF NOT EXISTS model_advice(
                        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, min_sol INTEGER, generation TEXT)""")
                    db.execute("INSERT OR REPLACE INTO model_advice VALUES(1,?,?,hex(randomblob(16)))",
                               (values["suggest"], values["minModel"] >= 1))
                    db.execute("""CREATE TABLE IF NOT EXISTS advice_bounds(
                        id INTEGER PRIMARY KEY CHECK(id=1), generation TEXT, bias INTEGER,
                        min_model INTEGER, max_model INTEGER, min_effort INTEGER, max_effort INTEGER)""")
                    db.execute("""INSERT OR REPLACE INTO advice_bounds
                        SELECT id,generation,:bias,:minModel,:maxModel,:minEffort,:maxEffort
                        FROM model_advice WHERE id=1""", values)
                if old["anomaly"] != values["anomaly"]:
                    db.execute("CREATE TABLE IF NOT EXISTS usage_watch(id INTEGER PRIMARY KEY, since INTEGER)")
                    if values["anomaly"]:
                        db.execute("INSERT OR REPLACE INTO usage_watch VALUES(1, strftime('%s','now'))")
                    else:
                        db.execute("DELETE FROM usage_watch WHERE id=1")
                if old["archive"] != values["archive"] or old["days"] != values["days"]:
                    # Invalidate in-flight permits. Never archive on the day of a change.
                    db.execute("""CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY CHECK(id=1),
                               enabled INTEGER,day TEXT,permit TEXT)""")
                    db.execute("INSERT OR REPLACE INTO policy VALUES(1,?,?, '')",
                               (int(values["archive"]), date.today().isoformat()))
                if old["startup"] != values["startup"]:
                    startup(values["startup"])
                    changed = True
        except Exception:
            if changed:
                startup(old["startup"])
            raise


def chats(core,home,data,dashboard,payload):
    policy=core.get("archive",{})
    if "preview" not in policy:
        return {"error":"채팅 관리는 본체 0.10.1 이상에서 사용할 수 있습니다."}
    sid=payload.get("sid")
    if not sid or (core["request"](home,"snapshot",[sid]).get("current") or {}).get("sid")!=sid:
        return {"error":"확인할 채팅을 다시 선택하세요."}
    if payload.get("audit"):
        if "archive_history" not in policy:
            return {"error":"보관 내역은 본체 0.11.0 이상에서 지원합니다."}
        return dict(notes=policy["archive_history"](data,home,sid))
    if payload.get("notes"):
        helper=runpy.run_path(str(dashboard.parent/"hooks/handoff.py"))
        if "manage" in helper:
            return helper["manage"](data,home,sid,payload)
        return dict(notes=helper["history"](data,sid))
    result=policy["preview"](data,home,sid)
    target=payload.get("target")
    if target:
        enabled=payload["exclude"]
        allowed=[result["selectedChat"]]+result["planned"]+result["blocked"]
        if not any(v["id"]==target and v["excluded"] is not enabled for v in allowed):
            return {"error":"목록이 바뀌었습니다. 새로고침 후 다시 확인하세요."}
        data.mkdir(parents=True,exist_ok=True)
        policy["exclude"](data,target,enabled)
        result=policy["preview"](data,home,sid)
    return result


def diagnostics(data):
    """Local read-only checks. Only allowlisted labels and counts leave this process."""
    import time
    hooks = ("UserPromptSubmit","PreToolUse","Stop","PreCompact","PostCompact")
    names = ("archive","notifications","health","handoff","recovery")
    status = {}
    outcomes = {}
    personal = "미확인"
    deadline = time.monotonic()+4
    for name in names:
        path = data/(name+".sqlite3")
        if not path.is_file():
            status[name] = "기록 없음"
            continue
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.1)) as db:
                db.set_progress_handler(lambda: int(time.monotonic()>deadline), 5000)
                result = db.execute("PRAGMA quick_check(1)").fetchone()
                if result != ("ok",):
                    status[name] = "오류"
                    continue
                status[name] = "정상"
                if name=="health":
                    for hook,ok,issue in db.execute("SELECT hook,last_ok,last_issue FROM outcomes LIMIT 6"):
                        if hook in hooks:
                            outcomes[hook] = "문제" if issue and (not ok or str(issue)>=str(ok)) else ("성공" if ok else "미확인")
                if name=="notifications":
                    enabled = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_state'").fetchone()
                    if enabled:
                        enabled = db.execute("SELECT 1 FROM personal_state WHERE id=1 AND enabled=1").fetchone()
                    personal = "켜짐" if enabled else "꺼짐"
        except (sqlite3.Error,OSError) as error:
            code = getattr(error,"sqlite_errorcode",0) or 0
            status[name] = {5:"사용 중",6:"사용 중",9:"시간 초과"}.get(code & 255,"읽기 실패")
    lines = ["DB 검사  %d/%d 정상" % (sum(v=="정상" for v in status.values()),len(names))]
    lines.extend(name+" · "+value for name,value in status.items() if value!="정상")
    lines.append("개인화  "+personal)
    if os.environ.get("CONTEXT_NOTIFIER_HEALTH")=="0":
        lines.append("훅 기록 꺼짐")
    else:
        lines.append("훅 마지막 처리  %d/5 성공" % sum(v=="성공" for v in outcomes.values()))
        lines.extend(name+" · "+outcomes.get(name,"미확인") for name in hooks if outcomes.get(name)!="성공")
    lines.append("훅 신뢰 여부는 Codex에서 확인하세요.")
    return {"diagnosis":"\n".join(lines)}


def manage(home, dashboard, action, payload):
    data = home / "plugins/data/context-notifier-context-notifier-local"
    if action == "diagnose":
        return diagnostics(data)
    if action == "boot":
        return {"options": load(data)}
    core = runpy.run_path(str(dashboard))
    if action=="personal":
        if "personal" not in core:
            return {"error":"본체를 업데이트하세요."}
        if payload.get("op") not in ("enable","disable","reset"):
            sid = payload.get("sid")
            current = core["dashboard"](home,data,sid)[1]
            if not sid or current.get("sid")!=sid or current.get("personalToken")!=payload.get("token"):
                return {"error":"요청이 변경됐습니다. 최신 추천을 확인하세요."}
        data.mkdir(parents=True,exist_ok=True)
        return core["personal"]["change"](data,payload)
    if action=="statistics":
        engine = dashboard.parent/"hooks/usage_stats.py"
        # Keep the original five periods available with older core installations.
        return runpy.run_path(str(engine if engine.is_file() else ROOT/"statistics.py"))["report"](core,home,data,payload.get("sid"),automatic=payload.get("automatic") is True)
    if action=="project":
        return runpy.run_path(str(ROOT/"project.py"))["overview"](core,home,data,payload)
    if action=="chats":
        return chats(core,home,data,dashboard,payload)
    modern = "preferences" in core.get("archive", {})
    if action == "settings":
        values = load(data)
        result = core["request"](home, "settings", [])
        context = notification_context(core,home,data,payload.get("sid"),values)
        if context:
            result.update(profiles=context["profiles"],ruleRevision=context["ruleRevision"],
                          project=context["project"],sid=payload.get("sid"))
        if "personal" in core:
            result.update(supportsPersonal=True,personalEnabled=False)
            log = data/"notifications.sqlite3"
            if log.is_file():
                with closing(core["archive"]["readonly"](log)) as db:
                    result["personalEnabled"] = core["personal"]["enabled"](db)
        return dict(result, supportsAdvice="custom_recommendation" in core, supportsWatch=(dashboard.parent/"hooks/usage_watch.py").is_file(), options=values, optionsRevision=revision(values), supportsOptions=modern,
                    core=json.loads(dashboard.with_name("plugin.json").read_bytes())["version"])
    if action != "save":
        raise ValueError("unknown operation")
    old = load(data)
    if revision(old) != payload["optionsRevision"]:
        return {"error": "설정이 바뀌었습니다. 다시 열어 주세요."}
    values = payload["options"]
    update = rollback = None
    if payload.get("profiles"):
        ctx = notification_context(core,home,data,payload.get("sid"),old)
        if not ctx or payload["ruleRevision"]!=ctx["ruleRevision"]:
            return {"error":"채팅 또는 알림 설정이 변경되었습니다. 다시 열어 주세요."}
        profiles = payload["profiles"]
        for key in ("percent","warning","completion"):
            profiles[0][key] = values[key]
        if profiles!=ctx["profiles"]:
            update = (ctx,profiles,ctx["ruleRevision"])
            rollback = (ctx,ctx["profiles"],revision([ctx["keys"],profiles]))
    save(data, values, payload["optionsRevision"], modern,update)
    if payload.get("changeLimit"):
        try:
            result = core["request"](home, "save", [payload["revision"], payload["amount"], payload["window"]])
            if not result.get("saved"):
                raise ValueError("revision")
        except Exception:
            try:
                save(data, old, revision(values), modern,rollback)
            except Exception:
                return {"error": "일부 설정이 저장됐습니다. 설정을 다시 열어 확인하세요."}
            return {"error": "압축 기준을 저장할 수 없습니다. 설정을 다시 열어 주세요."}
    return {"saved": True, "options": values}


if __name__ == "__main__":
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
        result = manage(home, Path(sys.argv[1]), sys.argv[2], json.load(sys.stdin.buffer))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, ImportError):
        result = {"error": "설정 파일과 권한을 확인하고 다시 열어 주세요."}
    print(json.dumps(result, ensure_ascii=True))
