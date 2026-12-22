"""Read public release metadata. Install on manual request or after explicit opt-in."""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import sqlite3
from contextlib import closing
from urllib.request import Request, urlopen

REPO = "G-LePiz/Codex-Context-Notifier"
ORIGIN = "https://github.com/" + REPO + ".git"
CORE = "context-notifier"
TRAY = CORE + "-tray"
MARKET = CORE + "-local"
ROOT = Path(__file__).resolve().parent
APP = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ContextNotifier"
HOME = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
INSTALLED = HOME/"plugins/cache"/MARKET/CORE/"local"


def version(value):
    if not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", value, re.ASCII):
        raise ValueError("version")
    return tuple(map(int, value.split(".")))


def manifest(info, name):
    if info["name"] != name:
        raise ValueError("package")
    version(info["version"])
    return info["version"]


def local(root, name):
    return manifest(json.loads((root/"plugin.json").read_bytes()), name)


def get(url):
    with urlopen(Request(url, headers={"User-Agent": "ContextNotifier-Tray"}), timeout=6) as response:
        return json.loads(response.read(1048576))


def latest():
    api = "https://api.github.com/repos/"+REPO
    release = get(api+"/releases/latest")
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not tag.startswith("v"):
        raise ValueError("stable release")
    version(tag[1:])
    sha = get(api+"/commits/"+tag)["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("revision")
    base = "https://raw.githubusercontent.com/"+REPO+"/"+sha+"/plugins/"
    result = dict(tag=tag, sha=sha, latestCore=manifest(get(base+CORE+"/plugin.json"), CORE),
                latestTray=manifest(get(base+TRAY+"/plugin.json"), TRAY))
    if tag[1:] != max(result["latestCore"], result["latestTray"], key=version):
        raise ValueError("release version")
    return result


def check(auto, core=INSTALLED, tray=ROOT):
    if (tray/"PINNED.json").is_file():
        return {"error":"고정 설치 · 다음 버전은 검토 후 수동으로 교체하세요."}
    path = APP/"versions.json"
    now = time.time()
    try:
        cache = json.loads(path.read_bytes())
        if not isinstance(cache, dict) or cache.get("channel") != "stable" or not isinstance(cache.get("time"), (float,int)):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    if not auto or not 0 <= now-cache.get("time",0) < 86400:
        cache = {"time": now, "channel": "stable"}
        try:
            cache.update(latest())
        except Exception:
            cache["error"] = "GitHub 연결을 확인한 뒤 다시 시도하세요."
        APP.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=APP, delete=False) as f:
            f.write(json.dumps(cache).encode())
        Path(f.name).replace(path)
    if "error" in cache:
        return {"error": cache["error"]}
    if not re.fullmatch("[0-9a-f]{40}",cache["sha"]):
        raise ValueError("cache")
    return dict(cache, coreNew=version(cache["latestCore"]) > version(local(core,CORE)),
                trayNew=version(cache["latestTray"]) > version(local(tray,TRAY)))


def command(*args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=90,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0), env=env,
                          check=True).stdout.decode("utf-8","replace").strip()


def official(url):
    return url.rstrip("/").removesuffix(".git").lower() == ORIGIN.removesuffix(".git").lower()


def git(path,*args):
    return command("git","-C",str(path),*args)


def clean_marketplace(root):
    return all(line=="?? .codex-marketplace-install.json" for line in
               git(root,"status","--porcelain","--untracked-files=all").splitlines())


def prepare(path, sha, tag, managed=False):
    if (Path(git(path,"rev-parse","--show-toplevel")).resolve()!=path.resolve()
            or not official(git(path,"remote","get-url","origin"))
            or git(path,"branch","--show-current") not in (("main","") if managed else ("main",))
            or not clean_marketplace(path)):
        raise ValueError("checkout")
    old = git(path,"rev-parse","HEAD")
    git(path,"fetch","--no-tags","origin","refs/tags/"+tag)
    if git(path,"rev-parse","FETCH_HEAD^{commit}")!=sha:
        raise ValueError("tag moved")
    git(path,"merge-base","--is-ancestor",old,sha)
    return old


def verify_copy(source, destination):
    """Compare bytes without filecmp's stat cache, including after rollback."""
    if not source.is_dir() or not destination.is_dir():
        raise ValueError("missing copy")
    for item in source.rglob("*"):
        relative = item.relative_to(source)
        if "__pycache__" in relative.parts or not item.is_file():
            continue
        target = destination / relative
        if not target.is_file():
            raise ValueError("incomplete copy")
        with item.open("rb") as left, target.open("rb") as right:
            while True:
                chunk = left.read(131072)
                if chunk != right.read(131072):
                    raise ValueError("copy mismatch")
                if not chunk:
                    break


