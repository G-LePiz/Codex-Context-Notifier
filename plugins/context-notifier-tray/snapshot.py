"""Private stdio pipe. Only support read-only snapshots, one request at a time."""
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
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


def window_title():
    # Keep UI Automation out of the long-lived reader. A hung or incompatible
    # provider must not prevent the ordinary local route snapshot.
    if sys.platform!="win32":
        return None
    try:
        result = subprocess.run([sys.executable,"-I","-B","-S",str(Path(__file__).with_name("window_selection.py"))],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            env=dict(os.environ,CONTEXT_NOTIFIER_UI_PIPE="1"),creationflags=subprocess.CREATE_NO_WINDOW,timeout=1.5)
        if result.returncode==0 and len(result.stdout)<=8192:
            return json.loads(result.stdout)
    except (OSError,ValueError,subprocess.TimeoutExpired):
        pass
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
    for attempt in range(3):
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
    sources = [dashboard, dashboard.parent / "hooks/notify.py",
               dashboard.parent / "hooks/archive_policy.py"]
    manifest = dashboard.with_name("plugin.json")
    sources.append(manifest)

    def signature():
        return [(s.st_mtime_ns, s.st_size, s.st_ino) for s in (p.stat() for p in sources)]

    revision = request = None
    for line in sys.stdin.buffer:
        try:
            sid = line.strip().decode("ascii")
            current = signature()
            if current != revision:
                info = json.loads(manifest.read_bytes())
                if (info["name"] != "context-notifier" or
                        tuple(map(int, info["version"].split("-")[0].split("."))) < (0,6,3)):
                    raise ValueError("core version")
                request = runpy.run_path(str(dashboard))["request"]
                revision = current
            result = read_selection(request, home, sid, window_title)
            if signature() != current:
                raise OSError("snapshot revision changed")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
                RecursionError, sqlite3.Error, ImportError, SyntaxError) as exc:
            revision = request = None
            result = {"failure": failure(exc), "error": "로컬 기록이나 설정을 확인할 수 없습니다. 권한과 파일을 확인하세요."}
        print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
