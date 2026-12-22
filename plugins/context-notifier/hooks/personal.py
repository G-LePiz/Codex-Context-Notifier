"""Local recommendation preferences. No prompts, titles or paths in personal tables."""
import sqlite3
from collections import Counter
from contextlib import closing

MODELS = ("Terra", "Sol", "Astra")
EFFORTS = ("Low", "Medium", "High")
TASKS = {
    "요약·편집": ("edit",),
    "설명": ("simple", "explain"),
    "검증": ("check", "task_check", "verify_result", "wide_test"),
    "개발": ("implement", "delivery", "wide", "changed_files"),
    "오류 해결": ("retry", "failed_runs"),
    "분석": ("risk", "reason"),
}


PATTERN = "personal_pattern(token TEXT PRIMARY KEY,model TEXT,effort TEXT,hits INTEGER,total INTEGER)"


EVIDENCE = "personal_evidence(token TEXT PRIMARY KEY,cap TEXT,reason TEXT)"


MODEL_SIGNAL = "personal_signal(token TEXT PRIMARY KEY)"


def schema(db):
    for spec in (PATTERN, EVIDENCE, MODEL_SIGNAL,
        "personal_excluded(project TEXT, task TEXT, PRIMARY KEY(project,task))",
        "personal_state(id INTEGER PRIMARY KEY, enabled INTEGER)",
        "personal_rules(project TEXT, task TEXT, value INTEGER, PRIMARY KEY(project,task))",
        "personal_current(sid TEXT PRIMARY KEY, token TEXT UNIQUE, project TEXT, task TEXT, shift INTEGER, preferred INTEGER)",
        "personal_votes(token TEXT UNIQUE, project TEXT, task TEXT, vote INTEGER)",
        "personal_use(token TEXT UNIQUE, project TEXT, task TEXT, model TEXT, effort TEXT, matched INTEGER)",
    ):
        db.execute("CREATE TABLE IF NOT EXISTS "+spec)


