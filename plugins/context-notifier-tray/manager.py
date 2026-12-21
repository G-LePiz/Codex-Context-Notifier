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
                widgetTitle=False, widgetMode=0, widgetTheme=0, widgetOpacity=100, widgetDisplay=0,
                motion=True, automatic=True, anomaly=False, archive=True, startup=False,
                autoInstall=False, eco=False, quiet=False, quietStart=1320, quietEnd=480, cleanup=True,
                suggest=False, bias=1, minModel=0, maxModel=2, minEffort=0, maxEffort=2)
ADVICE_KEYS = ("bias", "minModel", "maxModel", "minEffort", "maxEffort")


WIDGET_KEYS = ("widgetMode","widgetTheme","widgetOpacity","widgetDisplay")


def valid_widget(v):
    return (all(type(v[k]) is int for k in WIDGET_KEYS)
            and v["widgetMode"] in range(3) and v["widgetTheme"] in range(3)
            and v["widgetOpacity"] in (70,85,100) and 0 <= v["widgetDisplay"] <= 9999)


def valid_bounds(v):
    return (all(type(v[k]) is int and 0 <= v[k] <= 2 for k in ADVICE_KEYS)
            and v["minModel"] <= v["maxModel"] and v["minEffort"] <= v["maxEffort"])


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "CodexContextNotifier"


def launch_command():
    exe = Path(sys.executable).with_name("pythonw.exe")
    if not exe.is_file() or not (ROOT/"tray.pyw").is_file():
        raise FileNotFoundError()
    return subprocess.list2cmdline([str(exe), "-I", "-B", str(ROOT/"tray.pyw"), "--background"])


def launch_state(first=False, repair=False):
    if os.name != "nt":
        return "unsupported"
    import winreg
    def read(path):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return winreg.QueryValueEx(key, RUN_NAME)[0]
        except FileNotFoundError:
            return None
    try:
        value = read(RUN_KEY)
        approval = read(r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run")
        if isinstance(approval, bytes) and approval[:1] in (b"\x03", b"\x07"):
            return "blocked"
        if value is None and not (first and approval is None):
            return "off"
        cmd = launch_command()
        if value != cmd and (repair or (first and value is None)):
            startup(True)
            value = read(RUN_KEY)
        return "ok" if value == cmd else "stale"
    except (OSError, ValueError):
        return "error"


def startup(change=None):
    if os.name != "nt":
        return False
    import winreg
    access = winreg.KEY_QUERY_VALUE | (winreg.KEY_SET_VALUE if change is not None else 0)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as key:
            if change is True:
                cmd = launch_command()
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
        if "widget_title" in tables:
            values["widgetTitle"] = bool(db.execute("SELECT 1 FROM widget_title WHERE id=1").fetchone())
        if "widget_layout" in tables:
            row = db.execute("SELECT mode,theme,opacity,display FROM widget_layout WHERE id=1").fetchone()
            if row and valid_widget(dict(zip(WIDGET_KEYS,row))):
                values.update(zip(WIDGET_KEYS,row))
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
        if "maintenance" in tables:
            row=db.execute("SELECT install,eco,quiet,start,end,cleanup FROM maintenance WHERE id=1").fetchone()
            if row:
                values.update(autoInstall=bool(row[0]),eco=bool(row[1]),quiet=bool(row[2]),
                              quietStart=row[3],quietEnd=row[4],cleanup=bool(row[5]))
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


def validate_options(values):
    if (set(values) != set(DEFAULTS) or any(type(values[k]) is not type(v) for k, v in DEFAULTS.items())
            or not valid_widget(values) or not valid_bounds(values) or not 50 <= values["percent"] <= 99 or not 1 <= values["days"] <= 365):
        raise ValueError("invalid preferences")
    if not (0<=values["quietStart"]<1440 and 0<=values["quietEnd"]<1440) or (
            values["quiet"] and values["quietStart"]==values["quietEnd"]):
        raise ValueError("quiet hours")


def save(data, values, previous, modern, update=None):
    validate_options(values)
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
                if old["widgetTitle"] != values["widgetTitle"]:
                    db.execute("CREATE TABLE IF NOT EXISTS widget_title(id INTEGER PRIMARY KEY CHECK(id=1))")
                    db.execute("INSERT OR IGNORE INTO widget_title VALUES(1)" if values["widgetTitle"]
                               else "DELETE FROM widget_title WHERE id=1")
                if any(old[k] != values[k] for k in WIDGET_KEYS):
                    db.execute("""CREATE TABLE IF NOT EXISTS widget_layout(
                        id INTEGER PRIMARY KEY CHECK(id=1),mode INTEGER,theme INTEGER,opacity INTEGER,display INTEGER)""")
                    db.execute("""INSERT OR REPLACE INTO widget_layout VALUES
                        (1,:widgetMode,:widgetTheme,:widgetOpacity,:widgetDisplay)""", values)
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
                db.execute("""CREATE TABLE IF NOT EXISTS maintenance(
                    id INTEGER PRIMARY KEY,install INTEGER,eco INTEGER,quiet INTEGER,start INTEGER,end INTEGER,cleanup INTEGER)""")
                db.execute("INSERT OR REPLACE INTO maintenance VALUES(1,:autoInstall,:eco,:quiet,:quietStart,:quietEnd,:cleanup)",values)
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


def cleanup_history(data):
    """Drop only expired diagnostic records. Leave chats, votes and backups intact."""
    import time
    cutoff=int(time.time())-31*86400
    for file,tables in (("health",("hook_trace",)),("notifications",("recommendation_gaps","recovered_turns"))):
        path=data/(file+".sqlite3")
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True,timeout=.05)) as db, db:
                for table in tables:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                        stamp="CAST(strftime('%s',stamp) AS INTEGER)" if table=="hook_trace" else "stamp"
                        db.execute("DELETE FROM "+table+" WHERE rowid IN (SELECT rowid FROM "+table+
                                   " WHERE "+stamp+"<? LIMIT 500)",(cutoff,))
        except (OSError,sqlite3.Error):
            continue