def snapshot():
    """Back up code and consistent SQLite snapshots without stopping live hooks."""
    parent = APP/"Backups"
    parent.mkdir(parents=True,exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=time.strftime("before-%Y%m%d-%H%M%S-"),dir=parent))
    for src,name in ((ROOT,"tray"),(INSTALLED,"core"),(APP/"Runtime","Runtime")):
        if src.is_dir():
            shutil.copytree(src,backup/name,ignore=shutil.ignore_patterns("__pycache__"))
            verify_copy(src,backup/name)
    if (APP/"appearance.txt").is_file():
        shutil.copy2(APP/"appearance.txt",backup)
    data = HOME/"plugins/data"/(CORE+"-"+MARKET)
    saved = backup/"data"
    saved.mkdir()
    for db in data.glob("*.sqlite3"):
        with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as src, \
             closing(sqlite3.connect(saved/db.name)) as dst:
            deadline = time.monotonic()+60
            def progress(*_):
                if time.monotonic()>deadline:
                    raise TimeoutError("backup")
            src.backup(dst,pages=512,progress=progress)
            if dst.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
                raise ValueError("backup integrity")
    for item in data.glob("*.txt"):
        shutil.copy2(item,saved)
    return backup


class RecoveryError(Exception):
    pass


class Reverted(Exception):
    pass


def rollback(roots,sha,backup,cache_changed):
    errors = []
    for path,old in reversed(roots):
        try:
            head = git(path,"rev-parse","HEAD")
            if head!=old:
                if head!=sha or not clean_marketplace(path):
                    raise ValueError("concurrent edit")
                git(path,"reset","--keep",old)
            if git(path,"rev-parse","HEAD")!=old or not clean_marketplace(path):
                raise ValueError("restore")
        except Exception:
            errors.append(path)
    if cache_changed:
        try:
            # Restore only plugin files. Never roll back chats or live databases.
            INSTALLED.parent.mkdir(parents=True,exist_ok=True)
            stage = Path(tempfile.mkdtemp(dir=INSTALLED.parent))
            shutil.copytree(backup/"core",stage/"restored")
            local(stage/"restored",CORE)
            verify_copy(backup/"core",stage/"restored")
            if INSTALLED.exists():
                INSTALLED.rename(stage/"failed")
            try:
                (stage/"restored").rename(INSTALLED)
                verify_copy(backup/"core",INSTALLED)
            except Exception:
                if INSTALLED.exists() and not (stage/"restored").exists():
                    INSTALLED.rename(stage/"restored")
                if (stage/"failed").exists():
                    (stage/"failed").rename(INSTALLED)
                raise
            if local(INSTALLED,CORE)!=local(backup/"core",CORE):
                raise ValueError("cache restore")
            shutil.rmtree(stage,ignore_errors=True)
        except Exception:
            errors.append(INSTALLED)
    try:
        for item in (backup/"Runtime").glob("ContextNotifier.exe*"):
            target = APP/"Runtime"/item.name
            if item.is_file():
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(item,target)
    except OSError:
        errors.append(APP/"Runtime")
    if errors:
        raise RecoveryError(backup)


def install(scope, sha, restart=None):
    if (ROOT/"PINNED.json").is_file():
        raise ValueError("Pinned installation")
    if scope not in ("core","tray","both"):
        raise ValueError("scope")
    release = latest()
    if release["sha"] != sha:
        raise ValueError("changed")
    roots = []
    source = APP/"TraySource"
    if scope != "tray":
        if version(local(INSTALLED,CORE)) >= version(release["latestCore"]):
            raise ValueError("core")
        cli = os.environ.get("CODEX_APP_RUNTIME_CLI_PATH") or shutil.which("codex.exe")
        if not cli:
            raise FileNotFoundError("Codex CLI")
        entries = json.loads(command(cli,"plugin","marketplace","list","--json"))["marketplaces"]
        entry, = [m for m in entries if m["name"]==MARKET]
        root = Path(entry["root"])
        remote = entry.get("marketplaceSource")
        if remote and (remote["sourceType"]!="git" or not official(remote["source"])):
            raise ValueError("origin")
        if root.resolve()==source.resolve():
            raise ValueError("shared checkout")
        roots.append((root,prepare(root,sha,release["tag"],bool(remote))))
    if scope != "core":
        if ROOT != (source/"plugins"/TRAY).resolve() or version(local(ROOT,TRAY)) >= version(release["latestTray"]):
            raise ValueError("tray")
        roots.append((source,prepare(source,sha,release["tag"])))
    backup = snapshot()
    record = {"scope":scope,"target":release,"previous":{str(path):old for path,old in roots}}
    (backup/"restore.json").write_text(json.dumps(record,indent=2),encoding="utf8")
    changed = []
    cache_changed = False
    try:
        for path,old in roots:
            if git(path,"rev-parse","HEAD")!=old or not clean_marketplace(path):
                raise ValueError("checkout changed")
            changed.append((path,old))
            git(path,"merge","--ff-only",sha)
            if git(path,"rev-parse","HEAD")!=sha:
                raise ValueError("checkout")
        if scope != "tray":
            if local(root/"plugins"/CORE,CORE)!=release["latestCore"]:
                raise ValueError("source")
            cache_changed = True
            command(cli,"plugin","add",CORE+"@"+MARKET)
            if local(INSTALLED,CORE)!=release["latestCore"]:
                raise ValueError("installation")
            verify_copy(root/"plugins"/CORE,INSTALLED)
        if scope != "core" and local(ROOT,TRAY)!=release["latestTray"]:
            raise ValueError("tray version")
        if restart:
            restart()
    except StartupTimeout as exc:
        # No proof that the new instance exited. Do not change files under it.
        raise RecoveryError(backup) from exc
    except Exception as exc:
        rollback(changed,sha,backup,cache_changed)
        raise Reverted(backup) from exc
    return backup


