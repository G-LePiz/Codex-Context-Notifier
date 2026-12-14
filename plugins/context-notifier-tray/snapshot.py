"""Private stdio pipe. Only support read-only snapshots, one request at a time."""
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys


def serve(dashboard, home):
    sources = [dashboard, dashboard.parent / "hooks/notify.py",
               dashboard.parent / "hooks/archive_policy.py"]
    revision = request = None
    for line in sys.stdin.buffer:
        try:
            sid = line.strip().decode("ascii")
            current = tuple(p.stat().st_mtime_ns for p in sources)
            if current != revision:
                request = runpy.run_path(str(dashboard))["request"]
                revision = current
            result = request(home, "snapshot", [sid] if sid else [])
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, ImportError, SyntaxError):
            result = {"error": "로컬 기록이나 설정을 확인할 수 없습니다. 권한과 파일을 확인하세요."}
        print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