def diagnostics(data):
    """Local read-only checks. Only allowlisted labels and counts leave this process."""
    import time
    hooks = ("UserPromptSubmit","PreToolUse","Stop","PreCompact","PostCompact")
    names = ("archive","notifications","health","handoff","recovery")
    status = {}
    outcomes = {}
    last_success = {}
    def local_clock(value):
        from datetime import datetime
        try:
            when = datetime.fromisoformat(value) if isinstance(value,str) else datetime.fromtimestamp(value)
            return when.astimezone().strftime("%m-%d %H:%M:%S")
        except (ValueError, TypeError, OverflowError, OSError):
            return "미확인"
    personal = "미확인"
    audit = []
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
                            if ok:
                                last_success[hook] = local_clock(ok)
                            outcomes[hook] = "문제" if issue and (not ok or str(issue)>=str(ok)) else ("성공" if ok else "미확인")
                if name=="notifications":
                    enabled = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_state'").fetchone()
                    if enabled:
                        enabled = db.execute("SELECT 1 FROM personal_state WHERE id=1 AND enabled=1").fetchone()
                    personal = "켜짐" if enabled else "꺼짐"
                    present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    since = int(time.time())-7*86400
                    if "recommendation_log" in present:
                        saved = db.execute("SELECT count(*) FROM recommendation_log WHERE stamp>=?",(since,)).fetchone()[0]
                        audit.append("최근 7일 추천 저장  %d건" % saved)
                        if saved:
                            last = db.execute("SELECT max(stamp) FROM recommendation_log").fetchone()[0]
                            audit.append("전체 대화 마지막 저장  "+local_clock(last))
                    if "recommendation_gaps" in present:
                        counts = dict(db.execute("SELECT reason,count(*) FROM recommendation_gaps WHERE stamp>=? GROUP BY reason",(since,)))
                        audit.append("최근 7일 저장 보류  기록 %d · 설정 %d · 요청 ID %d · 대화 ID %d" %
                                     tuple(counts.get(k,0) for k in ("context","settings","turn","session")))
        except (sqlite3.Error,OSError) as error:
            code = getattr(error,"sqlite_errorcode",0) or 0
            status[name] = {5:"사용 중",6:"사용 중",9:"시간 초과"}.get(code & 255,"읽기 실패")
    lines = ["DB 검사  %d/%d 정상" % (sum(v=="정상" for v in status.values()),len(names))]
    lines.extend(name+" · "+value for name,value in status.items() if value!="정상")
    lines.append("개인화  "+personal)
    lines.extend(audit)
    if os.environ.get("CONTEXT_NOTIFIER_HEALTH")=="0":
        lines.append("훅 기록 꺼짐")
    else:
        lines.append("훅 마지막 처리  %d/5 성공" % sum(v=="성공" for v in outcomes.values()))
        lines.append("전체 대화 마지막 성공 (현지 시각)")
        for event in ("UserPromptSubmit","PreToolUse","Stop"):
            lines.append(event+" · "+last_success.get(event,"미확인"))
        lines.extend(name+" · "+outcomes.get(name,"미확인") for name in hooks if outcomes.get(name)!="성공")
    lines.append("훅 신뢰 여부는 Codex에서 확인하세요.")
    return {"diagnosis":"\n".join(lines)}