def wait_for_exit(pid, *, request=False, timeout=15000):
    """Wait on the exact process handle. Never terminate a process on timeout."""
    from ctypes import wintypes as w
    pid = int(pid)
    if not 0 < pid < 2**32:
        raise ValueError("invalid pid")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    kernel.OpenEventW.restype = w.HANDLE
    kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    handle = kernel.OpenProcess(0x100000 | 0x1000, False, pid)  # synchronize + limited query
    if not handle:
        # The internal updater may start after its parent has exited.
        return not request and ctypes.get_last_error() == 87
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = w.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return False
        if Path(buf.value).resolve() != (APP/"Runtime"/"ContextNotifier.exe").resolve():
            return False
        if request:
            event = kernel.OpenEventW(2, False, "Local\\ContextNotifier.WPF.Stop."+str(pid))
            if not event:
                return False
            try:
                if not kernel.SetEvent(event):
                    return False
            finally:
                kernel.CloseHandle(event)
        code = w.DWORD()
        return (kernel.WaitForSingleObject(handle, timeout) == 0 and
                bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 0)
    finally:
        kernel.CloseHandle(handle)


class StartupTimeout(TimeoutError):
    """Do not replace files while a potentially live instance is starting."""


def restart():
    expected = local(ROOT,TRAY)
    with tempfile.TemporaryDirectory(dir=APP,ignore_cleanup_errors=True) as tmp:
        marker = Path(tmp)/"ready"
        launcher = subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")),"-I","-B",
                                     str(ROOT/"tray.pyw"),"--background"],
                                    env=dict(os.environ,CONTEXT_NOTIFIER_READY=str(marker)),
                                    cwd=tempfile.gettempdir())
        deadline = time.monotonic()+75
        while launcher.poll() is None:
            if marker.exists():
                time.sleep(1)
                try:
                    if launcher.poll() is None and marker.read_text(encoding="utf-8-sig")==expected:
                        return
                except OSError:
                    pass
            if time.monotonic()>=deadline:
                raise StartupTimeout()
            time.sleep(.15)
        raise RuntimeError("startup")


def update_message(scope,sha):
    try:
        backup = install(scope,sha,restart)
    except RecoveryError as error:
        return "자동 복구를 완료하지 못했습니다. 실행 상태와 백업을 확인하세요.\n"+str(error)
    except Exception as error:
        if isinstance(error,Reverted):
            msg = "업데이트에 실패해 이전 프로그램으로 복구했습니다.\n백업 위치\n"+str(error)
        else:
            msg = "업데이트를 시작하지 못했습니다. 정식 릴리스, Git 상태 및 백업 경로를 확인하세요."
        try:
            restart()
        except Exception:
            msg += "\n트레이 재시작을 확인하지 못했습니다. 실행 상태를 확인하세요."
        return msg
    msg = "트레이를 업데이트했습니다." if scope=="tray" else "업데이트했습니다. Codex에서 변경된 훅을 검토하세요."
    return msg+"\n백업 위치\n"+str(backup)


def worker(scope, sha, pid):
    if not wait_for_exit(pid):
        ctypes.windll.user32.MessageBoxW(None,"트레이 정상 종료를 확인할 수 없어 설치를 취소했습니다. 설정을 저장하고 트레이를 종료한 뒤 다시 시도하세요.","컨텍스트 알림",0x10000)
        return
    import msvcrt
    try:
        with (APP/"update.lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            msg = update_message(scope,sha)
    except OSError:
        msg = "다른 업데이트가 진행 중이거나 업데이트 폴더에 접근할 수 없습니다."
    ctypes.windll.user32.MessageBoxW(None,msg,"컨텍스트 알림",0x10000)


if __name__=="__main__":
    if sys.argv[1:2]==["stop"]:
        if len(sys.argv)!=3 or not sys.argv[2].isascii() or not sys.argv[2].isdigit() or not 0<int(sys.argv[2])<2**32:
            raise SystemExit("Usage: updates.py stop <tray-pid>")
        if not wait_for_exit(sys.argv[2],request=True):
            raise SystemExit("Tray exit not confirmed. Save settings and exit from the tray menu.")
        print("Tray exited normally.")
    elif sys.argv[1]=="install":
        worker(*sys.argv[2:])
    else:
        try:
            result = check(sys.argv[1]=="auto",Path(sys.argv[2]).parent,ROOT)
        except Exception:
            result = {"error":"버전 확인 실패 · 설치 경로와 연결을 확인하세요."}
        print(json.dumps(result))
