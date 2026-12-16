"""Read the selected chat's measured context ratios. No persistent cache."""
from contextlib import closing
from datetime import datetime
from math import ceil
import json
import os
from pathlib import Path
import re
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
            tail = (lines[0] + tail)[:BLOCK]
    if tail:
        yield tail


# Large compaction records can exceed a block. Read just the header.
HEADER = re.compile(rb'^\s*\{\s*"timestamp"\s*:\s*"([^"]+)"\s*,\s*(?:"ordinal"\s*:\s*\d+\s*,\s*)?"type"\s*:\s*"compacted"')
EVENT = re.compile(rb'"payload"\s*:\s*\{\s*"type"\s*:\s*"(token_count|context_compacted|user_message)"')


# Newer Codex builds emit response_item/message rather than event_msg/user_message.
# Match the metadata prefix only. Never parse user content or embedded tool JSON.
USER_ITEM = re.compile(rb'"type"\s*:\s*"response_item"\s*,\s*"payload"\s*:\s*\{\s*"type"\s*:\s*"message"\s*,\s*(?:"id"\s*:\s*(?:"[^"]*"|null)\s*,\s*)?"role"\s*:\s*"user"')


def measurements(stream, now, span):
    for line in records(stream):
        head = line[:256]
        marker = HEADER.match(head)
        part = EVENT.search(head)
        user = b'"response_item"' in head and USER_ITEM.search(head)
        if not user and not marker and not part and b'"token_count"' not in head:
            continue
        try:
            if marker:
                timestamp = marker[1].decode("ascii")
                kind = "compact"
            elif user or (part and part[1] != b"token_count"):
                timestamp = re.match(rb'^\s*\{\s*"timestamp"\s*:\s*"([^"]+)"', head)[1].decode("ascii")
                kind = "user" if user or part[1]==b"user_message" else "compact"
            else:
                if len(line) > BLOCK:
                    continue
                event = json.loads(line)
                payload = event["payload"]
                if event["type"] != "event_msg" or payload["type"] != "token_count":
                    continue
                timestamp = event["timestamp"]
                kind = "sample"
            stamp = datetime.fromisoformat(timestamp)
            if not stamp.tzinfo:
                continue
            ts = stamp.timestamp()
            if ts < now-span:
                break
            if ts > now:
                continue
            if kind != "sample":
                yield ts,kind,None,None
                continue
            info = payload["info"]
            used = info["last_token_usage"]["total_tokens"]
            limit = info["model_context_window"]
            if type(used) is int and type(limit) is int and used >= 0 and limit > 0:
                yield ts,kind,used,limit
        except (ValueError, KeyError, TypeError, OverflowError, OSError, RecursionError):
            continue


def series(stream, now):
    buckets = {}
    for ts,kind,used,limit in measurements(stream, now, DAY):
        if kind == "sample":
            buckets.setdefault(int(ts // 300), [int(ts), min(100, 100 * used / limit)])
    return sorted(buckets.values())


def runway(events, now, limit):
    """Use the latest unbroken segment. Adjacent tool samples are not turns."""
    samples, ends = [], []
    boundary = False
    for ts, kind, used, window in events:
        if ts > now:
            continue
        if now-ts > 3600 or kind == "compact":
            break
        if kind == "user":
            boundary = True
            continue
        if samples and (window != samples[-1][2] or not 0 <= samples[-1][0]-ts <= 900):
            break
        if boundary and samples:
            ends.append(used)
        boundary = False
        samples.append((ts, used, window))
        if len(ends) == 9:
            break
    if not samples:
        return {}
    ts, used, window = samples[0]
    compact = type(limit) is int and 0 < limit <= window
    target = limit if compact else window
    left = max(0, target-used)
    result = dict(budget=target, remaining=left, measured=used, compactTarget=compact,
                  forecastStamp=int(ts), confidence="미확인", intervals=max(0,len(ends)-1))
    if now-ts > 900:
        result.update(confidence="측정 지연")
        return result
    if not left:
        result.update(minutes=0, turns=0, nearLimit=True)
        return result
    elapsed = ts-samples[-1][0]
    growth = used-samples[-1][1]
    if len(samples)>=3 and elapsed>=120 and growth>0:
        result["minutes"] = ceil(left*elapsed/(60*growth))
        result["confidence"] = "낮음"
    changes = [a-b for a,b in zip(ends,ends[1:])]
    if len(changes)>=2 and sum(changes)>0:
        mean = sum(changes)/len(changes)
        spread = sum(abs(d-mean) for d in changes)/(len(changes)*mean)
        level = "낮음"
        if min(changes)>0 and spread<=.6 and len(changes)>=3:
            level = "높음" if len(changes)>=6 and spread<=.25 else "보통"
        if any(a[1]<b[1] for a,b in zip(samples,samples[1:])) or used-ends[0]>3*mean:
            level = "낮음"
        result.update(averageGrowth=max(1,round(mean)), turns=ceil(left/mean), confidence=level)
    result["nearLimit"] = (used*10>=target*9 or result.get("minutes",11)<=10
                           or result.get("turns",4)<=3)
    return result


def handoff_hint(home, sid, module, prediction):
    if not prediction.get("nearLimit") or not module.is_file():
        return False
    try:
        data = home/"plugins/data/context-notifier-context-notifier-local"
        return runpy.run_path(str(module))["suggest"](data,sid)
    except (OSError, sqlite3.Error, KeyError, TypeError, ImportError):
        return False


def read_history(core, home, sid, detailed=False):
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
    if "matches_session" in core:
        if not core["matches_session"](home, path, sid):
            return []
    elif not path.is_relative_to((home / "sessions").resolve()) or not path.name.endswith(sid + ".jsonl"):
        return []
    with path.open("rb") as stream:
        module = Path(core["__file__"]).with_name("insights.py") if detailed else None
        if module and module.is_file():
            now = time.time()
            recent = []
            def tracked():
                for item in measurements(stream, now, 7*DAY):
                    if now-item[0]<=3600:
                        recent.append(item)
                    yield item
            limit = snapshot["current"].get("limit")
            report = runpy.run_path(str(module))["analyze"](tracked(), now, limit)
            prediction = runway(recent,now,limit)
            for key in ("minutes","turns"):
                report.pop(key,None)
            report.update(prediction)
            helper = module.parent/"hooks/handoff.py"
            report["handoffAvailable"] = helper.is_file()
            report["prepareHandoff"] = handoff_hint(home,sid,helper,prediction)
            return report
        return series(stream, time.time())


if __name__ == "__main__":
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        result = read_history(runpy.run_path(sys.argv[1]), home, sys.argv[2], True)
        print(json.dumps(result if isinstance(result,dict) else {"points":result}))
    except (OSError, ValueError, TypeError, sqlite3.Error, AttributeError):
        print(json.dumps({"error": "기록을 읽지 못했습니다."}))