def weekly(period, view, partial, checked):
    """A shareable summary. Never include chat labels, project names or IDs."""
    from datetime import timedelta
    start = date.fromisoformat(period["first"])
    lines = [f'주간 리포트  {start:%Y.%m.%d} ~ {period["last"][5:].replace("-", ".")}',
             ("선택 프로젝트" if view.get("projectKey") else "전체 프로젝트")+
             " · "+checked+" 집계"+(" · 부분 집계" if partial else "")]
    if not view["requests"]:
        return "\n".join(lines+["확인된 사용량 기록이 없습니다."])
    total = view["values"][0]
    bars = view["bars"]
    lines += [f'처리 {total:,} 토큰 · 채팅 {view["chats"]:,}개',
              f'사용량 기록 {view["requests"]:,}건 · 활동 {sum(x>0 for x in bars)}일']
    if total and bars:
        peak = max(bars)
        day = start+timedelta(days=bars.index(peak))
        lines.append(f'최다 사용  {day:%m.%d} · {peak:,} 토큰 ({peak/total:.1%})')
    efficiency = view.get("efficiency") or {}
    if efficiency:
        cache = efficiency.get("cachePct")
        lines.append("캐시 입력 "+("—" if cache is None else f"{cache}%")+f' · 압축 {efficiency["compactions"]}회')
    routing = view.get("routing") or {}
    if routing.get("models"):
        top = routing["models"][0]
        lines.append(f'최다 처리 모델  {top["name"]} · {top["pct"]}%')
    if routing.get("compared"):
        lines.append(f'추천 일치 {routing["same"]}/{routing["compared"]}건 ({routing["matchPct"]}%)')
    else:
        lines.append("추천 일치율 · 비교 기록 없음")
    analysis = view.get("analysis")
    if analysis:
        lines.extend(["", "직전 주 비교  "+analysis["baseline"], *analysis["comparison"]])
        if any(chat.get("handoff") for chat in analysis["ranking"]):
            lines.append("제안 · 반복 압축된 채팅은 작업 인수인계를 검토하세요.")
        elif routing.get("compared",0)>=5 and routing["matchPct"]<50:
            lines.append("제안 · 추천 일치율이 낮습니다. 추천 범위와 개인화 평가를 확인하세요.")
        elif total and max(bars)*2>=total and sum(x>0 for x in bars)>1:
            lines.append("제안 · 하루에 처리량이 집중됐습니다. 해당 날짜의 대용량 작업을 확인하세요.")
    return "\n".join(lines)


def add_weekly(result):
    coverage = result.get("coverage",{})
    partial = any(coverage.get(k) for k in ("unavailable","skipped","discontinuities"))
    for period in result.get("reports",[])[2:4]:
        for view in [period["overall"],*period["projects"]]:
            view["weekly"] = weekly(period,view,partial,result.get("checkedAt",""))
    return result


