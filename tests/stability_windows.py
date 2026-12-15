"""Run from the offline checkout on Windows. Synthetic records only."""
import ctypes as ct
import io, json, math, os, runpy, sqlite3, statistics, subprocess, sys, tempfile, time, uuid, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

def counters(handle=-1):
    h = ct.c_void_p(handle)
    mem = (ct.c_size_t * 10)()
    ops = (ct.c_ulonglong * 6)()
    handles = ct.c_ulong()
    assert ct.windll.psapi.GetProcessMemoryInfo(h, mem, ct.sizeof(mem))
    assert ct.windll.kernel32.GetProcessIoCounters(h, ops)
    assert ct.windll.kernel32.GetProcessHandleCount(h, ct.byref(handles))
    return dict(peakKiB=mem[1]//1024, currentKiB=mem[2]//1024, handles=handles.value,
                reads=ops[0], writes=ops[1], readBytes=ops[3], writeBytes=ops[4])

clock = time.perf_counter
if '--probe' in sys.argv:
    connect = sqlite3.connect
    m = dict(connections=0, statements=0, sqlMs=0)
    class DB(sqlite3.Connection):
        def execute(self,*a,**kw):
            m['statements']+=1
            start=clock()
            try:
                return super().execute(*a,**kw)
            finally:
                m['sqlMs']+=1000*(clock()-start)
    def traced(*a,**kw):
        m['connections']+=1
        return connect(*a,factory=DB,**kw)
    sqlite3.connect=traced
    start=clock()
    try:
        runpy.run_path(sys.argv[2],run_name="__main__")
    finally:
        m.update(ms=1000*(clock()-start),cpuMs=time.process_time()*1000,**counters())
        print(json.dumps(m), file=sys.stderr)
    sys.exit()

def stats(a):
    a=sorted(a)
    return dict(zip(['n','mean','median','p95','p99','max','sum'],
        [len(a)]+[round(v,2) for v in (statistics.mean(a),statistics.median(a),
         a[math.ceil(.95*len(a))-1],a[math.ceil(.99*len(a))-1],max(a),sum(a))]))

def run(tmp,label,root,tr):
    home=tmp/label
    data=home/"plugins/data/context-notifier-context-notifier-local"
    data.mkdir(parents=True)
    core=root/'plugins/context-notifier'
    worker=tr/'plugins/context-notifier-tray/snapshot.py'
    env=dict(os.environ,CODEX_HOME=str(home),LOCALAPPDATA=str(home),APPDATA=str(home),
             PLUGIN_ROOT=str(core),PLUGIN_DATA=str(data))
    cmds=json.loads((core/"hooks/hooks.json").read_bytes())["hooks"]
    sid=str(uuid.uuid4())
    f=home/'sessions'/(sid+'.jsonl')
    f.parent.mkdir()
    db=sqlite3.connect(home/'state_5.sqlite')
    db.execute("CREATE TABLE threads(id,creator_account_id,creator_user_id,archived,name,title,rollout_path,cwd,model)")
    db.execute("INSERT INTO threads VALUES(?,1,2,0,'test','',?,?,'test')",(sid,str(f),str(home)))
    db.commit()
    sample=(json.dumps(dict(type="event_msg",payload=dict(type="token_count",info=dict(
        last_token_usage=dict(total_tokens=100),model_context_window=258400))))+"\n").encode()
    def size(n):
        with f.open('wb') as w:
            w.seek(n*1024**2-1024**2)
            w.write((b'{"a":"'+b'x'*1015+b'"}\n')*1024+sample)
    size(1)
    def once(name='PreToolUse',probe=False):
        event=json.dumps(dict(session_id=sid,transcript_path=str(f),cwd=str(home),
                          trigger="auto",hook_event_name=name,prompt="test")).encode()
        cmd=cmds[name][0]["hooks"][0]["commandWindows"]
        if probe:
            cmd=[sys.executable,'-I','-S','-B',__file__,'--probe',core/'hooks/notify.py']
        start=clock()
        r=subprocess.run(cmd,input=event,capture_output=True,env=env,timeout=10,check=True)
        ms=1000*(clock()-start)
        if name=='PostCompact':
            assert '완료' in json.loads(r.stdout)['systemMessage']
            with f.open('ab') as w:
                w.write(sample)
        return json.loads(r.stderr.splitlines()[-1]) if probe else ms

    if '--paired' in sys.argv:
        once('UserPromptSubmit')
        db.close()
        return once
    if '--reader' in sys.argv:
        once('UserPromptSubmit')
        db.close()
        return reader(core,worker,env,sid,once)
    out={}
    for name in ['UserPromptSubmit','PreToolUse','Stop','PreCompact','PostCompact']:
        print(label,name,flush=True)
        out[name]=stats([once(name) for i in range(50 if name=='PreToolUse' else 12)])
        probes=[once(name,True) for i in range(4)]
        out[name]['probeMean']={k:round(statistics.mean(p[k] for p in probes),3) for k in probes[0]}
    db.close()
    out['dbFiles']=[x.name for x in data.glob('*.sqlite*')]
    for path in data.glob('*.sqlite*'):
        if path.suffix not in ('.sqlite','.sqlite3'): continue
        with sqlite3.connect(path) as lock:
            lock.execute("BEGIN EXCLUSIVE")
            lock.execute("PRAGMA user_version=0")
            out['lock_'+path.name]=[round(once(),2),once(probe=True)]
        lock.close()
    with ThreadPoolExecutor(4) as pool:
        out['burst']=stats(list(pool.map(lambda _:once(),range(16))))
    out['sizes']={}
    for n in [1,10,50,100,300,500,1024]:
        size(n)
        out['sizes'][n]=[round(once(),2),once(probe=True)['readBytes']]
    size(1)
    out.update(reader(core,worker,env,sid,once))
    return out


