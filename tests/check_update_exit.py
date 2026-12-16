"""Windows integration test. Isolate the single-instance event and runtime."""
import ctypes
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

root = Path(__file__).resolve().parents[1]/"plugins"
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    os.environ.update(LOCALAPPDATA=tmp, CODEX_HOME=tmp, APPDATA=tmp)
    tray = home/"tray"
    shutil.copytree(root/"context-notifier-tray",tray)
    shutil.copytree(root/"context-notifier",home/"plugins/cache/context-notifier-local/context-notifier/local")
    source = tray/"Tray.cs"
    text = source.read_text(encoding="utf8")
    assert text.count("ContextNotifier.WPF.Open")==1
    source.write_text(text.replace("ContextNotifier.WPF.Open","ContextNotifier.Test."+uuid4().hex),encoding="utf8")
    data = home/"plugins/data/context-notifier-context-notifier-local"
    data.mkdir(parents=True)
    db = sqlite3.connect(data/"archive.sqlite3")
    db.execute("CREATE TABLE options(id,percent,warning,completion,days,widget,motion,automatic)")
    db.execute("INSERT INTO options VALUES(1,90,1,1,30,0,0,0)")
    db.commit()
    db.close()
    run = subprocess.run
    runtime = home/"ContextNotifier/Runtime/ContextNotifier.exe"
    stop = [sys.executable,"-I","-B",str(tray/"updates.py"),"stop"]
    wrong = run(stop+[str(os.getpid())],capture_output=True,timeout=10)
    assert wrong.returncode != 0 and b"not confirmed" in wrong.stderr

    def observe(args,**kwargs):
        if Path(args[0]) != runtime:
            return run(args,**kwargs)
        assert kwargs.pop("check")
        with subprocess.Popen(args,**kwargs) as app:
            try:
                for attempt in range(100):
                    if ready.exists():
                        break
                    time.sleep(.15)
                assert ready.read_text(encoding="utf8") == runpy.run_path(str(tray/"updates.py"))["local"](tray, "context-notifier-tray")
                assert app.poll() is None
                result=run(stop+[str(app.pid)],capture_output=True,timeout=22)
                assert result.returncode==0, result.stderr
                assert app.wait(timeout=5)==0
                print("Cooperative tray exit",app.pid,app.returncode,flush=True)
                return subprocess.CompletedProcess(args,app.returncode)
            finally:
                if app.poll() is None:
                    app.terminate()

    ready = home/"started"
    os.environ["CONTEXT_NOTIFIER_READY"] = str(ready)
    for _ in range(2):
        ready.unlink(missing_ok=True)
        with patch.object(sys,"argv",[str(tray/"tray.pyw"),"--background"]), \
             patch.object(subprocess,"run",observe), \
             patch.object(ctypes.windll.user32,"MessageBoxW",return_value=1) as dialog:
            runpy.run_path(str(tray/"tray.pyw"),run_name="__main__")
            dialog.assert_not_called()
    print("Clean update, restart and no launcher popup passed")