def learning_export(data, personal):
    """Aggregate by allowlisted tasks only. Never serialize project or token values."""
    path = data/"notifications.sqlite3"
    if not path.is_file():
        return {"error":"내보낼 개인화 기록이 없습니다."}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2)) as db:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        result = []
        for task in [*personal["TASKS"],"일반"]:
            def count(table, extra="", args=()):
                if table not in tables:
                    return 0
                return db.execute("SELECT count(*) FROM "+table+" WHERE task=?"+extra,(task,*args)).fetchone()[0]
            votes = [count("personal_votes"," AND vote=?",(v,)) for v in (-1,0,1)]
            usage = {}
            if "personal_use" in tables:
                for model,effort,total,same in db.execute(
                        "SELECT model,effort,count(*),sum(matched=1) FROM personal_use WHERE task=? GROUP BY model,effort",(task,)):
                    if model in personal["MODELS"] and effort in personal["EFFORTS"]:
                        usage[model+" "+effort] = {"count":total,"matched":same}
            blocked = count("personal_excluded")
            if sum(votes) or usage or blocked:
                result.append(dict(task=task,votes=dict(lower=votes[0],ok=votes[1],higher=votes[2]),
                                   usage=usage,excludedProjects=blocked))
        if not result:
            return {"error":"내보낼 개인화 기록이 없습니다."}
        return {"learningJson":json.dumps(dict(schema=1,tasks=result),ensure_ascii=False,indent=2)}


def personal_analysis(db, project, personal):
    """Personal data is kept by project and task, not by calendar week."""
    from collections import Counter
    tasks = [*personal["TASKS"],"일반"]
    rows = []
    for task in tasks:
        votes = [v for v, in db.execute(
            "SELECT vote FROM personal_votes WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 5",
            (project,task)) if v in (-1,0,1)]
        uses = db.execute("SELECT model,effort,matched FROM personal_use WHERE project=? AND task=? "
                          "ORDER BY rowid DESC LIMIT 20",(project,task)).fetchall()
        blocked = "excluded" in personal and personal["excluded"](db,project,task)
        if not (votes or uses or blocked):
            continue
        lines = [task+" · "+("학습 제외" if blocked else "학습 중")]
        if votes:
            direction = personal["feedback"](votes) if "feedback" in personal else int(sum(votes)>=2)-int(sum(votes)<=-2)
            effect = "한 단계 높게" if direction>0 else "한 단계 낮게" if direction<0 else "유지"
            lines.append(f'가볍게 {votes.count(-1)} · 적절 {votes.count(0)} · 높게 {votes.count(1)}')
            lines.append("평가 방향 (성향과 중복 시 제한)  "+effect)
        if uses:
            matches = sum(x[2]==1 for x in uses)
            lines.append(f'추천 일치 {matches}/{len(uses)}건 ({matches/len(uses):.0%})')
            common = Counter((m,e) for m,e,_ in uses if m in personal["MODELS"] and e in personal["EFFORTS"])
            if common:
                (m,e),count = common.most_common(1)[0]
                lines.append(f'최다 사용  {m} {e} · {count}건')
            if len(uses)>=5 and matches*2<len(uses):
                lines.append("반복 불일치 · 현재 요청의 보정 여부는 추천 근거에서 확인하세요.")
        rows.append("\n".join(lines))
    return "\n\n".join(rows) or "아직 저장된 평가와 비교 기록이 없습니다."