def reader(core,worker,env,sid,once):
    out={}
    p=subprocess.Popen([sys.executable,'-I','-B',worker,core/'dashboard.py'],env=env,
                       stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    def snap():
        start=clock()
        p.stdin.write((sid+'\n').encode())
        p.stdin.flush()
        r=json.loads(p.stdout.readline())
        assert r['current']['used']==100, list(r)
        return 1000*(clock()-start)
    try:
        out['initial']=snap()
        out['start']=counters(int(p._handle))
        out['tray']=stats([snap() for _ in range(100)])
        with ThreadPoolExecutor(1) as pool:
            task=pool.submit(lambda:stats([once() for _ in range(10)]))
            out['both']=stats([snap() for _ in range(100)])
            out['concurrentHook']=task.result()
        out['end']=counters(int(p._handle))
    finally:
        p.stdin.close()
        p.wait(timeout=5)
    return out

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        if '--reader' in sys.argv:
            data=run(tmp,'final',Path.cwd(),Path.cwd())
            Path('docs/reader.json').write_text(json.dumps(data,indent=2)+'\n')
            print(data['tray'],data['both'])
            sys.exit()
        for ref in ['532192e','03db300','0a5a750']:
            archive=subprocess.check_output(['git','archive','--format=zip',ref,'plugins'])
            zipfile.ZipFile(io.BytesIO(archive)).extractall(tmp/ref)
        if '--paired' in sys.argv:
            calls={k:run(tmp,k,v,v) for k,v in [('baseline',tmp/'0a5a750'),('candidate',Path.cwd())]}
            res={k:[] for k in calls}
            with ThreadPoolExecutor(4) as pool:
                for i in range(40):
                    for k in list(calls)[::1 if i%2 else -1]:
                        start=clock()
                        times=list(pool.map(lambda _:calls[k](), range(4)))
                        res[k].append([round(1000*(clock()-start),2),*map(lambda x:round(x,2),times)])
            for k,batches in res.items():
                print(k,stats([x for batch in batches for x in batch[1:]]),stats([b[0] for b in batches]))
            Path('docs/parallel-v2.json').write_text(json.dumps(res,indent=2)+'\n')
            sys.exit()
        result={}
        for label,root,tr in [('candidate',Path.cwd(),Path.cwd()),('baseline',tmp/'0a5a750',tmp/'0a5a750'),
                              ('incident',tmp/'03db300',tmp/'532192e'),('matched',tmp/'03db300',tmp/'03db300')]:
            result[label]=run(tmp,label,root,tr)
            Path('docs/stability.json').write_text(json.dumps(result,indent=2)+'\n')
