"""Codex chat notifications. Hook stdout contains only supported UI messages."""

import json
import os
import runpy
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from functools import lru_cache


LOOKBACK_BYTES = 512 * 1024
# Existing databases store 0 immediately after compaction and 1 after a warning.
WAIT_FOR_LOW = 0
WARNED = 1
ARMED_AFTER_LOW = 2
EARLY_SENT = 3
STARTING = "이 대화의 자동 압축이 곧 시작됩니다."
COMPLETED = "이전 대화의 컨텍스트 압축이 완료됐습니다."


def wants_status(event):
    prompt = event.get("prompt")
    return (event.get("hook_event_name") == "UserPromptSubmit" and isinstance(prompt, str)
            and prompt.strip() in {"토큰 현황", "컨텍스트 상세"})


def status_reply(used=None, threshold=None, limit=None):
    usage = f"{used:,}토큰" if used is not None else "최근 측정값 없음"
    warning = f"{threshold:,}토큰" if threshold is not None else "추정할 수 없음"
    estimate = f"{limit:,}토큰" if limit is not None else "추정할 수 없음"
    text = (f"현재 채팅의 최근 요청 사용량: {usage}. 사전 알림 경고선: {warning}. "
            f"예상 자동 압축 기준: {estimate}.")
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                   "additionalContext": "컨텍스트 알림 조회 결과를 사용자에게 그대로 알려주세요. " + text}}


def positive(value):
    return type(value) is int and value > 0


def local_time(value):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is not None:
            return stamp.astimezone().isoformat(sep=" ", timespec="seconds")
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    return "기록 없음"


def detail_reply(sample=None, threshold=None, limit=None, compacted=None):
    used, window, usage, timestamp = sample or (None, None, {}, None)

    def tokens(value):
        return f"{value:,}토큰" if type(value) is int and value >= 0 else "확인 불가"

    def remaining(target):
        if used is None or not positive(target):
            return "확인 불가"
        return tokens(max(0, target - used))

    lines = [
        "아래 컨텍스트 상세를 실측·계산·추정 구분과 수치, 사용률 막대를 유지해 한국어 표로 보여주세요.",
        "컨텍스트 상세 · 조회 직전 최근 요청 기준 (실시간 잔량 아님)",
        "실측 · Codex 기록",
        "측정 시각: " + local_time(timestamp),
        "최근 요청 합계: " + (tokens(used) if used is not None else "최근 측정값 없음"),
        "입력: " + tokens(usage.get("input_tokens")),
        "캐시 입력: " + tokens(usage.get("cached_input_tokens")),
        "출력: " + tokens(usage.get("output_tokens")),
        "추론 출력: " + tokens(usage.get("reasoning_output_tokens")),
        "캐시 입력과 추론 출력은 별도 참고값이며 합계에 다시 더하지 않습니다.",
        "기록된 컨텍스트 크기: " + tokens(window if positive(window) else None),
        "최근 압축 완료 기록: " + local_time(compacted),
        "계산 · 최근 요청 기준",
    ]
    if used is not None and positive(window):
        ratio = used / window
        filled = min(10, round(ratio * 10))
        lines.append(f"사용률: {'■' * filled}{'□' * (10 - filled)} {ratio:.1%}")
    else:
        lines.append("사용률: 확인 불가")
    lines.extend([
        "컨텍스트 여유: " + remaining(window),
        "추정 · 모델 정보와 로컬 설정 기준",
        "사전 알림 경고선: " + tokens(threshold),
        "예상 자동 압축 기준: " + tokens(limit),
        "예상 압축까지 남은 양: " + remaining(limit),
        "메시지·시스템·MCP·스킬별 토큰: 확인 불가 (항목별 기록 없음)",
    ])
    if used is None:
        lines.append("한 번 더 대화한 뒤 다시 조회하세요.")
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                   "additionalContext": "\n".join(lines)}}


