"""Windows only. Compare a clean checkout with this tree, using synthetic data."""
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import uuid

roots = [Path(sys.argv[1]).resolve(), Path(__file__).resolve().parents[1]]
cores = [root / "plugins/context-notifier" for root in roots]
commands = [json.loads((p / "hooks/hooks.json").read_bytes())["hooks"] for p in cores]
sid = str(uuid.uuid4())
sample = (json.dumps(dict(type="event_msg", payload=dict(type="token_count", info=dict(
    last_token_usage=dict(total_tokens=100), model_context_window=258400)))) + "\n").encode()


def stats(label, times):
    print(label, "n", len(times), "mean/max ms", round(statistics.mean(times), 2),
          round(max(times), 2), flush=True)


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    data = home / "plugins/data/context-notifier-context-notifier-local"
    data.mkdir(parents=True)
    f = home / "sessions" / (sid + ".jsonl")
    f.parent.mkdir()
    stores = [home / "baseline", data]
    envs = [dict(os.environ, PLUGIN_ROOT=str(core), PLUGIN_DATA=str(store),
                 CODEX_HOME=tmp, CONTEXT_NOTIFIER_DIAGNOSTICS="0") for core, store in zip(cores, stores)]
    db = sqlite3.connect(home / "state_5.sqlite")
    db.execute("CREATE TABLE threads(id,creator_account_id,creator_user_id,archived,"
               "name,title,rollout_path,cwd,model)")
    db.execute("INSERT INTO threads VALUES(?,1,2,0,'test','',?,?,'test')", (sid, str(f), tmp))
    db.commit()
    db.close()
    for size in (0, 32):
        f.write_bytes((b'{"a":"' + b'x' * 1015 + b'"}\n') * (1024 * size) + sample)
        names = ["UserPromptSubmit", "PreToolUse", "Stop", "PreCompact", "PostCompact"]
        times = {n: [[], []] for n in names}
        for i in range(8):
            for name in names:
                event = json.dumps(dict(session_id=sid, transcript_path=str(f), cwd=tmp,
                                        trigger="auto", hook_event_name=name, prompt="test")).encode()
                for k in (i % 2, 1 - i % 2):
                    cmd = commands[k][name][0]["hooks"][0]["commandWindows"]
                    start = time.perf_counter()
                    r = subprocess.run(cmd, shell=True, input=event, capture_output=True,
                                       env=envs[k], timeout=10, check=True)
                    times[name][k].append(1000 * (time.perf_counter() - start))
                    if name == "PostCompact":
                        assert "완료" in json.loads(r.stdout)["systemMessage"]
                if name == "PostCompact":
                    with f.open("ab") as stream:
                        stream.write(sample)
        for name in names:
            for k, measurements in enumerate(times[name]):
                stats((size, name, k), measurements)
    if "--hooks" not in sys.argv:
        worker = roots[1] / "plugins/context-notifier-tray/snapshot.py"
        for k in (0, 1):
            start_worker = time.perf_counter()
            dashboard = cores[k] / "dashboard.py"
            times = []
            if k:
                p = subprocess.Popen([sys.executable, "-I", "-B", worker, dashboard],
                                     env=envs[k], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            for i in range(30):
                start = time.perf_counter()
                if k:
                    if i == 0:
                        start = start_worker
                    p.stdin.write(b"\n")
                    p.stdin.flush()
                    result = p.stdout.readline()
                else:
                    result = subprocess.check_output([sys.executable, "-I", "-B", dashboard,
                                                      "snapshot"], env=envs[k], timeout=10)
                assert json.loads(result)["current"]["used"] == 100
                times.append(1000 * (time.perf_counter() - start))
            if k:
                p.stdin.close()
                p.wait(timeout=5)
            stats(("snapshot", k), times)
