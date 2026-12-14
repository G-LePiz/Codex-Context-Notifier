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


def serve(dashboard, home):
    sources = [dashboard, dashboard.parent / "hooks/notify.py",
               dashboard.parent / "hooks/archive_policy.py"]
    revision = request = None
    for line in sys.stdin.buffer:
        try:
            sid = line.strip().decode("ascii")
            current = []
            for source in sources:
                stat = source.stat()
                current.append((stat.st_mtime_ns, stat.st_size, stat.st_ino))
            if current != revision:
                request = runpy.run_path(str(dashboard))["request"]
                revision = current
            result = request(home, "snapshot", [sid] if sid else [])
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
                RecursionError, sqlite3.Error, ImportError, SyntaxError) as exc:
            result = {"failure": failure(exc), "error": "로컬 기록이나 설정을 확인할 수 없습니다. 권한과 파일을 확인하세요."}
        print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
