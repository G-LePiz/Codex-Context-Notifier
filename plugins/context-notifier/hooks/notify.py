"""Codex chat notifications. Hook stdout contains only supported UI messages."""

import json
import os
import runpy
import sqlite3
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path


LOOKBACK_BYTES = 512 * 1024
# Existing databases store 0 immediately after compaction and 1 after a warning.
WAIT_FOR_LOW = 0
WARNED = 1
ARMED_AFTER_LOW = 2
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


def recent_samples(path, after):
    """Read only complete records in a bounded tail of this chat's rollout."""
    if not path:
        return None
    with open(path, "rb") as stream:
        end = stream.seek(0, os.SEEK_END)
        start = max(after if after <= end else 0, end - LOOKBACK_BYTES, 0)
        # Include the delimiter before the range so whole lines at 'after' survive.
        stream.seek(max(0, start - 1))
        data = stream.read(LOOKBACK_BYTES + 1)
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
            with path.open("rb") as stream:
                settings.update(tomllib.load(stream))
    return settings


def estimate_limit(home, cwd, model, usable):
    settings = local_settings(home, cwd)
    if settings.get("model_auto_compact_token_limit_scope", "total") != "total":
        return None  # The transcript does not expose the carried prefix size.
    metadata = {}
    for filename in ("models_cache.codex_work_desktop.json", "models_cache.json"):
        cache = home / filename
        if cache.is_file():
            with cache.open(encoding="utf-8") as stream:
                models = json.load(stream).get("models", [])
            metadata = next((entry for entry in models if entry.get("slug") == model), {})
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
    data_dir.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
    queue = data_dir / "recovery.sqlite3"
    command = str(event.get("prompt", "")).strip() if name == "UserPromptSubmit" else ""
    policy = runpy.run_path(str(Path(__file__).with_name("archive_policy.py")))
    prefs = policy["preferences"](data_dir)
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
    db = sqlite3.connect(main, timeout=1)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS cycles (session TEXT PRIMARY KEY, warned INTEGER, offset INTEGER)")
        try:
            alerts["recover"](db, queue, session, WAIT_FOR_LOW)
        except (sqlite3.DatabaseError, OSError) as exc:
            issue(delivery, "store" if getattr(exc, "sqlite_errorname", "") == "SQLITE_BUSY" else "recovery", exc)
            # A damaged auxiliary journal must not disable every future hook.
            if name == "PostCompact" or getattr(exc, "sqlite_errorcode", None) not in (
                sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CANTOPEN
            ):
                raise
        detailed = command == "컨텍스트 상세"
        remember = os.name == "nt" and name in {"UserPromptSubmit", "Stop", "PostCompact"}
        if remember:
            db.execute("CREATE TABLE IF NOT EXISTS tray_recent (session TEXT UNIQUE)")
        if detailed:
            db.execute("CREATE TABLE IF NOT EXISTS last_compact (session TEXT PRIMARY KEY, stamp TEXT)")

        measured = None

        def evaluate(state, offset):
            nonlocal measured
            query = wants_status(event)
            if (state == WARNED or not prefs["warning"]) and not query and command != "컨텍스트 진단":
                return {}, None
            output = {}
            message = STARTING
            # Before the first compaction, its start event can substitute for a missing sample.
            if name != "PreCompact" or state is not None:
                samples = recent_samples(path, offset)
                try:
                    sample = next(samples, None)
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
                threshold = (limit * prefs["percent"] + 99) // 100 if limit else None
                if detailed:
                    last = db.execute("SELECT stamp FROM last_compact WHERE session = ?", (session,)).fetchone()
                    output = detail_reply(sample, threshold, limit, last[0] if last else None)
                elif query:
                    output = status_reply(used, threshold, limit)
                if not prefs["warning"] or state == WARNED or used is None or threshold is None:
                    return output, None
                if used < threshold:
                    if state == WAIT_FOR_LOW:
                        return output, ARMED_AFTER_LOW
                    return output, None
                # A low and the following high may both have arrived between two hooks.
                if state == WAIT_FOR_LOW and not any(
                    window == usable and count < threshold for count, window, _, _ in samples
                ):
                    return output, None
                message = f"대화가 압축 기준에 가까워졌습니다. 최근 사용량 약 {used:,}토큰 · 예상 기준 {limit:,}토큰."
            if not prefs["warning"]:
                return output, None
            output["systemMessage"] = message
            return output, WARNED

        def cycle():
            return db.execute("SELECT warned, offset FROM cycles WHERE session=?", (session,)).fetchone()

        # Never hold a writer lock while reading a transcript or parsing model metadata.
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
            if not remember and change is None:
                if before == cycle():
                    return output
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                if name != "PostCompact" and cycle() != before:
                    continue
                if remember:
                    db.execute("INSERT OR REPLACE INTO tray_recent VALUES (?)", (session,))
                    db.execute("DELETE FROM tray_recent WHERE rowid NOT IN "
                               "(SELECT rowid FROM tray_recent ORDER BY rowid DESC LIMIT 12)")
                if change is not None:
                    db.execute("INSERT OR REPLACE INTO cycles VALUES (?, ?, ?)", (session, change, offset))
                if change == WARNED:
                    alerts["record"](db, session, "warning", alerts["now"]())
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
    if event.get("hook_event_name") == "UserPromptSubmit" and isinstance(event.get("prompt"), str):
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
        saved = health["record"](data, event.get("hook_event_name"), problem)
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
