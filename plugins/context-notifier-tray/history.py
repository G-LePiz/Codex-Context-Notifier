"""Read the selected chat's measured context ratios. No persistent cache."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import time

DAY = 86400
BLOCK = 512 * 1024


def records(stream):
    """Walk complete lines backwards without buffering large tool output."""
    end = stream.seek(0, os.SEEK_END)
    tail = None  # discard any unfinished last record
    while end:
        start = max(0, end - BLOCK)
        stream.seek(start)
        lines = stream.read(end - start).split(b"\n")
        end = start
        if len(lines) > 1:
            if tail is not None:
                yield lines[-1] + tail
            yield from reversed(lines[1:-1])
            tail = lines[0]
        elif tail is not None:
            tail = lines[0] + tail if len(tail) + len(lines[0]) <= BLOCK else None
    if tail:
        yield tail


def series(stream, now):
    buckets = {}
    for line in records(stream):
        if b'"token_count"' not in line or len(line) > BLOCK:
            continue
        try:
            event = json.loads(line)
            payload = event["payload"]
            if event["type"] != "event_msg" or payload["type"] != "token_count":
                continue
            stamp = datetime.fromisoformat(event["timestamp"])
            if not stamp.tzinfo:
                continue
            ts = stamp.timestamp()
            if ts < now - DAY:
                break
            info = payload["info"]
            used = info["last_token_usage"]["total_tokens"]
            limit = info["model_context_window"]
            if ts > now or type(used) is not int or type(limit) is not int or used < 0 or limit <= 0:
                continue
            # Newest sample in each five-minute interval, grouped by absolute UTC time.
            buckets.setdefault(int(ts // 300), [int(ts), min(100, 100 * used / limit)])
        except (ValueError, KeyError, TypeError, OverflowError, OSError, RecursionError):
            continue
    return sorted(buckets.values())


def read_history(core, home, sid):
    # Apply the same recent-chat and account checks as the detail panel.
    snapshot = core["request"](home, "snapshot", [sid])
    if (snapshot.get("current") or {}).get("sid") != sid:
        return []
    archive = core["archive"]
    with closing(archive["readonly"](archive["latest_store"](home, "state"))) as db:
        row = db.execute("SELECT rollout_path FROM threads WHERE id=? AND archived=0", (sid,)).fetchone()
    if not row:
        return []
    path = core["local_path"](row[0])
    if not path.is_relative_to((home / "sessions").resolve()) or not path.name.endswith(sid + ".jsonl"):
        return []
    with path.open("rb") as stream:
        return series(stream, time.time())


if __name__ == "__main__":
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        print(json.dumps({"points": read_history(runpy.run_path(sys.argv[1]), home, sys.argv[2])}))
    except (OSError, ValueError, TypeError, sqlite3.Error, AttributeError):
        print(json.dumps({"error": "기록을 읽지 못했습니다."}))
