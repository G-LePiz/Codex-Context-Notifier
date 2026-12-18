"""Private stdio pipe. Only support read-only snapshots, one request at a time."""
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import time
import subprocess


def failure(exc):
    if isinstance(exc, sqlite3.Error):
        return "busy" if (getattr(exc, "sqlite_errorcode", 0) & 255) in (5, 6) else "database"
    if isinstance(exc, PermissionError):
        return "permission"
    if isinstance(exc, FileNotFoundError):
        return "missing"
    if isinstance(exc, (ValueError, TypeError, KeyError, SyntaxError, RecursionError)):
        return "format"
    return "local"


class WindowProbe:
    """One isolated UIA helper per serial reader. Never return a prior response."""
    def __init__(self, script=None, timeout=1.5):
        self.script = script or Path(__file__).with_name("window_selection.py")
        self.timeout = timeout
        self.process = None

    def close(self):
        proc,self.process = self.process,None
        if proc is None:
            return
        try:
            proc.stdin.close()
            proc.wait(timeout=.3)
        except (OSError,subprocess.TimeoutExpired):
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        finally:
            proc.stdout.close()

    def __call__(self):
        from threading import Timer
        if sys.platform!="win32" or os.environ.get("CONTEXT_NOTIFIER_SYNTHETIC")=="1":
            return None
        try:
            if self.process is None or self.process.poll() is not None:
                self.close()
                self.process = subprocess.Popen([sys.executable,"-I","-B","-S",str(self.script)],
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                    env=dict(os.environ,CONTEXT_NOTIFIER_UI_PIPE="1"),creationflags=subprocess.CREATE_NO_WINDOW)
            proc=self.process
            # Only this dedicated child is terminated on timeout. A late line
            # cannot be mistaken for the response to a subsequent selection.
            watchdog=Timer(self.timeout,proc.kill)
            watchdog.start()
            try:
                proc.stdin.write(b"read\n")
                proc.stdin.flush()
                raw=proc.stdout.readline(8193)
            finally:
                watchdog.cancel()
                watchdog.join()
            if len(raw)>8192 or not raw.endswith(b"\n"):
                raise ValueError("invalid UIA response")
            value=json.loads(raw)
            if isinstance(value,dict) and isinstance(value.get("header"),str):
                return {"header":value["header"]}
            return value if isinstance(value,str) else None
        except (OSError,ValueError,subprocess.SubprocessError):
            self.close()
            return None


def read_selection(request, home, sid, probe=None):
    if sid != "@screen":
        return request(home, "snapshot", [sid] if sid else [])
    route = request.__globals__.get("screen_thread")
    if not callable(route):
        return request(home, "snapshot", [sid] if "SCREEN" in request.__globals__ else [])
    # A transient locked/missing Desktop record must not release the input guard.
    # Use the core's validated recent list, never a cached title or an unchecked ID.
    before = route(home)
    resolve = request.__globals__.get("window_session")
    combined = request.__globals__.get("screen_snapshot")
    for attempt in range(3):
        if callable(combined):
            label = probe() if callable(resolve) and probe else None
            if isinstance(label,dict):
                key = resolve(home,label.get("header"))
                active = {"header":key} if request.__globals__.get("HEADER_SELECTION") else key
            else:
                active = resolve(home,label) if label else None
            result, before, stable = combined(home, before, active)
            if stable:
                return result
            continue
        # Legacy cores have no combined selection API.
        if callable(resolve) and probe:
            active = resolve(home,probe())
            if active:
                # Reuse normal account, archive, file and session checks, without
                # touching the user's pin or the order in the hook database.
                direct = request(home,"snapshot",[active])
                chosen = direct.get("current") or {}
                after = route(home)
                if before!=after:
                    before=after
                    result=direct
                    continue
                if chosen.get("sid")==active:
                    chosen.update(screenMatched=True,windowMatched=True,inputPreferred=False)
                    direct["choices"].sort(key=lambda row:row[0]!=active)
                    return direct
        result = request(home, "snapshot", [sid] if before else [])
        after = route(home)
        sample = result.get("current") or {}
        # Check the actual result too. A -> B -> A can happen during one read.
        consistent = not sample.get("screenMatched") or sample.get("sid")==after
        if after==before and consistent:
            return result
        before = after
    # Continuous navigation: never present an unverified chat as the active one.
    return {"current":None,"choices":[],"navigating":True,"pending":result.get("pending",[])}



def serve(dashboard, home):
    probe=WindowProbe()
    try:
        serve_requests(dashboard,home,probe)
    finally:
        probe.close()


def serve_requests(dashboard, home, probe):
    sources = [dashboard, dashboard.parent / "hooks/notify.py",
               dashboard.parent / "hooks/archive_policy.py"]
    manifest = dashboard.with_name("plugin.json")
    sources.append(manifest)

    def signature():
        return [(s.st_mtime_ns, s.st_size, s.st_ino) for s in (p.stat() for p in sources)]

    revision = request = None
    samples = missing = slow = 0
    for line in sys.stdin.buffer:
        try:
            sid = line.strip().decode("ascii")
            current = signature()
            if current != revision:
                probe.close()
                info = json.loads(manifest.read_bytes())
                if (info["name"] != "context-notifier" or
                        tuple(map(int, info["version"].split("-")[0].split("."))) < (0,6,3)):
                    raise ValueError("core version")
                request = runpy.run_path(str(dashboard))["request"]
                revision = current
            if sid!="@screen":
                probe.close()
            start = time.monotonic()
            for attempt in range(2):
                try:
                    result = read_selection(request, home, sid, probe)
                    break
                except sqlite3.OperationalError as exc:
                    if attempt or failure(exc)!="busy" or time.monotonic()-start>1.25:
                        raise
                    time.sleep(.04)
            if sid=="@screen":
                samples += 1
                current_sample = result.get("current") or {}
                missing += int(not current_sample.get("windowVerified",current_sample.get("windowMatched")))
                slow += int(time.monotonic()-start>2)
                result.update(screenSamples=samples,screenFallbacks=missing,screenSlow=slow)
            if signature() != current:
                raise OSError("snapshot revision changed")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
                RecursionError, sqlite3.Error, ImportError, SyntaxError) as exc:
            revision = request = None
            result = {"failure": failure(exc), "error": "로컬 기록이나 설정을 확인할 수 없습니다. 권한과 파일을 확인하세요."}
        print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