def enabled(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_state'").fetchone():
        return False
    return bool(db.execute("SELECT 1 FROM personal_state WHERE id=1 AND enabled=1").fetchone())


def rule(db, project, task, default):
    row = db.execute("SELECT value FROM personal_rules WHERE project=? AND task=?", (project, task)).fetchone()
    return row[0] if row else default


def exists(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def excluded(db, project, task):
    return exists(db, "personal_excluded") and bool(db.execute(
        "SELECT 1 FROM personal_excluded WHERE project=? AND task=?", (project,task)).fetchone())


def feedback(votes):
    """Most recent first. Two fresh votes outrank three older ones, never move twice."""
    if len(votes) >= 2 and votes[0] == votes[1]:
        return votes[0]
    if len(votes)>=2 and votes[0]*votes[1] == -1:
        return 0
    score = sum(votes[:5])
    if votes and score * votes[0] < 0:
        return 0
    return int(score >= 2) - int(score <= -2)


def pattern(db, project, task):
    return assessment(db, project, task)[0]


def confidence(base, details):
    cap = details.get("personalConfidenceCap")
    if cap == "낮음" or (cap == "보통" and base == "높음"):
        return cap
    return base


def assessment(db, project, task):
    """A trend can cap intent confidence but never increase it."""
    hold = None, "", ""
    if excluded(db, project, task):
        return hold
    query = """SELECT u.model,u.effort,u.matched,p.model,p.effort
        FROM personal_use u LEFT JOIN personal_pattern p ON p.token=u.token
        WHERE u.project=?"""
    if exists(db, "personal_excluded"):
        query += """ AND NOT EXISTS (SELECT 1 FROM personal_excluded x
                    WHERE x.project=u.project AND x.task=u.task)"""
    limit = " ORDER BY u.rowid DESC LIMIT 20"
    local = db.execute(query+" AND u.task=?"+limit,(project,task)).fetchall()
    if not local:
        return hold
    sparse = len(local) < 5
    rows = db.execute(query+limit,(project,)).fetchall() if sparse else local
    sparse_hold = None, "", f"같은 작업 {len(local)}건 · 사용 이력 보정 보류"
    if sparse and len(rows)<8:
        return sparse_hold
    (model,effort),count = Counter(r[:2] for r in rows).most_common(1)[0]
    if model not in MODELS or effort not in EFFORTS:
        return hold
    # A repeated move to a different effort is stronger than one outlier.
    # Do not keep steering back to an older preference while new evidence accrues.
    if (not sparse and len(rows)>=8 and rows[0][:2]==rows[1][:2]
            and rows[0][:2]!=(model,effort) and any(r[:2]!=rows[0][:2] for r in rows[2:5])
            and rows[0][0] in MODELS and rows[0][1] in EFFORTS):
        return None, "보통", "최근 2건 연속 다른 설정 사용 · 기존 보정 보류"
    minimum = 3
    if sparse:
        # A project trend may fill a small sample, never override contrary task evidence.
        if (effort != "Medium" or count*10 < len(rows)*9 or
                any(r[:2] != (model,effort) for r in local + rows[:3])):
            return sparse_hold
        minimum = 4
        cap, reason = "보통", f"같은 작업 {len(local)}건 · 프로젝트 추세 참고"
    elif (len(rows)>=8 and rows[0][1]=="Medium" and rows[0][0] in MODELS
          and all(r[:2]==rows[0][:2] for r in rows[:5])
          and ((model,effort)!=rows[0][:2] or count*5 < len(rows)*4)):
        # Weight the last five verified choices four times. Require a 60% share of the complete, bounded 20-turn window and real misses.
        recent = rows[0][:2]
        support = sum(r[:2]==recent for r in rows) + 15
        if support*5 < 3*(len(rows)+15):
            return None, "보통", "최근 사용 추세 혼재 · 보정 보류"
        count = 8 if all(r[:2]==recent for r in rows[:8]) else 5
        rows = rows[:count]
        model,effort = recent
        minimum = 4
        cap,reason = "보통", f"최근 같은 작업 {count}건 연속 설정 변경 · 최근 5건 가중치 4배"
    elif count*5 < len(rows)*4:
        return None, "보통", "같은 작업의 사용 설정 분산 · 보정 보류"
    elif sum(r[:2]!=(model,effort) for r in rows[:3])>=2:
        return None, "보통", "최근 3건 중 2건 이상 추세와 불일치 · 보정 보류"
    else:
        cap = "보통" if len(rows)<8 else ""
        reason = f"같은 작업에서 {count}/{len(rows)}건 반복 사용"
    # Keep a learned trend stable when earlier misses age out after successful corrections.
    evidence = sum(r[:2]==(model,effort) and (not r[2] or r[3:]==r[:2]) for r in rows)
    if evidence >= minimum:
        return (model,effort,count,len(rows)), cap, reason
    return hold


def capture(db, sid, project):
    # Called inside the prompt transaction. Keep this turn stable across feedback edits.
    if not enabled(db):
        return
    db.execute("DELETE FROM personal_current WHERE sid=? OR sid NOT IN (SELECT session FROM advice_context)", (sid,))
    db.execute("CREATE TABLE IF NOT EXISTS "+PATTERN)
    db.execute("CREATE TABLE IF NOT EXISTS "+EVIDENCE)
    db.execute("CREATE TABLE IF NOT EXISTS "+MODEL_SIGNAL)
    db.execute("DELETE FROM personal_signal WHERE token NOT IN (SELECT token FROM personal_current)")
    db.execute("DELETE FROM personal_evidence WHERE token NOT IN (SELECT token FROM personal_current)")
    db.execute("""DELETE FROM personal_pattern WHERE token NOT IN (SELECT token FROM personal_current)
        AND token NOT IN (SELECT token FROM personal_use)""")
    if not project:
        return
    intent,level = db.execute("SELECT reason,level FROM advice_context WHERE session=?", (sid,)).fetchone()
    task = next((label for label, codes in TASKS.items() if intent in codes), "일반")
    votes = [row[0] for row in db.execute(
        "SELECT vote FROM personal_votes WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 5", (project, task))]
    score = feedback(votes)
    db.execute("INSERT INTO personal_current VALUES(?,hex(randomblob(16)),?,?,?,?)",
               (sid, project, task, rule(db, project, "", 0) + score,
                rule(db, project, task, -1)))
    if excluded(db, project, task):
        return
    # Preserve deep work, multi-file changes, failures and explicit feedback.
    routine = level in (0,4,1) and intent in (
        "check","verify_result","task_check","general","edit","simple","explain","implement","follow","resume")
    analysis = level == 2 and intent in ("reason","task_check")
    cap = reason = ""
    if 1 in votes and -1 in votes:
        cap = "보통" if score else "낮음"
        reason = "최근 직접 평가 우선 · 사용 이력 보정 보류" if score else "상반된 평가 · 사용 이력 보정 보류"
    elif votes and any(votes):
        cap = "" if score else "보통"
        reason = "직접 평가 우선 · 사용 이력 보정 보류"
    elif routine or analysis:
        target, cap, reason = assessment(db,project,task)
        if target and (not analysis or target[1] == "Medium"):
            db.execute("INSERT INTO personal_pattern SELECT token,?,?,?,? FROM personal_current WHERE sid=?",(*target,sid))
            if (routine and target[2]==target[3] and target[2]>=8 and
                    rule(db,project,"",0)==0 and rule(db,project,task,-1)<0):
                # Do not borrow a model preference from a different task.
                recent = db.execute("""SELECT model,effort,matched FROM personal_use
                    WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 8""",(project,task)).fetchall()
                if len(recent)==8 and all(row[:2]==target[:2] for row in recent):
                    db.execute("INSERT INTO personal_signal SELECT token FROM personal_current WHERE sid=?",(sid,))
        elif target:
            cap, reason = "", "분석 작업의 추론 수준 보호"
    if cap or reason:
        db.execute("INSERT INTO personal_evidence SELECT token,?,? FROM personal_current WHERE sid=?", (cap,reason,sid))


def profile(db, sid, choice, bounds):
    if not enabled(db):
        return choice, dict(personalEnabled=False)
    row = db.execute("SELECT token,project,task,shift,preferred FROM personal_current WHERE sid=?", (sid,)).fetchone()
    if not row:
        return choice, dict(personalEnabled=True)
    token, project, task, shift, preferred = row
    if excluded(db,project,task):
        return choice, dict(personalEnabled=True, personalExcluded=True, personalToken=token,
            personalTask=task, personalShift=0, personalModel=-1, personalBias=0,
            personalNote="이 프로젝트·작업 학습 제외", personalUsage="학습 제외 · 기존 기록 유지",
            personalEvidence="학습과 개인화 보정 중지", personalCalibration="",personalConfidenceCap="",
            personalVotes="학습 제외", personalVote=None)
    style, lo, hi, low, high = bounds
    # Style already moved the difficulty. Do not apply that direction twice.
    shift = max(-1,min(1,shift))
    if shift == style-1:
        shift = 0
    model, effort = choice.split()
    model_index = preferred if preferred >= 0 else MODELS.index(model)+shift
    model = MODELS[max(lo, min(hi, model_index))]
    effort = EFFORTS[max(low, min(high, EFFORTS.index(effort)+shift))]
    vote = db.execute("SELECT vote FROM personal_votes WHERE token=?", (token,)).fetchone()
    votes = [v for v, in db.execute("SELECT vote FROM personal_votes WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 5",
                                   (project, task))]
    usage = db.execute("""SELECT model, effort, matched FROM personal_use
        WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 20""", (project, task)).fetchall()
    summary = "완료된 비교 기록 없음"
    if usage:
        (name, effort_used), count = Counter((m, e) for m, e, _ in usage).most_common(1)[0]
        misses = sum(not item[2] for item in usage)
        summary = f"최근 {len(usage)}건 · 최다 {name} {effort_used} {count}건 · 불일치 {misses}건"
        if misses >= 3 and misses*2 >= len(usage):
            summary += "\n반복 불일치 · 추천 근거에서 보정 여부를 확인하세요."
    calibration = ""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_pattern'").fetchone():
        target = db.execute("SELECT model,effort,hits,total FROM personal_pattern WHERE token=?",(token,)).fetchone()
        if (target and style==1 and target[0] in MODELS and target[1]==effort
                and abs(MODELS.index(target[0])-MODELS.index(model))==1
                and lo<=MODELS.index(target[0])<=hi and exists(db,"personal_signal")
                and db.execute("SELECT 1 FROM personal_signal WHERE token=?",(token,)).fetchone()):
            calibration = f"같은 작업 모델 반복 사용 8/8건 · {model} {effort} → {target[0]} {effort}"
            model = target[0]
        elif target and target[0]==model and target[1] in EFFORTS:
            _,goal,hits,total = target
            index = EFFORTS.index(goal)
            if low<=index<=high and abs(index-EFFORTS.index(effort))==1:
                calibration = f"프로젝트 내 반복 사용 {hits}/{total}건 · {model} {effort} → {model} {goal}"
                effort = goal
    cap = reason = ""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_evidence'").fetchone():
        cap,reason = db.execute("SELECT cap,reason FROM personal_evidence WHERE token=?",(token,)).fetchone() or ("","")
    if reason:
        if cap:
            reason += f" · 신뢰도 상한 {cap}"
        summary += "\n"+reason
    adjusted = model+" "+effort
    note = ""
    if calibration or shift or preferred >= 0:
        note = "기본 "+choice+" → "+adjusted if adjusted != choice else "개인화 적용 · 기본 추천과 동일"
    return adjusted, dict(personalEnabled=True, personalExcluded=False, personalConfidenceCap=cap, personalEvidence=reason, personalCalibration=calibration, personalShift=shift, personalToken=token, personalTask=task, personalNote=note,
                          personalVote=vote[0] if vote else None, personalUsage=summary,
                          personalBias=rule(db, project, "", 0), personalModel=rule(db, project, task, -1),
                          personalVotes=f"최근 평가 {len(votes)}건 · 가볍게 {votes.count(-1)} · 적절 {votes.count(0)} · 높게 {votes.count(1)}")


def record(db, hint):
    token = hint.get("personalToken")
    model, effort = hint.get("requestModel"), hint.get("requestEffort")
    if not token or model not in MODELS or not effort or not enabled(db):
        return
    scope = db.execute("SELECT project,task FROM personal_current WHERE token=?", (token,)).fetchone()
    if not scope or excluded(db,*scope):
        return
    db.execute("""INSERT OR IGNORE INTO personal_use
        SELECT token,project,task,?,?,? FROM personal_current WHERE token=?""",
        (model, effort, hint["advice"] == model+" "+effort, token))
    trim(db, "personal_use", token, 20)


def trim(db, table, token, limit):
    db.execute(f"""DELETE FROM {table} WHERE (project,task)=(SELECT project,task FROM {table} WHERE token=?)
        AND rowid NOT IN (SELECT rowid FROM {table} WHERE (project,task)=
        (SELECT project,task FROM {table} WHERE token=?) ORDER BY rowid DESC LIMIT ?)""",(token,token,limit))


def change(data, payload):
    action, value = payload.get("op"), payload.get("value")
    with closing(sqlite3.connect(data/"notifications.sqlite3", timeout=2)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schema(db)
        if action in ("enable", "disable", "reset"):
            if action == "reset":
                for table in ("personal_rules", "personal_votes", "personal_use", "personal_excluded"):
                    db.execute("DELETE FROM "+table)
            if action != "enable" or not enabled(db):
                db.execute("DELETE FROM personal_current")
                db.execute("DELETE FROM personal_pattern")
                db.execute("DELETE FROM personal_evidence")
                db.execute("DELETE FROM personal_signal")
            db.execute("INSERT OR REPLACE INTO personal_state VALUES(1,?)", (action=="enable",))
            return {"saved":True, "personalEnabled":action=="enable"}
        if not enabled(db):
            return {"error":"먼저 개인화를 켜세요."}
        row = db.execute("SELECT token,project,task FROM personal_current WHERE sid=? AND token=?",
                         (payload.get("sid"),payload.get("token"))).fetchone()
        if not row:
            return {"error":"요청이 변경됐습니다. 최신 추천을 확인하세요."}
        token, project, task = row
        if type(value) is not int or value not in (-1,0,1):
            if action!="model" or type(value) is not int or value!=2:
                raise ValueError("invalid preference")
        if action == "exclude":
            if value not in (0,1):
                raise ValueError("invalid exclusion")
            if value:
                db.execute("INSERT OR IGNORE INTO personal_excluded VALUES(?,?)",(project,task))
            else:
                db.execute("DELETE FROM personal_excluded WHERE project=? AND task=?",(project,task))
        elif excluded(db,project,task):
            return {"error":"이 프로젝트·작업의 학습 제외를 먼저 해제하세요."}
        elif action == "vote":
            db.execute("""INSERT INTO personal_votes VALUES(?,?,?,?)
                ON CONFLICT(token) DO UPDATE SET vote=excluded.vote""",(token,project,task,value))
            trim(db, "personal_votes", token, 5)
        elif action in ("model", "bias"):
            db.execute("INSERT OR REPLACE INTO personal_rules VALUES(?,?,?)",
                       (project,task if action=="model" else "",value))
        else:
            raise ValueError("unknown preference")
        return {"saved":True, "personalEnabled":True}
