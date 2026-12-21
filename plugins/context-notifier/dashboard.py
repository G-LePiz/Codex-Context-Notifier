"""Read same-account local chats. No network or chat writes."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import UUID
import os
import hashlib
import time
import json
import re
import runpy
import sqlite3
import tempfile
import tomllib
import unicodedata

HOOKS = Path(__file__).resolve().parent / "hooks"
notify = runpy.run_path(str(HOOKS / "notify.py"))
archive = runpy.run_path(str(HOOKS / "archive_policy.py"))
personal = runpy.run_path(str(HOOKS / "personal.py"))
KEY = "model_auto_compact_token_limit"


def local_path(raw):
    path = Path(raw.removeprefix("\\\\?\\"))
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("Local paths only")
    return path.resolve()


EFFORTS = ("None", "Minimal", "Low", "Medium", "High", "XHigh", "Max")
MODELS = ("Terra", "Sol", "Astra")


def request_records(path, extended=False):
    """Use one bounded read for both fields. Discard incomplete records."""
    try:
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            start = max(0, end - 1024 * 1024)
            stream.seek(start)
            lines = stream.read(end-start).split(b"\n")
            # Long tool output can push turn_context outside the normal tail.
            # Keep tray polls cheap. Only a completion hook expands the scan.
            if extended and start and not any(b'"turn_context"' in x[:320] for x in lines[1:-1]):
                start = max(0, end - 8 * 1024 * 1024)
                stream.seek(start)
                lines = stream.read(end-start).split(b"\n")
        return lines[int(start > 0):-1]
    except OSError:
        return []


def recorded_plan(lines, stamp):
    """Only the latest usage event in this request can identify its plan."""
    for line in reversed(lines):
        if b'"token_count"' not in line[:240] and b'"task_started"' not in line[:240]:
            continue
        try:
            record = json.loads(line)
            payload = record["payload"]
            if record["type"] != "event_msg":
                continue
            if payload.get("type") == "task_started":
                return None
            if payload.get("type") != "token_count":
                continue
            when = datetime.fromisoformat(record["timestamp"])
            if when.tzinfo is None or when.timestamp() < stamp-2:
                return None
            plan = payload["rate_limits"]["plan_type"]
            return plan if isinstance(plan, str) else None
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, OSError):
            return None


def recommendation(plan, level, min_sol):
    # Keep existing level codes stable across upgrades.
    if plan in ("pro", "self_serve_business_prolite"):
        return ("Sol Low", "Astra Medium", "Astra High", "Astra High", "Astra Low")[level], "Pro"
    label = "Plus" if plan == "plus" else "기본"
    choices = ("Sol Low" if min_sol else "Terra Low", "Sol Medium", "Sol High", "Astra High", "Sol Low")
    return choices[level], label


# Persistent codes are not ordered by complexity. SIMPLE was added last.
DIFFICULTY = (0, 4, 1, 2, 3)
RECOMMENDED_EFFORTS = ("Low", "Medium", "High")


def custom_recommendation(plan, level, bounds):
    bias, low_model, high_model, low_effort, high_effort = bounds
    index = max(0, min(len(DIFFICULTY)-1, DIFFICULTY.index(level) + bias - 1))
    base, policy = recommendation(plan, DIFFICULTY[index], False)
    model, effort = base.split()
    model = MODELS[max(low_model, min(high_model, MODELS.index(model)))]
    effort = RECOMMENDED_EFFORTS[max(low_effort, min(high_effort, RECOMMENDED_EFFORTS.index(effort)))]
    return f"{model} {effort}", policy


def request_effort(lines, family, stamp, matched=None, expected=None):
    """Match only the latest local turn to the prompt hook, without retaining its text."""
    if not family or type(stamp) is not int:
        return None
    try:
        followup = False
        markers = (b'"turn_context"', b'"task_started"', b'"task_complete"', b'"turn_aborted"', b'"UserMessage"')
        for line in reversed(lines):
            if not any(marker in line[:320] for marker in markers):
                continue
            record = json.loads(line)
            payload = record["payload"]
            if record["type"] == "event_msg":
                kind = payload.get("type")
                if kind == "task_started":
                    return None
                if kind in ("task_complete", "turn_aborted"):
                    if datetime.fromisoformat(record["timestamp"]).timestamp() < stamp:
                        return None
                if kind == "item_completed" and payload.get("item", {}).get("type") == "UserMessage":
                    sent = datetime.fromisoformat(record["timestamp"])
                    if sent.tzinfo and abs(sent.timestamp()-stamp) <= MESSAGE_LAG:
                        followup = True
                continue
            if record["type"] != "turn_context":
                continue
            when = datetime.fromisoformat(record["timestamp"])
            if expected and payload.get("turn_id") and payload["turn_id"]!=expected:
                return None
            if when.tzinfo is None:
                return None
            if not expected or not payload.get("turn_id"):
                if stamp+2 < when.timestamp() or (not followup and stamp-when.timestamp() > 90):
                    return None
            if payload["model"].lower().split("-")[-1] != family:
                return None
            if matched is not None:
                matched.append(payload.get("turn_id"))
            effort = payload.get("effort")
            return next((v for v in EFFORTS if v.lower() == effort), None)
    except (OSError, ValueError, OverflowError, TypeError, KeyError, AttributeError, RecursionError):
        return None


def comparison(model, effort, choice):
    target, target_effort = choice.split()
    labels = []
    for label, actual, suggested, order in (("모델", model, target, MODELS),
                                             ("추론", effort, target_effort, EFFORTS)):
        if not actual:
            labels.append(label+" 미확인")
        elif actual not in order:
            labels.append(label+" 비교 불가")
        elif actual != suggested:
            labels.append(label+(" 낮추기" if order.index(actual) > order.index(suggested) else " 높이기"))
        else:
            labels.append(label+" 일치")
    return "추천과 일치" if (model, effort) == (target, target_effort) else " · ".join(labels)


MESSAGE_LAG = 10


def verify_input(lines, sid, expected, stamp):
    """Return a diagnostic label and the verified turn, never message contents."""
    for line in reversed(lines):
        if not any(k in line[:320] for k in (b'"UserMessage"',b'"turn_context"',b'"task_started"')):
            continue
        try:
            item = json.loads(line)
            payload = item["payload"]
            message = (item["type"]=="event_msg" and payload.get("type")=="item_completed"
                       and payload.get("item",{}).get("type")=="UserMessage")
            if not message and not (item["type"]=="turn_context" or
                    item["type"]=="event_msg" and payload.get("type")=="task_started"):
                continue
            if payload.get("thread_id",sid)!=sid:
                return "생략 · 대화 ID 불일치",None
            actual = payload.get("turn_id")
            if expected and actual:
                if not isinstance(actual,str) or actual!=expected:
                    return "생략 · 요청 ID 불일치",None
                return "요청 ID 일치",expected
            if message:
                when = datetime.fromisoformat(item["timestamp"])
                if not when.tzinfo:
                    return "생략 · 입력 시각 미확인",None
                if when.timestamp()-stamp>MESSAGE_LAG:
                    return "생략 · 새 입력 감지 (시간 기준)",None
                return "입력 시각 확인",None
        except (ValueError,KeyError,TypeError,AttributeError,OverflowError,OSError,RecursionError):
            return "생략 · 요청 기록 확인 실패",None
    return "훅 기록 기준",None


def model_hint(db, sid, rules, path, matched=None):
    if not rules.get("advice"):
        return dict(adviceStatus="생략 · 추천 꺼짐")
    generation, min_sol = rules["advice"]
    try:
        row = db.execute("SELECT level,family,reason,stamp FROM advice_context WHERE session=? AND generation=?",
                         (sid, generation)).fetchone()
        marker = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='advice_turn'").fetchone():
            marker = db.execute("SELECT turn,recovered FROM advice_turn WHERE session=?",(sid,)).fetchone()
    except sqlite3.Error:
        return dict(adviceStatus="생략 · 추천 기록 조회 실패")
    if not row:
        exists = db.execute("SELECT 1 FROM advice_context WHERE session=?", (sid,)).fetchone()
        return dict(adviceStatus="생략 · 이전 설정의 추천만 있음" if exists else "생략 · 보관된 추천 없음")
    if row[0] not in (0, 1, 2, 3, 4) or type(row[3]) is not int:
        return dict(adviceStatus="생략 · 요청 분류 미확인")
    level, family, intent, stamp = row
    lines = request_records(path, extended=matched is not None)
    status, verified = verify_input(lines,sid,marker[0] if marker else None,stamp)
    if status.startswith("생략"):
        return dict(adviceStatus=status)
    recovered = bool(marker and marker[1])
    origin = "submit" if marker and not recovered else "unknown"
    if recovered and db.execute("SELECT 1 FROM sqlite_master WHERE name='recovered_turns'").fetchone():
        trace = db.execute("SELECT origin FROM recovered_turns WHERE turn_hash=?",
                           (turn_key(sid,marker[0]),)).fetchone()
        if trace and trace[0] in ("tray","tool","stop"):
            origin = trace[0]
    bounds = rules.get("adviceBounds", (1, int(bool(min_sol)), 2, 0, 2))
    choice, policy = custom_recommendation(recorded_plan(lines, stamp), level, bounds)
    before_personal = choice
    try:
        choice, details = personal["profile"](db, sid, choice, bounds)
    except (sqlite3.Error, ValueError, TypeError, IndexError):
        details = {}
    source = family.title() if family in ("sol", "terra", "astra", "luna") else None
    reason = {"simple":"간단한 용어 설명", "edit":"요약·문장 편집", "risk":"복잡한 기술 작업", "check":"결과 확인·검증",
              "reason":"분석·개선 작업", "retry":"반복 오류 해결", "resume":"앞선 작업 재개",
              "follow":"직전 요청 이어가기", "task_check":"진행 중인 작업 검증",
              "wide":"여러 파일·모듈 작업", "wide_test":"다중 변경과 검증",
              "changed_files":"여러 파일 변경 후속 작업", "failed_runs":"같은 명령 반복 실패",
              "delivery":"개발과 설치·배포", "implement":"기능 구현·수정",
              "verify_result":"결과 확인·검증", "explain":"개념 설명"}.get(intent, "일반 작업")
    confidence = ("낮음" if intent == "general" else
                  "높음" if intent in ("verify_result","wide_test","delivery","edit","failed_runs","retry","changed_files")
                  else "보통")
    confidence = personal["confidence"](confidence, details)
    effort = request_effort(lines, family, stamp, matched, verified)
    task = next((name for name,codes in personal["TASKS"].items() if intent in codes), "일반")
    return dict(advice=choice, adviceBaseline=before_personal, adviceTask=task, adviceStatus=status, adviceRecovered=recovered,
                adviceOrigin=ORIGINS[origin], adviceStamp=stamp, adviceStyle=("절약형", "균형형", "성능형")[bounds[0]],
                advicePolicy=policy, adviceDetail=reason, adviceConfidence=confidence, requestModel=source, requestEffort=effort,
                adviceComparison=comparison(source, effort, choice), **details)


ORIGINS = {"submit":"입력 훅", "tray":"트레이 복구", "tool":"도구 훅 복구",
           "stop":"종료 훅 복구", "unknown":"이전 복구 경로 미확인"}


def turn_key(sid, turn):
    if not isinstance(turn, str) or not turn or len(turn)>128:
        return None
    return hashlib.sha256((sid+"\0"+turn).encode()).hexdigest()


def audit_gap(db, key, reason):
    """Only verified session paths and hashed Stop turn identifiers reach here."""
    if not key:
        return
    now = int(time.time())
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS recommendation_gaps(turn_hash TEXT PRIMARY KEY,stamp INTEGER,reason TEXT)")
        db.execute("DELETE FROM recommendation_gaps WHERE stamp < ?", (now-31*86400,))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='recommendation_log'").fetchone():
            if db.execute("SELECT 1 FROM recommendation_log WHERE turn_hash=?", (key,)).fetchone():
                return
        db.execute("INSERT OR REPLACE INTO recommendation_gaps VALUES(?,?,?)",(key,now,reason))


def record_recommendation(db, home, event, rules, *, tray=False):
    """Capture the final recommendation once per verified, completed local turn."""
    sid = event["session_id"]
    path = local_path(event["transcript_path"])
    if not rules.get("advice") or not matches_session(home, path, sid):
        return
    matched = []
    hint = model_hint(db, sid, rules, path, matched)
    expected = turn_key(sid, event.get("turn_id"))
    if not hint.get("requestEffort") or not matched:
        reason = "settings" if hint.get("advice") else "context"
        if hint.get("adviceStatus") == "생략 · 요청 ID 불일치":
            reason = "turn"
        elif hint.get("adviceStatus") == "생략 · 대화 ID 불일치":
            reason = "session"
        audit_gap(db, expected, reason)
        return
    key = turn_key(sid, matched[0])
    if not key or (event.get("turn_id") and event["turn_id"] != matched[0]):
        audit_gap(db, expected, "turn")
        return
    now = int(time.time())
    try:
        version = json.loads((HOOKS.parent/"plugin.json").read_bytes())["version"]
    except (OSError, ValueError, TypeError, KeyError):
        version = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS recommendation_log(
            turn_hash TEXT PRIMARY KEY, stamp INTEGER NOT NULL, choice TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS recommendation_age ON recommendation_log(stamp)")
        expired = db.execute("DELETE FROM recommendation_log WHERE stamp < ?", (now-31*86400,)).rowcount
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='recommendation_gaps'").fetchone():
            db.execute("DELETE FROM recommendation_gaps WHERE turn_hash=? OR stamp<?",(key,now-31*86400))
        inserted = db.execute("INSERT OR IGNORE INTO recommendation_log VALUES(?,?,?)", (key, now, hint["advice"]))
        # Keep the original three-column log readable by older installations.
        db.execute("""CREATE TABLE IF NOT EXISTS recommendation_metrics(
            turn_hash TEXT PRIMARY KEY, version TEXT, baseline TEXT, task TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS recommendation_routes(
            turn_hash TEXT PRIMARY KEY, origin TEXT, writer TEXT)""")
        if expired:
            db.execute("DELETE FROM recommendation_routes WHERE turn_hash NOT IN (SELECT turn_hash FROM recommendation_log)")
            db.execute("""DELETE FROM recommendation_metrics WHERE turn_hash NOT IN
                (SELECT turn_hash FROM recommendation_log)""")
        if inserted.rowcount:
            origin = next((k for k,v in ORIGINS.items() if v==hint.get("adviceOrigin")), "unknown")
            db.execute("INSERT OR REPLACE INTO recommendation_routes VALUES(?,?,?)",
                       (key,origin,"tray" if tray else "stop"))
            db.execute("INSERT OR REPLACE INTO recommendation_metrics VALUES(?,?,?,?)",
                       (key, version, hint["adviceBaseline"] if hint.get("personalToken") and not hint.get("personalExcluded") else None,
                        hint["adviceTask"]))
            try:
                personal["record"](db, hint)
            except sqlite3.Error:
                pass


SCREEN = "@screen"


screen_thread = notify["screen_thread"]
# One serial reader. A verified visible chat survives unrelated input generations.
_selection = None


def input_record(db, recent):
    if not recent:
        return None
    try:
        row = db.execute("SELECT session,route,stamp FROM tray_input WHERE id=1").fetchone()
    except sqlite3.OperationalError:
        return None
    if row and row[0] == recent[0][0] and type(row[2]) in (int, float):
        return row


HEADER_SELECTION = True


def choose_screen(row, route, window, valid, previous, header=False):
    # An input can arrive between two observations of the same visible title.
    # Confirm the already displayed chat before a new input starts its guard.
    # A pending switch, a sidebar match or a removed chat must not gain a lock.
    if (previous and not previous[6] and previous[0] != row and header
            and window in valid and previous[3] == window
            and previous[4] == ("header", window)):
        return window, False, (row, route or previous[1], window, window,
                               ("header", window), None, True)
    # Keep a confirmed selection across missing/late input records, but only
    # while it still belongs to this account and is available locally.
    if previous and previous[6] and previous[3] in valid:
        _, anchor, _, chosen, candidate, _, _ = previous
        agreed = None
        if header and window in valid:
            agreed = ("header", window)
            if window == chosen:
                anchor = route or anchor
        elif not header and window in valid and window == route and route != anchor:
            agreed = ("switch", window)
        # Compare against the route at confirmation, not the last poll.
        # The route can change before the sidebar catches up. A stale route
        # already present at confirmation is not evidence of navigation.
        if agreed and agreed == candidate:
            chosen = agreed[1]
            anchor = route or anchor
        return chosen, False, (row, anchor, window, chosen, agreed, None, True)
    if not row or row[0] not in valid:
        if header and window in valid:
            agreed = ("header", window)
            confirmed = bool(previous and previous[4] == agreed)
            return window, False, (None, route, window, window, agreed, None, confirmed)
        return window or route, False, None
    # A late route or sidebar change can look exactly like navigation.
    # Keep observing during the guard, including after a reader restart.
    age = time.time() - row[2]
    guarded = -2 <= age < 30
    # A title from the visible conversation is stronger than a stored route.
    # The same stale sidebar and route can repeat indefinitely without a switch.
    agreed = None
    if previous and previous[0] == row:
        _, last_route, last_window, chosen, confirmed, pending, _ = previous
    else:
        last_route, last_window, chosen = row[1] or route, None, row[0]
        confirmed = pending = None
    changed = None
    if window and last_window and window != last_window:
        changed = window
    elif route and route != last_route:
        changed = route
    if header:
        changed = None
        if window and not guarded:
            agreed = ("header",window)
    elif confirmed and confirmed[0] == "header":
        # Ignore a delayed route on the first failed header probe.
        changed = None
    elif not guarded and pending and pending == window == route:
        agreed = ("switch",pending)
    if guarded and header and window == row[0]:
        agreed = ("header", window)
    if guarded:
        chosen = row[0]
        pending = changed or pending
    else:
        if agreed and agreed == confirmed:
            chosen = agreed[1]
        elif changed and not agreed:
            chosen = changed
        elif pending and not header and not agreed and (window or route) == pending and not (window and route):
            # A single source changed during protection and is still visible.
            chosen = pending
        if not agreed or header or chosen == pending:
            pending = None
    if chosen not in valid:
        chosen = row[0]
    state = (row, route or last_route, None if header else window or last_window,
             chosen, agreed, pending,
             bool(header and window == chosen and agreed and agreed == confirmed))
    preferred = chosen == row[0] and chosen != window and (header or chosen != route)
    return chosen, preferred, state


def screen_snapshot(home, before, window):
    """Commit navigation only if all three Desktop samples agree."""
    global _selection
    observation = {"window": window}
    result = request(home, "snapshot", [SCREEN], observation=observation)
    after = screen_thread(home)
    stable = before == observation.get("route", before) == after
    if stable and "state" in observation:
        _selection = observation["state"]
    return result, after, stable


def matches_session(home, path, sid):
    if not path.is_relative_to((home / "sessions").resolve()) or path.suffix != ".jsonl":
        return False
    if path.name.endswith(sid + ".jsonl"):
        return True
    # Some desktop rollouts have a suffix after the UUID. Verify their header.
    if sid not in path.name:
        return False
    try:
        with path.open("rb") as stream:
            header = json.loads(stream.readline(1024 * 1024))
        return header.get("type") == "session_meta" and header.get("payload", {}).get("id") == sid
    except (OSError, ValueError, AttributeError, RecursionError):
        return False


def recent_advice(db, data, chats, pending, resolved):
    """Use only the validated chat list, independent of the current screen or pin."""
    try:
        fresh = {sid for sid, in db.execute(
            "SELECT session FROM advice_context WHERE stamp BETWEEN ? AND ?",
            (int(time.time())-90, int(time.time())))}
    except sqlite3.OperationalError:
        return
    for sid, _, path, cwd, _ in chats:
        if sid not in fresh:
            continue
        try:
            rules = archive["preferences"](data, cwd, sid)
            hint = model_hint(db, sid, rules, path)
            resolved[sid] = rules, hint
            if hint.get("advice"):
                pending.append(dict(sid=sid, **hint))
        except (OSError, ValueError, TypeError, sqlite3.Error):
            continue
    pending.sort(key=lambda h: h["adviceStamp"], reverse=True)


def window_session(home, title):
    """Compatibility entry point for tray readers without diagnostic codes."""
    return window_resolution(home, title)[0]


def display_label(raw):
    # UI Automation may collapse whitespace and compose Hangul. Never
    # truncate, fold case or strip punctuation to manufacture a match.
    if not isinstance(raw, str):
        return None
    return unicodedata.normalize("NFC", " ".join(raw.split()))


def window_resolution(home, title):
    """A unique full label is evidence of a window, never of account identity."""
    label = display_label(title) if isinstance(title,str) and len(title)<=512 else None
    if not label:
        return None, "missing"
    data = home/"plugins/data/context-notifier-context-notifier-local"
    try:
        state = archive["latest_store"](home,"state")
        if not state:
            return None, "database"
        with closing(archive["readonly"](data/"notifications.sqlite3")) as log:
            recent = log.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 32").fetchall()
        with closing(archive["readonly"](state)) as meta:
            meta.execute("BEGIN")
            # As in dashboard(), a transient session may not be in threads yet.
            owner = None
            for key, in recent:
                owner = meta.execute("SELECT creator_account_id,creator_user_id FROM threads WHERE id=?",(key,)).fetchone()
                if owner is not None:
                    break
            if not owner or not all(owner):
                return None, "account"
            # Check normalized collisions across all accounts, even for an
            # exact spelling. Only two candidate IDs ever leave this query.
            meta.create_function("display_label", 1, display_label)
            rows = meta.execute("""SELECT id,creator_account_id,creator_user_id FROM threads
                WHERE archived=0 AND (name IS NULL OR typeof(name)='text')
                AND coalesce(nullif(display_label(name),''),display_label(title))=? LIMIT 2""",(label,)).fetchall()
        if not rows:
            return None, "missing"
        if len(rows)>1:
            return None, "ambiguous"
        if rows[0][1:]!=owner:
            return None, "account"
        return rows[0][0], "matched"
    except (OSError,sqlite3.Error,ValueError):
        return None, "database"


def dashboard(home, data, selected=None, pending=None, observation=None):
    global _selection
    logdb = data / "notifications.sqlite3"
    if not logdb.exists():
        return [], {}
    with closing(archive["readonly"](logdb)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='tray_recent'").fetchone():
            return [], {}
        recent = db.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 32").fetchall()
        state = archive["latest_store"](home, "state")
        if not state:
            return [], {}
        follow = selected == SCREEN
        target = screen_thread(home) if follow else selected
        sidebar = observation.get("window") if observation is not None else None
        header = isinstance(sidebar,dict)
        if header:
            sidebar = sidebar.get("header")
        if observation is not None:
            observation["route"] = target
        row_input = input_record(db, recent) if follow else None
        previous = _selection if follow else None
        input_first = False
        chats = []
        account = None
        # Resolve the owner from hook history first. A route cannot authorize itself.
        extra = []
        for candidate in (target, sidebar, previous[3] if previous else None):
            if candidate and (candidate,) not in recent:
                extra.append(candidate)
                recent.append((candidate,))
        with closing(archive["readonly"](state)) as meta:
            params = [s for s, in recent]
            marks = ",".join("?" for _ in params)
            rows = {r[0]:r[1:] for r in meta.execute(f"""SELECT id, creator_account_id, creator_user_id,
                    archived, name, title, rollout_path, cwd, model FROM threads WHERE id IN ({marks})""", params)}
            for (sid,) in recent:
                try:
                    if str(UUID(sid)) != sid:
                        continue
                except (ValueError, TypeError, AttributeError):
                    continue
                row = rows.get(sid)
                if not row:
                    continue
                if sid in extra and (not account or None in account):
                    continue
                if account is None:
                    account = row[:2]
                if row[:2] != account or row[2] or not row[5]:
                    continue
                try:
                    path = local_path(row[5])
                except (OSError, ValueError):
                    continue
                if not matches_session(home, path, sid) or not path.is_file():
                    continue
                title = " ".join((row[3] or row[4] or "제목 없음").split())[:22]
                chats.append((sid, f"{title} · {sid[-6:]}", path, row[6], row[7]))
        resolved = {}
        if pending is not None:
            recent_advice(db, data, chats, pending, resolved)
        if follow:
            valid = {c[0] for c in chats}
            # Transient prompts can precede their threads row. Never promote
            # a route-only candidate or bypass account/archive checks.
            if row_input and row_input[0] not in rows:
                fallback = next((c[0] for c in chats if c[0] not in extra), None)
                if fallback:
                    if previous and previous[0] and previous[0][0] == fallback:
                        row_input = previous[0]
                    else:
                        row_input = (fallback, row_input[1], row_input[2])
            route = target if target in valid else None
            sidebar = sidebar if sidebar in valid else None
            target, input_first, state = choose_screen(row_input, route, sidebar, valid, previous, header)
            if observation is None:
                _selection = state
            else:
                observation["state"] = state
        chat = next((c for c in chats if c[0] == target), None)
        matched = follow and chat is not None and (target == sidebar or (not header and target == route))
        if chat is not None and (follow or target in extra):
            # Reorder the displayed list only. Hook order remains the account anchor.
            chats.remove(chat)
            chats.insert(0, chat)
        if not selected or (follow and chat is None):
            chat = next(iter(chats), None)
        choices = [(c[0], c[1]) for c in chats]
        if not chat:
            return choices, {}
        sid, title, path, cwd, model = chat
        if sid in resolved:
            rules, hint = resolved[sid]
        else:
            rules = archive["preferences"](data, cwd, sid)
            hint = model_hint(db, sid, rules, path)
        cycle = db.execute("SELECT offset,warned FROM cycles WHERE session=?", (sid,)).fetchone()
        last = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='last_compact'").fetchone():
            last = db.execute("SELECT stamp FROM last_compact WHERE session=?", (sid,)).fetchone()
    sample = next(notify["recent_samples"](path, cycle[0] if cycle else 0), None)
    used, window, usage, stamp = sample or (None, None, {}, None)
    window = window if notify["positive"](window) else None
    try:
        limit = notify["estimate_limit"](home, local_path(cwd), model, window)
    except (OSError, ValueError, TypeError, AttributeError):
        limit = None
    caution, early, urgent = archive["thresholds"](rules, limit)
    warning = urgent if urgent and cycle and cycle[1]==notify["EARLY_SENT"] else early or urgent
    return choices, dict(sid=sid, title=title, used=used, window=window, usage=usage, screenMatched=matched, inputPreferred=input_first,
        selectionReason=("직접 고정" if selected else "최근 입력 순서") if not follow else (
            "경로·사이드바 재확인 대기" if state and state[6] and state[4] == ("switch", sidebar) and sidebar != sid else
            "경로·사이드바 불일치 · 선택 유지" if state and state[6] and not header and sidebar and route and sidebar != route else
            "본문 재확인 대기 · 선택 유지" if state and state[6] and not header and sidebar != sid else
            "입력 후 30초 보호" if input_first and -2 <= time.time()-row_input[2] < 30 else
            "본문 제목 식별 불가 · 선택 유지" if header and not sidebar else
            "본문 제목 재확인" if header and sidebar != sid else
            "입력 우선 · 화면 전환 확인 대기" if input_first else
            "본문 대화 제목 확인" if header and sid == sidebar else
            "창과 경로 일치" if sid == sidebar == route else
            "접근성 창 선택" if sid == sidebar else "저장 경로" if sid == route else
            "직전 선택 유지" if state and state[3] == sid else "화면 미확인 · 최근 입력"),
        outsideRecent=sid in extra, headerMatched=bool(follow and header and sid == sidebar), windowVerified=bool(follow and sidebar), windowMatched=bool(follow and sid == sidebar),
        time=notify["local_time"](stamp), compact=notify["local_time"](last[0] if last else None),
        limit=limit, warning=warning, multi=rules["multi"], caution=caution, early=early,
        urgent=urgent, projectKey=archive["scope_keys"](cwd,sid)[1] if cwd else None,
        projectName=Path(cwd).name if cwd else None, **hint)


def read_setting(home):
    path = home / "config.toml"
    raw = path.read_bytes() if path.exists() else b""
    return raw, tomllib.loads(raw.decode("utf-8")).get(KEY)


def save_setting(home, original, value, window):
    """Only replace a simple root key after explicit confirmation."""
    if value is not None and (type(window) is not int or window < 10_000 or
                              type(value) is not int or not 10_000 <= value <= max(400_000, window)):
        raise ValueError("자동 압축 기준의 입력 범위를 확인하세요.")
    path = home / "config.toml"
    if path.is_symlink():
        raise ValueError("링크된 설정은 직접 변경해 주세요.")
    text = original.decode("utf-8")
    expected = tomllib.loads(text)
    line = re.compile(r"(?m)^([ \t]*" + KEY + r"[ \t]*=[ \t]*)[0-9_]+([ \t]*(?:#[^\r\n]*)?)(?=\r?$)")
    if KEY in expected:
        text, count = line.subn(lambda m: (m[1] + str(value) if value else "") + m[2], text, count=1)
        if not count:
            raise ValueError("사용자 설정 형식을 자동으로 편집할 수 없습니다.")
    elif value:
        text = f"{KEY} = {value}" + ("\r\n" if "\r\n" in text else "\n") + text
    if value:
        expected[KEY] = value
    else:
        expected.pop(KEY, None)
    if tomllib.loads(text) != expected:
        raise ValueError("다른 설정에 영향을 주므로 저장하지 않았습니다.")
    if text.encode() == original:
        return
    with tempfile.NamedTemporaryFile(dir=home, delete=False) as f:
        temp = Path(f.name)
        f.write(text.encode("utf-8"))
    try:
        if read_setting(home)[0] != original:
            raise ValueError("설정이 변경되었습니다. 다시 열어 주세요.")
        if os.name == "nt" and path.exists():
            import ctypes
            # Preserve the original Windows file permissions.
            if not ctypes.windll.kernel32.ReplaceFileW(str(path), str(temp), None, 0, None, None):
                raise ctypes.WinError()
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def request(home, action, args, *, observation=None):
    """The WPF client receives numeric settings and a revision, never config contents."""
    import hashlib
    if action == "snapshot":
        pending = []
        choices, current = dashboard(home, home / "plugins/data/context-notifier-context-notifier-local",
                                     args[0] if args else None, pending, observation)
        if args and args[0] != SCREEN and not current:
            return {"choices": choices, "missing": True, "pending": pending}
        if current:
            current["usage"] = {key: value for key, value in current["usage"].items()
                                if key in ("input_tokens", "cached_input_tokens", "output_tokens",
                                           "reasoning_output_tokens") and type(value) is int and value >= 0}
        return {"choices": choices, "current": current or None, "pending": pending}
    if action not in ("settings", "save"):
        raise ValueError("unknown action")
    raw, old = read_setting(home)
    revision = hashlib.sha256(raw).hexdigest()
    if action == "settings":
        return {"revision": revision, "value": old if type(old) is int else None}
    previous, value, window = args
    if previous != revision:
        return {"error": "설정이 다른 곳에서 바뀌었습니다. 설정을 다시 열어 주세요."}
    save_setting(home, raw, None if value == "auto" else int(value), int(window))
    return {"saved": True}


if __name__ == "__main__":
    import json
    import sys
    try:
        result = request(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
                         sys.argv[1], sys.argv[2:])
    except (OSError, ValueError, TypeError, sqlite3.Error):
        result = {"error": "로컬 기록이나 설정을 확인할 수 없습니다. 권한과 파일을 확인하세요."}
    print(json.dumps(result, ensure_ascii=True))