def recent_samples(path, after, limit_bytes=LOOKBACK_BYTES):
    """Read only complete records in a bounded tail of this chat's rollout."""
    if not path:
        return None
    with open(path, "rb") as stream:
        end = stream.seek(0, os.SEEK_END)
        start = max(after if after <= end else 0, end - limit_bytes, 0)
        # Include the delimiter before the range so whole lines at 'after' survive.
        stream.seek(max(0, start - 1))
        data = stream.read(limit_bytes + 1)
    if start:
        _, _, data = data.partition(b"\n")
    for line in reversed(data.split(b"\n")[:-1]):
        if not any(marker in line for marker in (b'"token_count"', b'"compacted"', b'"context_compacted"')):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        # If the transcript was unavailable on completion, only accept newer timestamps.
        if after < 0:
            try:
                timestamp = datetime.fromisoformat(record["timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            if timestamp.tzinfo is None or timestamp.timestamp() * 1000000 <= -after:
                continue
        payload = record.get("payload")
        if record.get("type") == "compacted":
            break
        if record.get("type") != "event_msg" or not isinstance(payload, dict):
            continue
        if payload.get("type") == "context_compacted":
            break
        if payload.get("type") == "token_count":
            info = payload.get("info")
            if not isinstance(info, dict):
                continue
            usage = info.get("last_token_usage")
            if isinstance(usage, dict) and positive(usage.get("total_tokens")):
                yield usage["total_tokens"], info.get("model_context_window"), usage, record.get("timestamp")
    return None


def screen_thread(home):
    """Last desktop route is optional, internal state. Never guess between scopes."""
    from contextlib import closing
    from uuid import UUID
    try:
        path = home / ".codex-global-state.sqlite"
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.025)) as db:
            rows = db.execute("SELECT value FROM settings WHERE key='desktop-last-route-v1' LIMIT 2").fetchall()
        if len(rows) != 1 or not isinstance(rows[0][0], str) or len(rows[0][0]) > 16384:
            return None
        route = json.loads(rows[0][0]).get("route")
        if isinstance(route, str) and route.startswith("/local/"):
            sid = route[7:]
            if len(sid) == 36 and str(UUID(sid)) == sid:
                return sid
    except (sqlite3.Error, ValueError, AttributeError, OSError, RecursionError):
        pass
    return None