def explain(core,home,data,payload):
    sid = payload.get("sid")
    stale = {"error":"추천이 바뀌었습니다. 최신 요청에서 다시 확인하세요."}
    if not sid or "custom_recommendation" not in core:
        return {"error":"추천 상세에는 본체 1.0.0 이상이 필요합니다."}
    current = core["dashboard"](home,data,sid)[1]
    if (not current or current.get("sid")!=sid or not current.get("advice")
            or current.get("adviceStamp")!=payload.get("stamp")
            or current["advice"]!=payload.get("choice")
            or current.get("personalToken")!=payload.get("token")):
        return stale
    archive = core["archive"]
    with closing(archive["readonly"](archive["latest_store"](home,"state"))) as meta:
        row = meta.execute("SELECT cwd FROM threads WHERE id=? AND archived=0",(sid,)).fetchone()
    if not row:
        return stale
    prefs = archive["preferences"](data,row[0],sid)
    if not prefs.get("advice"):
        return stale
    generation,min_sol = prefs["advice"]
    bounds = prefs.get("adviceBounds",(1,int(bool(min_sol)),2,0,2))
    with closing(archive["readonly"](data/"notifications.sqlite3")) as db:
        db.execute("BEGIN")
        rec = db.execute("SELECT level FROM advice_context WHERE session=? AND generation=? AND stamp=?",
                         (sid,generation,current["adviceStamp"])).fetchone()
        if not rec or rec[0] not in core["DIFFICULTY"]:
            return stale
        level = rec[0]
        policy = current["advicePolicy"]
        plan = {"Plus":"plus","Pro":"pro"}.get(policy)
        original = core["recommendation"](plan,level,False)[0]
        styled = core["custom_recommendation"](plan,level,(bounds[0],0,2,0,2))[0]
        bounded = core["custom_recommendation"](plan,level,bounds)[0]
        models,efforts = core["MODELS"],core["RECOMMENDED_EFFORTS"]
        lines = [f'{current["adviceDetail"]} · 난이도 {core["DIFFICULTY"].index(level)+1}/5',
                 f'{policy} 정책 기본  {original}',f'{current["adviceStyle"]} 적용  {styled}',
                 f'허용 범위  {models[bounds[1]]}~{models[bounds[2]]} · {efforts[bounds[3]]}~{efforts[bounds[4]]}',
                 "범위 적용  "+bounded]
        if current.get("adviceOrigin"):
            lines.append("추천 경로  "+current["adviceOrigin"])
        if current.get("adviceRecovered"):
            lines.append("요청 기록에서 추천 복구 · 대화와 요청 ID 일치")
        summary = "개인화가 꺼져 있습니다."
        if current.get("personalEnabled"):
            summary = "이 요청에 연결된 개인화 기록이 없습니다."
        if current.get("personalToken"):
            frozen = db.execute("SELECT project,task,shift,preferred FROM personal_current WHERE sid=? AND token=?",
                                (sid,current["personalToken"])).fetchone()
            if not frozen or frozen[0]!=current.get("projectKey"):
                return stale
            project,task,shift,preferred = frozen
            applied = current.get("personalShift",shift)
            lines.append(f'요청 당시 개인화  {task} · 보정 {applied:+d}')
            if shift!=applied:
                lines.append(f'성향 중복·단계 제한  {shift:+d} → {applied:+d}')
            shift = applied
            if preferred in (0,1,2):
                lines.append("모델 우선 지정  "+models[preferred])
            if (shift or preferred>=0) and bounded==current["advice"]:
                lines.append("허용 범위 안에서 보정 후에도 같은 설정입니다.")
            if current.get("personalCalibration"):
                lines.append(current["personalCalibration"])
            summary = personal_analysis(db,project,core["personal"])
        lines.append("최종 추천  "+current["advice"])
        if current.get("personalEvidence"):
            lines.append("개인화 근거  "+current["personalEvidence"])
        lines.append("신뢰도  "+current.get("adviceConfidence","미확인")+" · 요청 단서와 개인화 근거를 반영한 등급입니다.")
        return {"explanation":"\n".join(lines),"personalAnalysis":summary,
                "beforeChoice":current.get("adviceBaseline") or bounded,"afterChoice":current["advice"]}


def manage(home, dashboard, action, payload):
    data = home / "plugins/data/context-notifier-context-notifier-local"
    if action == "diagnose":
        return diagnostics(data)
    if action == "repair":
        return {"launchState": launch_state(repair=True)}
    if action == "boot":
        if payload.get("first") is True:
            launch_state(first=True)
        values=load(data)
        if values["cleanup"]:
            cleanup_history(data)
        return {"options": values}
    core = runpy.run_path(str(dashboard))
    if action=="portable":
        try:
            return runpy.run_path(str(ROOT/"portable.py"))["transfer"](core,home,data,payload,globals())
        except (ValueError,KeyError,TypeError,RecursionError,sqlite3.Error,OSError):
            return {"error":"자료 형식과 프로젝트를 확인하세요. 가져오기를 완료하지 못했습니다."}
    if action=="learning-export" and "personal" in core:
        return learning_export(data,core["personal"])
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
    if action=="explain":
        return explain(core,home,data,payload)
    if action=="statistics":
        engine = dashboard.parent/"hooks/usage_stats.py"
        # Keep the original five periods available with older core installations.
        report = runpy.run_path(str(engine if engine.is_file() else ROOT/"statistics.py"))["report"]
        return add_weekly(report(core,home,data,payload.get("sid"),automatic=payload.get("automatic") is True))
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
        return dict(result, launchState=launch_state(), supportsAdvice="custom_recommendation" in core, supportsWatch=(dashboard.parent/"hooks/usage_watch.py").is_file(), options=values, optionsRevision=revision(values), supportsOptions=modern,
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
