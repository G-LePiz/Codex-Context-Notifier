"""Private stdio pipe. Only support read-only snapshots, one request at a time."""
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys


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


def read_selection(request, home, sid):
    if sid != "@screen":
        return request(home, "snapshot", [sid] if sid else [])
    route = request.__globals__.get("screen_thread")
    if not callable(route):
        return request(home, "snapshot", [sid] if "SCREEN" in request.__globals__ else [])
    # A transient locked/missing Desktop record must not release the input guard.
    # Use the core's validated recent list, never a cached title or an unchecked ID.
    before = route(home)
    for attempt in range(3):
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
            result = read_selection(request, home, sid)
            if signature() != current:
                raise OSError("snapshot revision changed")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
                RecursionError, sqlite3.Error, ImportError, SyntaxError) as exc:
            revision = request = None
            result = {"failure": failure(exc), "error": "로컬 기록이나 설정을 확인할 수 없습니다. 권한과 파일을 확인하세요."}
        print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
