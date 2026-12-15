"""Optional per-chat observations. Only bounded counter samples enter the local store."""
from collections import defaultdict
from datetime import datetime
import json
import os
import stat


def tail(path,limit,first,now):
    if not path or not stat.S_ISREG(os.stat(path).st_mode):
        return
    with open(path,"rb") as stream:
        end = stream.seek(0,os.SEEK_END)
        stream.seek(max(0,end-limit))
        lines = stream.read(limit).split(b"\n")
    for line in lines[1 if end>limit else 0:-1]:
        if b'"token_count"' not in line[:1024]:
            continue
        try:
            record = json.loads(line)
            payload = record["payload"]
            if record["type"]!="event_msg" or payload["type"]!="token_count":
                continue
            stamp = datetime.fromisoformat(record["timestamp"])
            if not stamp.tzinfo or not first<=stamp.timestamp()<=now:
                continue
            info = payload["info"]
            last = info["last_token_usage"]
            counter = info["total_token_usage"]["total_tokens"]
            total = last["total_tokens"]
            inputs,cached = last.get("input_tokens"),last.get("cached_input_tokens")
            if not all(type(v) is int and 0<v<2**63 for v in (counter,total)):
                continue
            if not (type(inputs) is int and type(cached) is int and 0<=cached<=inputs<=total):
                inputs = cached = None
            yield stamp.timestamp(),counter,total,inputs,cached
        except (KeyError,TypeError,ValueError,AttributeError,RecursionError,OverflowError,OSError):
            continue


def signals(rows,now):
    # rows are chronological. Negative keys represent distinct completed compactions.
    reasons = []
    if sum(key<0 and now-stamp<=1800 for stamp,key,*_ in rows)>=3:
        reasons.append("30분 내 압축 3회 이상")
    samples = [row for row in rows if row[1]>0]
    if not samples or now-samples[-1][0]>900:
        return reasons
    hours = defaultdict(int)
    for stamp,_,total,_,_ in samples:
        hours[int((now-stamp)//3600)] += total
    past = [hours[k] for k in sorted(hours) if k>0][:6]
    if len(past)>=3 and hours[0]>=max(100000,2*sum(past)/len(past)):
        reasons.append("최근 1시간 처리량이 이전 활동 시간대 평균의 2배 이상")
    if len(samples)>=20:
        prior,recent = samples[-20:-5],samples[-5:]
        old = sum(r[2] for r in prior)/15
        new = sum(r[2] for r in recent)/5
        if new>=max(10000,2*old):
            reasons.append("기록당 평균이 직전 15건의 2배 이상")
        if all(r[3] for r in prior+recent):
            def ratio(part):
                return sum(r[4] for r in part)/sum(r[3] for r in part)
            if ratio(prior)-ratio(recent)>=.20-1e-10:
                reasons.append("캐시 입력 비율 20%p 이상 하락")
    return reasons


def observe(db,sid,since,now,points,alerts,allow):
    # Called in a dedicated short transaction after ordinary alert delivery.
    db.execute("""CREATE TABLE IF NOT EXISTS usage_samples(
        session TEXT, stamp REAL, counter INTEGER, total INTEGER, inputs INTEGER, cached INTEGER,
        PRIMARY KEY(session,counter))""")
    db.execute("CREATE INDEX IF NOT EXISTS usage_age ON usage_samples(stamp)")
    db.execute("DELETE FROM usage_samples WHERE stamp<?",(max(since,now-604800),))
    db.executemany("INSERT OR IGNORE INTO usage_samples VALUES (?,?,?,?,?,?)",
                   ((sid,*point) for point in points))
    db.execute("""DELETE FROM usage_samples WHERE rowid IN
        (SELECT rowid FROM usage_samples WHERE session=? ORDER BY stamp DESC LIMIT -1 OFFSET 2000)""",(sid,))
    if not allow:
        return
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='alerts' AND type='table'").fetchone():
        for kind,stamp in db.execute("SELECT kind,stamp FROM alerts WHERE session=?",(sid,)):
            if now-datetime.fromisoformat(stamp).timestamp() < (3600 if kind=="anomaly" else 300):
                return
    rows = db.execute("SELECT stamp,counter,total,inputs,cached FROM usage_samples WHERE session=? ORDER BY stamp",(sid,)).fetchall()
    reasons = signals(rows,now)
    if reasons:
        alerts["record"](db,sid,"anomaly",alerts["now"]())
        return "사용량 이상 징후 · 추정 (최근 관측 표본)\n"+" · ".join(reasons)
