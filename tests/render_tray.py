"""Windows-only WPF checks with fictional data. Offscreen renders omit DWM shadows."""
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
                         (sid, 1, 1, 0, title, title, str(path), str(home), "test"))
            db.execute("INSERT INTO tray_recent VALUES (?)", (sid,))
            db.execute("INSERT INTO last_compact VALUES (?,?)", (sid, (now-timedelta(hours=3)).isoformat()))
        meta.commit()
        db.commit()
    os.environ["CODEX_HOME"] = str(home)
    runpy.run_path(str(PLUGIN/"tray.pyw"))["run"](ROOT/"tests/TrayChecks.cs", home)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        render(Path(folder))
