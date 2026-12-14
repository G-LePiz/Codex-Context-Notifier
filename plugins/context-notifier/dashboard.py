"""Read only chats observed by this plugin. No network or chat writes."""
from contextlib import closing
from pathlib import Path
from uuid import UUID
import os
import re
import runpy
import tempfile
import tomllib

HOOKS = Path(__file__).resolve().parent / "hooks"
notify = runpy.run_path(str(HOOKS / "notify.py"))
archive = runpy.run_path(str(HOOKS / "archive_policy.py"))
KEY = "model_auto_compact_token_limit"


def local_path(raw):
    path = Path(raw.removeprefix("\\\\?\\"))
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("Local paths only")
    return path.resolve()


def dashboard(home, data, selected=None):
    logdb = data / "notifications.sqlite3"
    if not logdb.exists():
        return [], {}
    with closing(archive["readonly"](logdb)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='tray_recent'").fetchone():
            return [], {}
        recent = db.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 12").fetchall()
        state = archive["latest_store"](home, "state")
        if not state:
            return [], {}
        chats = []
        with closing(archive["readonly"](state)) as meta:
            for (sid,) in recent:
                try:
                    if str(UUID(sid)) != sid:
                        continue
                except ValueError:
                    continue
                row = meta.execute("""SELECT creator_account_id, creator_user_id, archived,
                    name, title, rollout_path, cwd, model FROM threads WHERE id=?""", (sid,)).fetchone()
                if not row:
                    continue
                if not chats:
                    account = row[:2]
                if row[:2] != account or row[2] or not row[5]:
                    continue
                try:
                    path = local_path(row[5])
                except (OSError, ValueError):
                    continue
                if not path.is_relative_to((home / "sessions").resolve()) or not path.name.endswith(sid + ".jsonl"):
                    continue
                title = " ".join((row[3] or row[4] or "제목 없음").split())[:22]
                chats.append((sid, f"{title} · {sid[-6:]}", path, row[6], row[7]))
        choices = [(c[0], c[1]) for c in chats]
        chat = next((c for c in chats if c[0] == selected), None) if selected else next(iter(chats), None)
        if not chat:
            return choices, {}
        sid, title, path, cwd, model = chat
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
    rules = archive["preferences"](data, cwd, sid)
    caution, early, urgent = archive["thresholds"](rules, limit)
    warning = urgent if urgent and cycle and cycle[1]==notify["EARLY_SENT"] else early or urgent
    return choices, dict(sid=sid, title=title, used=used, window=window, usage=usage,
        time=notify["local_time"](stamp), compact=notify["local_time"](last[0] if last else None),
        limit=limit, warning=warning, multi=rules["multi"], caution=caution, early=early,
        urgent=urgent, projectKey=archive["scope_keys"](cwd,sid)[1] if cwd else None,
        projectName=Path(cwd).name if cwd else None)


def read_setting(home):
    path = home / "config.toml"
    raw = path.read_bytes() if path.exists() else b""
    return raw, tomllib.loads(raw.decode("utf-8")).get(KEY)


def save_setting(home, original, value, window):
    """Only replace a simple root key after explicit confirmation."""
    if value is not None and (not window or type(value) is not int or not 10000 <= value <= window):
        raise ValueError("선택한 채팅의 범위를 확인하세요.")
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


def request(home, action, args):
    """The WPF client receives numeric settings and a revision, never config contents."""
    import hashlib
    if action == "snapshot":
        choices, current = dashboard(home, home / "plugins/data/context-notifier-context-notifier-local",
                                     args[0] if args else None)
        if args and not current:
            return {"choices": choices, "missing": True}
        if current:
            current["usage"] = {key: value for key, value in current["usage"].items()
                                if key in ("input_tokens", "cached_input_tokens", "output_tokens",
                                           "reasoning_output_tokens") and type(value) is int and value >= 0}
        return {"choices": choices, "current": current or None}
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

