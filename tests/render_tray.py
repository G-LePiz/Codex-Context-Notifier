"""Windows-only WPF checks with fictional data. Offscreen renders omit DWM shadows."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/context-notifier-tray"


def render(home):
    data = home / "plugins/data/context-notifier-context-notifier-local"
    data.mkdir(parents=True)
    sessions = home / "sessions"
    sessions.mkdir()
    now = datetime.now(timezone.utc)
    with closing(sqlite3.connect(home / "state_1.sqlite")) as meta, \
            closing(sqlite3.connect(data / "notifications.sqlite3")) as db:
        meta.execute("CREATE TABLE threads(id,creator_account_id,creator_user_id,archived,name,title,rollout_path,cwd,model)")
        db.execute("CREATE TABLE tray_recent(session TEXT UNIQUE)")
        db.execute("CREATE TABLE cycles(session, warned, offset)")
        db.execute("CREATE TABLE last_compact(session, stamp)")
        for idx, title in enumerate(["로그인 화면 개선", "주간 리포트 자동화"]):
            sid = "00000000-0000-4000-8000-000000b42e1" + str(idx)
            path = sessions / (sid + ".jsonl")
            used = [21987, 151164][idx]
            info = dict(model_context_window=258400, last_token_usage=dict(total_tokens=used,
                        input_tokens=used-684, output_tokens=684, cached_input_tokens=used-2048,
                        reasoning_output_tokens=126))
            path.write_text(json.dumps(dict(type="event_msg", timestamp=(now-timedelta(minutes=2)).isoformat(),
                                            payload=dict(type="token_count",info=info)))+"\n")
            if idx == 1:
                with path.open("w", encoding="utf8") as stream:
                    for n in range(97):
                        amount = used if n==96 else 27000 + (n*1970 if n<80 else 2000*(n-80)+72000)
                        moment = now-timedelta(minutes=2+14*(96-n))
                        if n==80:
                            stream.write(json.dumps(dict(timestamp=(moment-timedelta(minutes=2)).isoformat(),
                                type="compacted",payload={}))+"\n")
                        if n>90:
                            stream.write(json.dumps(dict(timestamp=(moment-timedelta(minutes=1)).isoformat(),
                                type="event_msg",payload=dict(type="user_message")))+"\n")
                        info["last_token_usage"]["total_tokens"]=amount
                        json.dump(dict(type="event_msg",timestamp=(now-timedelta(minutes=2+14*(96-n))).isoformat(),
                                       payload=dict(type="token_count",info=info)),stream)
                        stream.write("\n")
            meta.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)",
                         (sid, 1, 1, 0, title, title, str(path), str(home/"라임 스튜디오"), "test"))
            db.execute("INSERT INTO tray_recent VALUES (?)", (sid,))
            db.execute("INSERT INTO last_compact VALUES (?,?)", (sid, (now-timedelta(hours=3)).isoformat()))
        for field in ("created_at","updated_at","recency_at","is_pinned","attached_thread_parent_id"):
            meta.execute("ALTER TABLE threads ADD COLUMN "+field)
        meta.execute("UPDATE threads SET created_at=?,updated_at=?,recency_at=?,is_pinned=0",
                     (int(now.timestamp()),)*3)
        meta.execute("CREATE TABLE thread_spawn_edges(parent_thread_id,child_thread_id)")
        for i,title in enumerate(["재고 조회 조건 검토","월간 통계 화면 개선","기존 API 호환성 점검","고정 채팅","계정 외부"]):
            stamp=int(now.timestamp())-(38+i*7)*86400
            meta.execute("""INSERT INTO threads(id,creator_account_id,creator_user_id,archived,title,
                created_at,updated_at,recency_at,is_pinned) VALUES(?,?,?,?,?,?,?,?,?)""",
                ("00000000-0000-4000-8000-000000ba001"+str(i),2 if i==4 else 1,1,0,title,stamp,stamp,stamp,int(i==3)))
        with closing(sqlite3.connect(data/"handoff.sqlite3")) as notes, notes:
            notes.execute("CREATE TABLE notes(session TEXT,stamp TEXT,body TEXT)")
            notes.execute("INSERT INTO notes VALUES(?,?,?)",("00000000-0000-4000-8000-000000b42e10",
                now.isoformat(timespec="seconds"),"목적 · 로그인 화면 개선\n완료 · 입력값 검증과 오류 문구 정리\n다음 작업 · 모바일 화면에서 동작 확인"))
        db.execute("CREATE TABLE recommendation_log(turn_hash TEXT PRIMARY KEY,stamp INTEGER,choice TEXT)")
        db.execute("CREATE TABLE recommendation_metrics(turn_hash TEXT PRIMARY KEY,version,baseline,task)")
        # Archived fixture threads exercise statistics without changing recent project lists.
        for i,label in enumerate(["라임 스튜디오","예약 서비스","고객 포털","리포트 자동화","사내 도구"]):
            key="00000000-0000-4000-8000-000000ba005"+str(i)
            path=sessions/(key+".jsonl")
            total=0
            with path.open("w",encoding="utf8") as stream:
                for day in range(15,-1,-1):
                    amount=[94230,138900,57220,103040,182411,88650,52718][day%7]*(5-i)
                    if day>=7:
                        amount=amount*4//5
                    elif i==0:
                        amount=amount*2
                    total+=amount
                    turn = str(day)
                    model = ["astra","sol","terra"][i%3]
                    effort = ["high","medium","low"][i%3]
                    instant = (now-timedelta(days=day)).isoformat()
                    stream.write(json.dumps(dict(type="turn_context", timestamp=instant,
                        payload=dict(turn_id=turn,model="gpt-6.3-"+model,effort=effort)))+"\n")
                    choice = model.title()+" "+("Medium" if i==0 and day%2 else effort.title())
                    db.execute("INSERT INTO recommendation_log VALUES(?,?,?)",
                        (hashlib.sha256((key+"\0"+turn).encode()).hexdigest(),int(now.timestamp()),choice))
                    db.execute("INSERT INTO recommendation_metrics VALUES(?,?,?,?)",
                        (hashlib.sha256((key+"\0"+turn).encode()).hexdigest(),
                         "1.2.11" if day>=3 else "1.2.12",model.title()+" Medium","검증"))
                    last=dict(total_tokens=amount,input_tokens=amount-1500,output_tokens=1500,
                              cached_input_tokens=amount-28000,reasoning_output_tokens=400)
                    info=dict(total_token_usage=dict(total_tokens=total),last_token_usage=last)
                    stream.write(json.dumps(dict(type="event_msg",timestamp=(now-timedelta(days=day)).isoformat(),
                                            payload=dict(type="token_count",info=info)))+"\n")
            meta.execute("""INSERT INTO threads(id,creator_account_id,creator_user_id,archived,rollout_path,cwd,
                created_at,updated_at,recency_at,is_pinned) VALUES(?,1,1,1,?,?,?,?,?,0)""",
                (key,str(path),str(home/label),int(now.timestamp())-16*86400,int(now.timestamp()),int(now.timestamp())))
            meta.execute("UPDATE threads SET title=? WHERE id=?",(label+" 개선",key))
        meta.commit()
        db.commit()
    with closing(sqlite3.connect(home/".codex-global-state.sqlite")) as view, view:
        view.execute("CREATE TABLE settings(key,value)")
        view.execute("INSERT INTO settings VALUES('desktop-last-route-v1',?)",
                     (json.dumps({"route":"/local/00000000-0000-4000-8000-000000b42e11"}),))
    os.environ["CODEX_HOME"] = str(home)
    # Fictional profile has a fixture route and no corresponding desktop window.
    os.environ["CONTEXT_NOTIFIER_SYNTHETIC"] = "1"
    runpy.run_path(str(PLUGIN/"tray.pyw"))["run"](ROOT/"tests/TrayChecks.cs", home)
    if os.environ.get("REPORT_CAPTURES"):
        for name in ("widget-expanded.png","dashboard.png","compact.png","search.png","launch.png","weekly.png","explain.png","analysis.png","diagnostics.png","routing.png","preferences.png","model-comparison.png","statistics.png","statistics-project.png","updates.png","comparison.png","advice.png","settings.png"):
            (Path(os.environ["REPORT_CAPTURES"])/name).write_bytes((home/name).read_bytes())
    if os.environ.get("CHAT_CAPTURES"):
        for name in ("archive.png","excluded.png","handoff.png","project.png","project-detail.png","settings.png","policies.png","rules.png","updates.png","dark.png","light.png"):
            (Path(os.environ["CHAT_CAPTURES"])/name).write_bytes((home/name).read_bytes())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        render(Path(folder))
