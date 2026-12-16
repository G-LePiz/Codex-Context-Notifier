"""Read public release metadata. Install only on explicit tray action."""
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
    sha = get("https://api.github.com/repos/"+REPO+"/commits/main")["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("revision")
    base = "https://raw.githubusercontent.com/"+REPO+"/"+sha+"/plugins/"
    return dict(sha=sha, latestCore=manifest(get(base+CORE+"/plugin.json"), CORE),
                latestTray=manifest(get(base+TRAY+"/plugin.json"), TRAY))


def check(auto, core=INSTALLED, tray=ROOT):
    if (tray/"PINNED.json").is_file():
        return {"error":"고정 설치 · 다음 버전은 검토 후 수동으로 교체하세요."}
    path = APP/"versions.json"
    now = time.time()
    try:
        cache = json.loads(path.read_bytes())
        if not isinstance(cache, dict) or not isinstance(cache.get("time"), (float,int)):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    if not auto or not 0 <= now-cache.get("time",0) < 86400:
        cache = {"time": now}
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


def prepare(path, sha):
    if (Path(git(path,"rev-parse","--show-toplevel")).resolve()!=path.resolve()
            or not official(git(path,"remote","get-url","origin"))
            or git(path,"branch","--show-current")!="main"
            or git(path,"status","--porcelain")):
        raise ValueError("checkout")
    git(path,"fetch","--no-tags","origin","refs/heads/main")
    if git(path,"rev-parse","FETCH_HEAD")!=sha:
        raise ValueError("branch moved")
    git(path,"merge-base","--is-ancestor","HEAD",sha)


def clean_marketplace(root):
    # Codex writes its own untracked registration file on upgrade.
    return all(line=="?? .codex-marketplace-install.json" for line in
               git(root,"status","--porcelain","--untracked-files=all").splitlines())


def install(scope, sha):
    if (ROOT/"PINNED.json").is_file():
        raise ValueError("Pinned installation")
    if scope not in ("core","tray","both"):
        raise ValueError("scope")
    release = latest()
    if release["sha"] != sha:
        raise ValueError("changed")
    roots = []
    if scope != "core":
        source = APP/"TraySource"
        if ROOT != (source/"plugins"/TRAY).resolve() or version(local(ROOT,TRAY)) >= version(release["latestTray"]):
            raise ValueError("tray")
        roots.append(source)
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
        if remote:
            if remote["sourceType"]!="git" or not official(remote["source"]):
                raise ValueError("origin")
        else:
            if root.resolve()==(APP/"TraySource").resolve():
                raise ValueError("shared checkout")
            roots.append(root)
    for path in roots:
        prepare(path,sha)
    if scope != "tray":
        if remote:
            if not clean_marketplace(root):
                raise ValueError("local edits")
            command(cli,"plugin","marketplace","upgrade",MARKET)
            if git(root,"rev-parse","HEAD")!=sha or not clean_marketplace(root):
                raise ValueError("marketplace")
        else:
            git(root,"merge","--ff-only",sha)
        if local(root/"plugins"/CORE,CORE)!=release["latestCore"]:
            raise ValueError("source")
        command(cli,"plugin","add",CORE+"@"+MARKET)
        if local(INSTALLED,CORE)!=release["latestCore"]:
            raise ValueError("installation")
    if scope != "core":
        git(source,"merge","--ff-only",sha)
        if local(ROOT,TRAY)!=release["latestTray"]:
            raise ValueError("tray version")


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


def worker(scope, sha, pid):
    if not wait_for_exit(pid):
        ctypes.windll.user32.MessageBoxW(None,"트레이 정상 종료를 확인할 수 없어 설치를 취소했습니다. 설정을 저장하고 트레이를 종료한 뒤 다시 시도하세요.","컨텍스트 알림",0x10000)
        return
    msg = "트레이를 업데이트했습니다." if scope=="tray" else "업데이트했습니다. Codex에서 훅 5개를 검토하고 변경된 훅을 다시 신뢰하세요."
    try:
        install(scope,sha)
    except Exception:
        msg = "업데이트를 완료하지 못했습니다. 설치 버전과 Git 상태, Codex CLI를 확인하고 README의 수동 절차를 이용하세요."
    try:
        subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")),"-I","-B",
                          str(ROOT/"tray.pyw")], cwd=tempfile.gettempdir())
    except OSError:
        msg += "\n트레이를 직접 다시 실행하세요."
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
