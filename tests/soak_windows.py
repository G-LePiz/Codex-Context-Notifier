"""Windows plugin soak test. Never touches Desktop or any real profile."""
from stability_windows import (Path, ct, counters, stats, ThreadPoolExecutor, clock,
                               sys, json, uuid, sqlite3, os, subprocess, tempfile, time)
from datetime import datetime, timezone
from threading import Timer
import shutil
import hashlib
from contextlib import closing


def awake():
    ticks = ct.c_ulonglong()
    if not ct.windll.kernel32.QueryUnbiasedInterruptTime(ct.byref(ticks)):
        raise OSError("awake clock")
    return ticks.value / 10_000_000


def soak(home, smoke):
    root = Path(__file__).resolve().parents[1]
    report = Path(os.environ.get('NOTIFIER_SOAK_REPORT',root/'docs'/('soak-smoke.json' if smoke else 'soak-windows.json')))
    data = home/'plugins/data/context-notifier-context-notifier-local'
    data.mkdir(parents=True)
    (home/'sessions').mkdir()
    shutil.copytree(root/'plugins',home/'package')
    core = home/'package/context-notifier'
    worker = home/'package/context-notifier-tray/snapshot.py'
    env = dict(os.environ, CONTEXT_NOTIFIER_SYNTHETIC="1", CODEX_HOME=str(home), LOCALAPPDATA=str(home), APPDATA=str(home),
               PLUGIN_DATA=str(data), PLUGIN_ROOT=str(core))
    hooks = json.loads((core/'hooks/hooks.json').read_bytes())['hooks']
    ids = [str(uuid.uuid4()) for _ in range(6)]
    files = [home/'sessions'/(sid+'.jsonl') for sid in ids]
    used = [1000*(i+1) for i in range(6)]
    def sample(i):
        msg = dict(type='event_msg', timestamp=datetime.now(timezone.utc).isoformat(),
                   payload=dict(type='token_count',info=dict(model_context_window=258400,
                                last_token_usage=dict(total_tokens=used[i]))))
        with files[i].open('ab') as f:
            f.write(json.dumps(msg).encode()+b'\n')

    wall = []
    pressure = dict(delayedLaunches=0, minCommitMiB=None, launchFailures=0)
    def headroom():
        # MEMORYSTATUSEX. Avoid starting a burst under system commit pressure.
        memory = (ct.c_ulonglong*8)()
        memory[0]=ct.sizeof(memory)
        if not ct.windll.kernel32.GlobalMemoryStatusEx(ct.byref(memory)):
            raise OSError("memory status")
        return memory[4]//(1024**2)

    def fire(i, name='PreToolUse'):
        event = dict(session_id=ids[i],transcript_path=str(files[i]),cwd=str(home),
                     trigger='auto',prompt='fixture',hook_event_name=name,turn_id=turns[i],model='gpt-6.3-astra')
        deadline=awake()+180
        while True:
            capacity=headroom()
            pressure["minCommitMiB"]=min(capacity,pressure["minCommitMiB"] or capacity)
            if capacity<512 and awake()<deadline:
                pressure["delayedLaunches"]+=1
                time.sleep(3)
                continue
            start = clock()
            try:
                r = subprocess.run(hooks[name][0]['hooks'][0]['commandWindows'],env=env,
                                   input=json.dumps(event).encode(),timeout=12,capture_output=True,check=True)
                break
            except (OSError,subprocess.CalledProcessError) as exc:
                # Only retry OS launch failures. Never retry a failed assertion or timeout.
                if (getattr(exc,"winerror",None) not in (8,1455) and
                        getattr(exc,"returncode",None)!=0xC000012D) or awake()>=deadline:
                    raise
                pressure["launchFailures"]+=1
                time.sleep(3)
        if r.stderr:
            raise RuntimeError("hook stderr")
        if name=='PreToolUse':
            wall.append((clock()-start)*1000)
        return json.loads(r.stdout or b'{}').get('systemMessage','')

    db = sqlite3.connect(home/'state_5.sqlite')
    db.execute("CREATE TABLE threads(id,creator_account_id,creator_user_id,archived,name,title,rollout_path,cwd,model)")
    for i,sid in enumerate(ids):
        files[i].write_bytes((b'{"a":"'+b'x'*1015+b'"}\n')*(8192 if i%2 else 1))
        sample(i)
        db.execute("INSERT INTO threads VALUES(?,1,2,0,'test','',?,?,'test')",(sid,str(files[i]),str(home)))
    db.commit()
    db.close()
    with closing(sqlite3.connect(data/'archive.sqlite3')) as config,config:
        config.executescript("CREATE TABLE model_advice(id,enabled,min_sol,generation); INSERT INTO model_advice VALUES(1,1,0,'fixture')")
    turns = ['']*6
    def recommend(i):
        turns[i] = str(uuid.uuid4())
        with files[i].open("ab") as out:
            out.write(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),type="turn_context",
                payload=dict(turn_id=turns[i],model="gpt-6.3-astra",effort="medium"))).encode()+b"\n")
        sample(i)
        fire(i,"UserPromptSubmit")
        fire(i,"Stop")
    for i in range(6):
        recommend(i)
    p = subprocess.Popen([sys.executable,'-I','-B',worker,core/'dashboard.py'],env=env,
                         stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    meta = dict(startUTC=datetime.now(timezone.utc).isoformat(), state='running', switches=0,
                cycles=0, maxGap=0, samples=[], readerPID=p.pid)
    target = 86400 if '--24h' in sys.argv else 28800
    meta['targetSeconds'] = None if smoke else target
    meta.update(pressure=pressure,profile="synthetic",version=json.loads((core/"plugin.json").read_bytes())["version"],
                package={str(f.relative_to(home/"package").as_posix()):hashlib.sha256(f.read_bytes()).hexdigest()
                         for f in (home/"package").rglob("*") if f.is_file() and "__pycache__" not in f.parts},
                guardChecks=0,recommendations=0)
    started = last = awake()
    elapsed = []
    def save():
        meta.update(awakeSeconds=round(awake()-started,2), reader=stats(elapsed) if elapsed else {},
                    hooks=stats(wall) if wall else {}, lastUTC=datetime.now(timezone.utc).isoformat())
        stage = report.with_suffix('.tmp')
        stage.write_text(json.dumps(meta,indent=2)+'\n',encoding='utf8')
        stage.replace(report)

    routes = home/".codex-global-state.sqlite"
    with sqlite3.connect(routes) as route:
        route.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
    meta["screenChecks"] = 0
    def check_logs():
        with closing(sqlite3.connect(data/"notifications.sqlite3")) as log:
            count = log.execute("SELECT count(*) FROM recommendation_log JOIN recommendation_metrics USING(turn_hash) WHERE version=?",(meta["version"],)).fetchone()[0]
            if count != meta["recommendations"]+6:
                raise RuntimeError(f"recommendation count {count}")
            meta["recommendations"]=count
            latest,stamp=log.execute("SELECT session,stamp FROM tray_input").fetchone()
            if log.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 1").fetchone()!=(latest,):
                raise RuntimeError("wrong input order")
            return ids.index(latest), stamp
    prev = None
    def select(i, protected=None):
        nonlocal prev
        timer = Timer(12,p.kill)
        timer.start()
        try:
            start = clock()
            with route:
                route.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",
                              ("desktop-last-route-v1",json.dumps({"route":"/local/"+ids[i]})))
            p.stdin.write(b"@screen\n")
            p.stdin.flush()
            item = json.loads(p.stdout.readline())['current']
            elapsed.append(1000*(clock()-start))
            if protected is not None:
                if item['sid']!=ids[protected] or item['used']!=used[protected]:
                    raise RuntimeError("input protection")
                meta['guardChecks']+=1
                return
            if item['sid']!=ids[i] or item['used']!=used[i]:
                raise RuntimeError('wrong session or usage')
            if not item.get("screenMatched"):
                raise RuntimeError("screen fallback")
            meta["screenChecks"]+=1
            meta['switches']+=int(prev is not None and prev!=i)
            prev=i
        finally:
            timer.cancel()

    try:
        def guard():
            latest,stamp=check_logs()
            save()
            while time.time()-stamp<29:
                select((latest+1)%6, latest)
                time.sleep(2)
            time.sleep(max(0,30.2-(time.time()-stamp)))
            select(latest)
        guard()
        for n in range(121):
            select(n%6)
        save()
        with ThreadPoolExecutor(4) as pool:
            n=0
            while True:
                now=awake()
                meta['maxGap']=max(meta['maxGap'],round(now-last,2))
                last=now
                i=n%6
                if n%60==0:
                    if n:
                        list(pool.map(recommend,range(6)))
                        guard()
                    used[i]=241000
                    sample(i)
                    if sum(bool(x) for x in pool.map(fire,[i]*4))!=1:
                        raise RuntimeError('warning count')
                    select(i)
                    fire(i,'PreCompact')
                    if '완료' not in fire(i,'PostCompact'):
                        raise RuntimeError('completion')
                    used[i]=1000*(i+1)
                    sample(i)
                    fire(i,'Stop')
                    meta['cycles']+=1
                used[i]+=1
                sample(i)
                if n%4==0:
                    jobs=[pool.submit(fire,(i+j)%6) for j in range(4)]
                    select((i+1)%6)
                    for job in jobs:
                        job.result()
                select(i)
                if n%20==0:
                    meta['samples'].append(dict(t=round(now-started),**counters(int(p._handle))))
                if n%4==0:
                    save()
                n+=1
                if (smoke and n>=6) or now-started>=target:
                    break
                if not smoke:
                    time.sleep(max(0,15-(awake()-now)))
        with closing(sqlite3.connect(data/"notifications.sqlite3")) as final:
            if final.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
                raise RuntimeError("integrity")
            meta["integrity"]="ok"
        meta['end']=counters(int(p._handle))
        p.stdin.close()
        if p.wait(timeout=10)!=0:
            raise RuntimeError('worker exit')
        meta['state']='complete'
    except BaseException as exc:
        meta.update(state='failed',error=type(exc).__name__)
        raise
    finally:
        route.close()
        if p.poll() is None:
            p.kill()
            p.wait()
        save()
        print(meta['state'],meta['switches'],meta['awakeSeconds'],flush=True)


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        soak(Path(tmp),'--smoke' in sys.argv)