def file_revision(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, int(time.monotonic()//30)


@lru_cache(maxsize=24)
def limit_settings(path, revision):
    # The persistent tray worker must not retain arbitrary settings or credentials.
    import tomllib
    with path.open("rb") as stream:
        values = tomllib.load(stream)
    keys = ("model_context_window", "model_auto_compact_token_limit",
            "model_auto_compact_token_limit_scope", "model_post_turn_compact_threshold_percent")
    return {k: values[k] for k in keys if k in values and isinstance(values[k], (str,int,float))}


@lru_cache(maxsize=12)
def limit_model(path, model, revision):
    with path.open(encoding="utf-8") as stream:
        models = json.load(stream).get("models", [])
    entry = next((v for v in models if v.get("slug")==model), None)
    if not entry:
        return {}
    return {k:entry[k] for k in ("slug", "effective_context_window_percent", "context_window",
        "max_context_window", "auto_compact_token_limit") if k in entry}


def local_settings(home, cwd):
    files = [home / "config.toml"]
    chain = [cwd, *cwd.parents]
    for index, directory in enumerate(chain):
        if (directory / ".git").exists():
            files.extend(p / ".codex" / "config.toml" for p in reversed(chain[:index + 1]))
            break
    else:
        files.append(cwd / ".codex" / "config.toml")
    settings = {}
    for path in dict.fromkeys(files):
        if path.is_file():
            settings.update(limit_settings(path, file_revision(path)))
    return settings


def estimate_limit(home, cwd, model, usable):
    settings = local_settings(home, cwd)
    if settings.get("model_auto_compact_token_limit_scope", "total") != "total":
        return None  # The transcript does not expose the carried prefix size.
    metadata = {}
    for filename in ("models_cache.codex_work_desktop.json", "models_cache.json"):
        cache = home / filename
        if cache.is_file():
            metadata = limit_model(cache, model, file_revision(cache))
            if metadata:
                break
    percent = metadata.get("effective_context_window_percent", 95)
    if not positive(percent) or percent > 100:
        return None
    if positive(usable):
        window = usable * 100 // percent
    else:
        window = settings.get("model_context_window") or metadata.get("context_window")
        maximum = metadata.get("max_context_window")
        if positive(window) and positive(maximum):
            window = min(window, maximum)
        usable = window * percent // 100 if positive(window) else None
    limits = []
    if positive(window):
        limits.extend((window * 9 // 10, usable))
    configured = settings.get("model_auto_compact_token_limit", metadata.get("auto_compact_token_limit"))
    if positive(configured):
        limits.append(configured)
    turn_percent = settings.get("model_post_turn_compact_threshold_percent")
    if positive(turn_percent) and turn_percent <= 100 and positive(usable):
        limits.append(usable * turn_percent // 100)
    return min(limits) if limits else None


def issue(delivery, stage, exc):
    if delivery is not None:
        delivery.setdefault("problem", (stage, getattr(exc, "sqlite_errorname", type(exc).__name__)))


def smart_notice(sample, samples, limit, now):
    """Only consume the bounded tail already opened for the regular warning."""
    latest, window, _, stamp = sample
    if not positive(window) or latest >= limit:
        return None
    try:
        end = datetime.fromisoformat(stamp)
        if not end.tzinfo or not 0 <= now-end.timestamp() <= 90:
            return None
        elapsed = count = 0
        for used, size, _, raw in samples:
            if size != window:
                break
            earlier = datetime.fromisoformat(raw)
            seconds = (end-earlier).total_seconds()
            if seconds < elapsed or seconds > 300:
                break
            if seconds == elapsed:
                continue
            elapsed, start = seconds, used
            count += 1
        if count < 2 or elapsed < 120:
            return None
        delta = latest-start
        if delta < window*.05 or (limit-latest)*elapsed > delta*600:
            return None
        from math import ceil
        minutes = ceil((limit-latest)*elapsed/(60*delta))
        return (f"사용량 빠른 증가 · 최근 {int(elapsed//60)}분 {int(elapsed%60)}초 동안 {delta:,}토큰 증가. "
                f"현재 속도라면 압축까지 약 {minutes}분으로 추정합니다.")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def save_advice(db, advisor, event, parsed, prefs, policy, stamp=None, *, tray=False):
    session = event["session_id"]
    advisor(db,session,parsed,event.get("model"),prefs["advice"][0],stamp)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_state'").fetchone():
        keys = policy["scope_keys"](event.get("cwd"),session)
        personal = runpy.run_path(str(Path(__file__).with_name("personal.py")))
        personal["capture"](db,session,keys[1] if len(keys)==3 else None)
    db.execute("""CREATE TABLE IF NOT EXISTS advice_turn(
        session TEXT PRIMARY KEY,turn TEXT,recovered INTEGER)""")
    db.execute("INSERT OR REPLACE INTO advice_turn VALUES(?,?,?)",
               (session,event.get("turn_id"),int(stamp is not None)))
    db.execute("DELETE FROM advice_turn WHERE session NOT IN (SELECT session FROM advice_context)")
    # Keep the legacy marker readable on rollback. No new raw identifiers.
    if stamp is not None and event.get("turn_id"):
        import hashlib
        key = hashlib.sha256((session+"\0"+event["turn_id"]).encode()).hexdigest()
        origin = "tray" if tray else ("stop" if event.get("hook_event_name")=="Stop" else "tool")
        db.execute("CREATE TABLE IF NOT EXISTS recovered_turns(turn_hash TEXT PRIMARY KEY,origin TEXT,stamp INTEGER)")
        db.execute("INSERT OR IGNORE INTO recovered_turns VALUES(?,?,?)",(key,origin,stamp))
        db.execute("DELETE FROM recovered_turns WHERE stamp<?",(int(time.time())-31*86400,))


def recover_advice(db, home, event, prefs, policy, *, tray=False):
    """Repair only a verified active turn. Never move the foreground or replay commands."""
    sid,turn = event["session_id"],event.get("turn_id")
    if not isinstance(turn,str) or not turn or not event.get("cwd"):
        return
    # The last 32 foreground submissions are not an authorization list.
    # A missing Submit may be the first event in a locally verified session.
    def marker():
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='advice_turn'").fetchone():
            return db.execute("SELECT turn FROM advice_turn WHERE session=?",(sid,)).fetchone()
    previous = marker()
    if previous == (turn,):
        return
    dash = runpy.run_path(str(Path(__file__).resolve().parents[1]/"dashboard.py"))
    path = dash["local_path"](event["transcript_path"])
    if not dash["matches_session"](home,path,sid):
        return
    with path.open("rb") as stream:
        header = json.loads(stream.readline(1024*1024))
    if header.get("type")!="session_meta" or header["payload"]["id"]!=sid:
        return
    # The tray already verified the turn using the bounded extended window.
    # Keep its reconstruction consistent after a large tool response.
    lines = dash["request_records"](path, extended=tray or event.get("hook_event_name")=="Stop")
    message = None
    for line in reversed(lines):
        if not any(k in line[:320] for k in (b'"turn_context"',b'"task_started"',b'"UserMessage"')):
            continue
        record = json.loads(line)
        payload = record["payload"]
        if record["type"]=="turn_context":
            if payload.get("turn_id")!=turn or not message:
                return
            model = payload.get("model")
            break
        if record["type"]!="event_msg":
            continue
        if payload.get("type")=="task_started":
            return
        if payload.get("type")=="item_completed" and payload.get("item",{}).get("type")=="UserMessage":
            if message or payload.get("thread_id")!=sid or payload.get("turn_id")!=turn:
                return
            sent = datetime.fromisoformat(record["timestamp"])
            if not sent.tzinfo or not -2<=time.time()-sent.timestamp()<=21600:
                return
            stamp = int(sent.timestamp())
            message = "\n".join(c["text"] for c in payload["item"]["content"] if c.get("type")=="text").strip()
    else:
        return
    if not model:
        return
    module = runpy.run_path(str(Path(__file__).with_name("advice.py")))
    parsed = module["parse"](message,home,path,sid)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if marker() != previous:  # A real Submit or a concurrent repair won the race.
            return
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='advice_context'").fetchone():
            old = db.execute("SELECT stamp FROM advice_context WHERE session=?",(sid,)).fetchone()
            # Preserve the conservative timestamp guard for uncorrelated legacy rows.
            if old and (old[0]>stamp or (old[0]>=stamp-2 and not (previous and previous[0]))):
                return
        save_advice(db,module["remember"],dict(event,model=model),parsed,prefs,policy,stamp,tray=tray)


def handle(event, data_dir, home, delivery=None):
    name = event.get("hook_event_name")
    session = event.get("session_id")
    if not isinstance(session, str) or not session or event.get("agent_id") not in (None, session):
        return
    if name not in {"UserPromptSubmit", "PreToolUse", "Stop", "PreCompact", "PostCompact"}:
        return
    if name == "PreCompact" and event.get("trigger") != "auto":
        return
    path = event.get("transcript_path")
    # Inherit the plugin directory ACL on Windows, including the local Codex runtime identity.
    input_stamp = time.time() if name=="UserPromptSubmit" else None
    data_dir.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
    queue = data_dir / "recovery.sqlite3"
    command = str(event.get("prompt", "")).strip() if name == "UserPromptSubmit" else ""
    policy = runpy.run_path(str(Path(__file__).with_name("archive_policy.py")))
    prefs = policy["preferences"](data_dir, event.get("cwd"), session)
    advisor = None
    if name == "UserPromptSubmit" and prefs.get("advice"):
        try:
            module = runpy.run_path(str(Path(__file__).with_name("advice.py")))
            parsed = module["parse"](command, home, path, session)
            advisor = module["remember"]
        except (OSError, ImportError, SyntaxError, KeyError, ValueError) as exc:
            issue(delivery,"advice",exc)
    if delivery is not None:
        delivery["policy"] = policy
        delivery["completion"] = prefs["completion"]
    alerts = runpy.run_path(str(Path(__file__).with_name("alerts.py")))
    main = data_dir / "notifications.sqlite3"
    if name == "PostCompact":
        try:
            fresh = alerts["enqueue"](queue, session, path, event.get("trigger"), prefs["completion"])
        except (OSError, sqlite3.Error) as exc:
            issue(delivery, "recovery", exc)
            # If the recovery store itself is unavailable, keep the main store usable.
            queue = main
            fresh = alerts["enqueue"](queue, session, path, event.get("trigger"), prefs["completion"])
        if delivery is not None:
            delivery["fresh"] = fresh
    db = sqlite3.connect(main, timeout=.08 if name=="PreToolUse" else 1)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS cycles (session TEXT PRIMARY KEY, warned INTEGER, offset INTEGER)")
        try:
            alerts["recover"](db, queue, session, WAIT_FOR_LOW, .04 if name=="PreToolUse" else .5)
        except (sqlite3.DatabaseError, OSError) as exc:
            issue(delivery, "store" if getattr(exc, "sqlite_errorname", "") == "SQLITE_BUSY" else "recovery", exc)
            # A damaged auxiliary journal must not disable every future hook.
            if name == "PostCompact" or getattr(exc, "sqlite_errorcode", None) not in (
                sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CANTOPEN
            ):
                raise
        if name in ("PreToolUse","Stop") and prefs.get("advice") and path:
            try:
                recover_advice(db,home,event,prefs,policy)
            except (OSError,ValueError,TypeError,AttributeError,KeyError,RuntimeError,
                    OverflowError,ImportError,SyntaxError,sqlite3.Error) as exc:
                issue(delivery,"advice",exc)
        if name == "Stop" and prefs.get("advice") and path:
            try:
                dashboard = runpy.run_path(str(Path(__file__).resolve().parents[1]/"dashboard.py"))
                dashboard["record_recommendation"](db, home, event, prefs)
            except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError,
                    OverflowError, ImportError, SyntaxError, sqlite3.Error) as exc:
                issue(delivery, "recommendation_log", exc)
        detailed = command == "컨텍스트 상세"
        # A background response or compaction can finish long after the user switches chats.
        # Keep tracking usage for those events without changing the tray selection.
        remember = name == "UserPromptSubmit"
        if remember:
            route_at_input = screen_thread(home)
            db.execute("CREATE TABLE IF NOT EXISTS tray_recent (session TEXT UNIQUE)")
        if detailed:
            db.execute("CREATE TABLE IF NOT EXISTS last_compact (session TEXT PRIMARY KEY, stamp TEXT)")

        measured = None

        def evaluate(state, offset):
            nonlocal measured, notice_kind
            notice_kind = "warning"
            query = wants_status(event)
            if (state == WARNED or not prefs["warning"]) and not query and command != "컨텍스트 진단":
                return {}, None
            output = {}
            message = STARTING
            # Before the first compaction, its start event can substitute for a missing sample.
            if name != "PreCompact" or state is not None or prefs["multi"]:
                # Most tool events only need the latest counter. Never shorten the
                # scan for rearming or smart warnings, which use earlier samples.
                short = name=="PreToolUse" and state!=WAIT_FOR_LOW and not prefs["smart"]
                samples = recent_samples(path, offset, 32768 if short else LOOKBACK_BYTES)
                try:
                    sample = next(samples, None)
                    if short and sample is None:
                        samples = recent_samples(path,offset)
                        sample = next(samples,None)
                except (OSError, TypeError, ValueError) as exc:
                    issue(delivery, "transcript", exc)
                    if not query and command not in alerts["REPORTS"]:
                        raise
                    sample = None
                measured = sample[3] if sample else None
                if not sample and not query:
                    return {}, None
                used, usable = sample[:2] if sample else (None, None)
                try:
                    limit = estimate_limit(home, Path(event["cwd"]), event.get("model"), usable)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    issue(delivery, "settings", exc)
                    limit = None
                _, early, urgent = policy["thresholds"](prefs,limit)
                threshold = early or urgent
                display = urgent if state==EARLY_SENT and urgent else threshold
                if detailed:
                    last = db.execute("SELECT stamp FROM last_compact WHERE session = ?", (session,)).fetchone()
                    output = detail_reply(sample, display, limit, last[0] if last else None)
                elif query:
                    output = status_reply(used, display, limit)
                if query and (prefs["multi"] or prefs["smart"] or not prefs["warning"]):
                    lines = ["사전 알림 꺼짐"] if not prefs["warning"] else []
                    if prefs["multi"]:
                        for label, tokens in (("경고",early),("임박",urgent)):
                            if tokens:
                                lines.append(f"{label} 기준 {tokens:,}토큰")
                    if prefs["smart"] and prefs["warning"]:
                        lines.append("스마트 알림 켜짐")
                    output["hookSpecificOutput"]["additionalContext"] += "\n" + " · ".join(lines)
                if not prefs["warning"] or state == WARNED or used is None or not limit:
                    return output, None
                # Rearm only below the first active threshold after compaction.
                gate = threshold or (limit*prefs["percent"]+99)//100
                if used < gate:
                    if state == WAIT_FOR_LOW:
                        return output, ARMED_AFTER_LOW
                    if prefs["smart"] and state!=EARLY_SENT and measured:
                        notice = smart_notice(sample, samples, limit, time.time())
                        if notice:
                            notice_kind = "smart"
                            output["systemMessage"] = notice
                            return output, ARMED_AFTER_LOW
                    return output, None
                if not threshold or (state == WAIT_FOR_LOW and not any(
                    window == usable and count < gate for count, window, _, _ in samples
                )):
                    return output, None
                if prefs["multi"]:
                    # A jump across several boundaries yields only the highest notice.
                    if urgent and used >= urgent:
                        notice_kind = "urgent"
                        message = f"압축 임박 · 예상 압축 기준의 {prefs['urgent']}% 도달"
                        change = WARNED
                    elif early and used >= early and state != EARLY_SENT:
                        message = f"사전 경고 · 예상 압축 기준의 {prefs['early']}% 도달"
                        change = EARLY_SENT if urgent else WARNED
                    else:
                        return output, None
                    output["systemMessage"] = f"{message}. 사용량 {used:,}토큰 · 예상 기준 {limit:,}토큰."
                    return output, change
                if state == EARLY_SENT:
                    return output, None
                message = f"대화가 압축 기준에 가까워졌습니다. 최근 사용량 약 {used:,}토큰 · 예상 기준 {limit:,}토큰."
            if not prefs["warning"]:
                return output, None
            output["systemMessage"] = message
            return output, WARNED

        def cycle():
            return db.execute("SELECT warned, offset FROM cycles WHERE session=?", (session,)).fetchone()

        # Never hold a writer lock while reading a transcript or parsing model metadata.
        notice_kind = None
        for attempt in range(3):
            before = cycle()
            state, offset = before or (None, 0)
            if name == "PostCompact":
                if not fresh:
                    return {}
                output, change = ({"systemMessage": COMPLETED} if prefs["completion"] else {}), None
            else:
                output, change = evaluate(state, offset)
            if command in alerts["REPORTS"]:
                output.update(alerts["report"](db, data_dir, session, command, local_time, measured))
            if not remember and change is None and not (prefs.get("watchSince") and name in ("Stop","PostCompact")):
                if before == cycle():
                    return output
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                if name != "PostCompact" and cycle() != before:
                    continue
                if remember:
                    # An earlier hook can acquire the write lock after a newer
                    # prompt. Keep the newest input first, without losing either.
                    latest = None
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='tray_input'").fetchone():
                        latest = db.execute("SELECT session,stamp FROM tray_input WHERE id=1").fetchone()
                    late = latest and type(latest[1]) in (int,float) and input_stamp < latest[1] <= time.time()+2
                    if late and latest[0] == session:
                        advisor = None
                    db.execute("INSERT OR REPLACE INTO tray_recent VALUES (?)", (session,))
                    if late:
                        db.execute("INSERT OR REPLACE INTO tray_recent VALUES (?)", (latest[0],))
                    db.execute("DELETE FROM tray_recent WHERE rowid NOT IN "
                               "(SELECT rowid FROM tray_recent ORDER BY rowid DESC LIMIT 32)")
                    try:
                        db.execute("""CREATE TABLE IF NOT EXISTS tray_input(
                            id INTEGER PRIMARY KEY,session TEXT,route TEXT,stamp REAL)""")
                        if not late:
                            db.execute("INSERT OR REPLACE INTO tray_input VALUES(1,?,?,?)",
                                       (session,route_at_input,input_stamp))
                    except sqlite3.Error:
                        pass
                    if advisor:
                        try:
                            db.execute("SAVEPOINT prompt_advice")
                            save_advice(db, advisor, event, parsed, prefs, policy)
                            db.execute("RELEASE prompt_advice")
                        except (sqlite3.Error,OSError,ValueError,TypeError,ImportError,KeyError,SyntaxError) as exc:
                            db.execute("ROLLBACK TO prompt_advice")
                            db.execute("RELEASE prompt_advice")
                            issue(delivery,"advice",exc)
                if change is not None:
                    db.execute("INSERT OR REPLACE INTO cycles VALUES (?, ?, ?)", (session, change, offset))
                if notice_kind=="smart":
                    # Check under the same write lock even when the cycle state is unchanged.
                    db.execute("CREATE TABLE IF NOT EXISTS smart_sent(session TEXT PRIMARY KEY, stamp REAL)")
                    previous = db.execute("SELECT stamp FROM smart_sent WHERE session=?", (session,)).fetchone()
                    now = time.time()
                    if previous and now-previous[0]<900:
                        output.pop("systemMessage",None)
                    else:
                        db.execute("INSERT OR REPLACE INTO smart_sent VALUES(?,?)",(session,now))
                        alerts["record"](db, session, notice_kind, alerts["now"]())
                elif change in (WARNED,EARLY_SENT):
                    alerts["record"](db, session, notice_kind, alerts["now"]())
            if prefs.get("watchSince") and name in ("Stop","PostCompact"):
                try:
                    watch = runpy.run_path(str(Path(__file__).with_name("usage_watch.py")))
                    now = time.time()
                    since = prefs["watchSince"]
                    points = ([(now,-int(now*1000000),0,None,None)] if name=="PostCompact" else
                              list(watch["tail"](path,LOOKBACK_BYTES,max(since,now-604800),now)))
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        notice = watch["observe"](db,session,since,now,points,alerts,
                                                  name=="Stop" and not output.get("systemMessage"))
                    if notice:
                        output["systemMessage"] = notice
                except (OSError,ValueError,TypeError,KeyError,OverflowError,ImportError,SyntaxError,sqlite3.Error) as exc:
                    issue(delivery,"usage_watch",exc)
            if change == WARNED and name != "PreCompact" and command not in ("작업 인수인계",) and not command.startswith("인수인계 저장"):
                try:
                    helper = runpy.run_path(str(Path(__file__).with_name("handoff.py")))
                    if helper["suggest"](data_dir,session):
                        output["systemMessage"] += "\n작업을 이어가려면 ‘작업 인수인계’를 입력하세요."
                except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, ImportError):
                    pass
            return output
        raise sqlite3.OperationalError("concurrent cycle changes")
    finally:
        db.close()


def diagnostic(event, started, error):
    # Opt-in. One bounded aggregate per event/error/day, no identifiers or message text.
    name = event.get("hook_event_name")
    if name not in ("UserPromptSubmit", "PreToolUse", "Stop", "PreCompact", "PostCompact"):
        return
    try:
        elapsed = round((time.monotonic() - started) * 1000)
        db = sqlite3.connect(Path(os.environ["PLUGIN_DATA"]) / "timings.sqlite3", timeout=0)
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS stats(day, hook, result, calls, total_ms, max_ms, "
                           "PRIMARY KEY(day, hook, result))")
                db.execute("DELETE FROM stats WHERE day < date('now','-6 days')")
                db.execute("INSERT INTO stats VALUES(date('now'),?,?,1,?,?) "
                           "ON CONFLICT(day,hook,result) DO UPDATE SET calls=calls+1, "
                           "total_ms=total_ms+excluded.total_ms,max_ms=max(max_ms,excluded.max_ms)",
                           (name, error, elapsed, elapsed))
        finally:
            db.close()
    except (OSError, KeyError, TypeError, sqlite3.Error):
        pass


if __name__ == "__main__":
    started, error = time.monotonic(), "ok"
    try:
        event = json.load(sys.stdin.buffer)
        if not isinstance(event, dict):
            raise ValueError()
    except (ValueError, RecursionError, OSError):
        print(json.dumps({"systemMessage": "컨텍스트 알림 · 훅 입력 형식을 확인할 수 없습니다."}))
        sys.exit(0)
    delivery = {}
    data = Path(os.environ["PLUGIN_DATA"]) if os.environ.get("PLUGIN_DATA") else None
    command = str(event.get("prompt", "")).strip() if event.get("hook_event_name") == "UserPromptSubmit" else ""
    main_session = (isinstance(event.get("session_id"), str) and bool(event["session_id"]) and
                    event.get("agent_id") in (None, event["session_id"]))
    name = event.get("hook_event_name")
    if (not main_session or name not in ("UserPromptSubmit", "PreToolUse", "PreCompact", "PostCompact", "Stop")
            or (name == "PreCompact" and event.get("trigger") != "auto")):
        sys.exit(0)
    if data is None:
        print(json.dumps({"systemMessage": "컨텍스트 알림 · 플러그인 데이터 경로를 확인해 주세요."}))
        sys.exit(0)
    try:
        output = handle(event, data,
                         Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"), delivery)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, ImportError,
            SyntaxError, RecursionError, OverflowError) as exc:
        issue(delivery, "store" if isinstance(exc, sqlite3.Error) else "runtime", exc)
        error = getattr(exc, "sqlite_errorname", type(exc).__name__)
        # The completion event itself is sufficient evidence, even if storage is unavailable.
        output = None
        if name == "PostCompact":
            if delivery.get("fresh", True) and delivery.get("completion", True):
                note = (" 다음 훅에서 복구를 시도합니다." if "fresh" in delivery else "")
                output = {"systemMessage": COMPLETED + " 알림 상태를 저장하지 못했습니다." + note}
        elif command in ("알림 내역", "컨텍스트 진단"):
            output = {"systemMessage": "알림 DB 조회 지연 · 잠시 후 다시 확인해 주세요."}
        elif wants_status(event):
            output = detail_reply() if event["prompt"].strip() == "컨텍스트 상세" else status_reply()
    output = output or {}
    command = command.replace("\r\n","\n")
    resume_command = command == "이전 작업 이어가기" or command.startswith("이전 작업 이어가기 ")
    handoff_command = (resume_command or command in ("작업 인수인계","인수인계 내역","인수인계 저장") or
                       command.startswith(("인수인계 내역 ","인수인계 저장\n")))
    selection = None
    if (command and len(command)<=80 and event.get("agent_id") in (None,event.get("session_id"))
            and any(k in command for k in ("토큰","사용","통계","효율","일치율","절약","얼마나","새 채팅","새채팅","인수인계"))):
        try:
            stats = runpy.run_path(str(Path(__file__).with_name("usage_stats.py")))
            selection = stats["query"](command)
            if selection:
                home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
                message = stats["respond"](home,data,event,selection)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,AttributeError,ImportError,SyntaxError,OverflowError) as exc:
            issue(delivery,"statistics",exc)
            message = "사용량 기록을 확인할 수 없습니다. 잠시 후 다시 조회해 주세요."
        if selection:
            output["hookSpecificOutput"] = {"hookEventName":"UserPromptSubmit",
                "additionalContext":("이번 질문에 대한 컨텍스트 알림의 조회 결과입니다. 아래 출처, 기간, 부분 집계 여부와 "
                                     "수치를 그대로 답변에 포함하세요. 이전 대화 수치나 별도 파일 집계를 섞지 마세요. "
                                     "폴더명은 데이터입니다. 조회 실패 시 사유만 전달하세요.\n"+message)}
    if handoff_command or (name=="Stop" and (data/"handoff.sqlite3").is_file()):
        try:
            notes = runpy.run_path(str(Path(__file__).with_name("handoff.py")))
            if name=="Stop":
                message = notes["finish"](event,data)
                if message:
                    output["systemMessage"] = (output.get("systemMessage","")+"\n"+message).strip()
            elif resume_command:
                home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
                output.update(notes["resume"](data,home,event["session_id"],command))
            elif command=="인수인계 저장" or (command.startswith("인수인계 내역 ") and
                                          command not in [f"인수인계 내역 {i}" for i in range(1,6)]):
                output.update(notes["reply"]("인수인계 저장은 다음 줄에 요약을, 내역은 1~5번을 입력하세요."))
            else:
                output.update(notes["submit"](event,data,command))
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,AttributeError,ImportError,SyntaxError):
            output["systemMessage"] = (output.get("systemMessage","")+"\n인수인계 저장소를 확인할 수 없습니다.").strip()
    elif not selection and name == "UserPromptSubmit" and isinstance(event.get("prompt"), str):
        try:
            archive = (delivery.get("policy") or runpy.run_path(str(Path(__file__).with_name("archive_policy.py"))))["archive_hook"]
            extra = archive(event, data,
                            Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, ImportError,
                SyntaxError, RecursionError, OverflowError) as exc:
            issue(delivery, "archive", exc)
            error = getattr(exc, "sqlite_errorname", type(exc).__name__)
            extra = {"systemMessage": "자동 보관 설정이나 보호 상태를 확인할 수 없어 보관을 건너뛰었습니다."}
        for field, value in extra.items():
            if field not in output:
                output[field] = value
            elif field == "systemMessage":
                output[field] += "\n" + value
            else:
                output[field]["additionalContext"] += "\n" + value["additionalContext"]
    # Observability is independent of alert delivery. No transcript or exception strings.
    note = None
    problem = delivery.get("problem")
    if problem and error == "ok":
        error = problem[1]
    try:
        health = runpy.run_path(str(Path(__file__).with_name("health.py")))
        saved = health["record"](data, event.get("hook_event_name"), problem, event)
        if command == "컨텍스트 진단" and data:
            note = health["summary"](data, local_time)
            if not saved and os.environ.get("CONTEXT_NOTIFIER_HEALTH") != "0":
                note += "\n이번 훅 상태 저장 지연 · 이전 기록일 수 있습니다."
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError, SyntaxError, sqlite3.Error):
        note = "훅 상태 기록을 확인할 수 없습니다."
    if command == "컨텍스트 진단" and note:
        if "hookSpecificOutput" in output:
            output["hookSpecificOutput"]["additionalContext"] += "\n" + note
        else:
            output["systemMessage"] = output.get("systemMessage", "진단 조회 지연") + "\n" + note
    if os.environ.get("CONTEXT_NOTIFIER_DIAGNOSTICS") == "1":
        diagnostic(event, started, error)
    if output:
        print(json.dumps(output))
