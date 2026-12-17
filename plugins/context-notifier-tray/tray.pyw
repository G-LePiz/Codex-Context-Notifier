"""Build only the bundled .NET Framework WPF sources, without downloads."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def dashboard_path(root, installed_home=None):
    # The two packages are siblings in the repository and in Codex's local cache.
    if installed_home is not None:
        core = installed_home / "plugins/cache/context-notifier-local/context-notifier/local"
    elif root.name == "local":
        core = root.parent.parent / "context-notifier" / "local"
    else:
        core = root.parent / "context-notifier"
    dashboard = core / "dashboard.py"
    manifest = core / "plugin.json"
    if not dashboard.is_file() or not manifest.is_file():
        raise RuntimeError("컨텍스트 알림 본체 0.6.3 이상을 같은 마켓플레이스에서 먼저 설치하세요.")
    info = json.loads(manifest.read_text(encoding="utf-8-sig"))
    version = tuple(int(part) for part in info["version"].split("-")[0].split("."))
    if info["name"] != "context-notifier" or version < (0, 6, 3):
        raise RuntimeError("컨텍스트 알림 본체를 0.6.3 이상으로 업데이트하세요.")
    return dashboard


def show_existing(name=r"Local\ContextNotifier.WPF.Open"):
    kernel = ctypes.windll.kernel32
    kernel.OpenEventW.restype = ctypes.c_void_p
    handle = kernel.OpenEventW(2, False, name)
    if not handle:
        return False
    try:
        return bool(kernel.SetEvent(ctypes.c_void_p(handle)))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def run(checks=None, export=None):
    if not checks and show_existing():
        return
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    dashboard = dashboard_path(ROOT, None if checks else home)
    base = Path(os.environ["SystemRoot"]) / "Microsoft.NET"
    framework = next((base / v / "v4.0.30319" for v in ("Framework64", "Framework")
                      if (base / v / "v4.0.30319/WPF/PresentationFramework.dll").exists()), None)
    if not framework:
        raise RuntimeError("Windows .NET Framework 4.8 및 WPF가 필요합니다.")
    runtime = Path(sys.executable).with_name("python.exe")
    if not runtime.exists():
        raise RuntimeError("Python 3.11 이상을 설치해 주세요.")
    # Keep the executable path stable so Windows can remember tray placement.
    folder = None
    if not checks:
        folder = Path(os.environ["LOCALAPPDATA"]) / "ContextNotifier" / "Runtime"
        folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ContextNotifier-", dir=folder) as temp:
        target = Path(temp) / "ContextNotifier.exe"
        info = Path(temp) / "Version.cs"
        version = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8-sig"))["version"]
        numbers = [int(part) for part in version.split(".")]
        info.write_text('[assembly: System.Reflection.AssemblyFileVersion("' +
                        ".".join(map(str, numbers)) + '.0")]', encoding="utf-8")
        args = [str(framework / "csc.exe"), "/nologo", "/codepage:65001", "/optimize+",
                "/win32manifest:" + str(ROOT / "Tray.manifest"),
                "/target:exe" if checks else "/target:winexe", "/out:" + str(target),
                "/reference:Microsoft.CSharp.dll,System.Xaml.dll,System.Web.Extensions.dll,System.Windows.Forms.dll,System.Drawing.dll"]
        for name in ("PresentationCore", "PresentationFramework", "WindowsBase", "UIAutomationClient", "UIAutomationTypes"):
            args.append("/reference:" + str(framework / "WPF" / (name + ".dll")))
        args.append(str(info))
        args.extend([str(ROOT / "Launch.cs"), str(ROOT / "Tray.cs"), str(ROOT / "Meter.cs"), str(ROOT / "Widget.cs"), str(ROOT / "Settings.cs"),
                     str(ROOT / "Analysis.cs"), str(ROOT / "Rules.cs"), str(ROOT / "Chats.cs"), str(ROOT / "Project.cs"), str(ROOT / "Statistics.cs")])
        if checks:
            args.extend(["/main:ContextNotifier.Tests", str(checks)])
        build = subprocess.run(args, cwd=ROOT, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                               timeout=45)
        if build.returncode:
            raise RuntimeError((build.stdout + build.stderr).decode("mbcs", "replace")[:1500])
        # The framework compiler defaults to legacy WPF DPI behavior without a target.
        target.with_suffix(".exe.config").write_text(
            '<configuration><startup><supportedRuntime version="v4.0" sku=".NETFramework,Version=v4.8"/>'
            '</startup><runtime><AppContextSwitchOverrides value="Switch.System.Windows.DoNotScaleForDpiChanges=false"/>'
            '</runtime></configuration>', encoding="utf-8")
        if folder:
            installed = folder / target.name
            first = not installed.exists()
            target.with_suffix(".exe.config").replace(installed.with_suffix(".exe.config"))
            try:
                target.replace(installed)
            except PermissionError:
                # A running instance locks its executable. The fresh build will
                # signal it via the existing named event and immediately exit.
                if not installed.exists():
                    raise
            else:
                target = installed
        command = [str(target), str(ROOT), str(runtime), str(dashboard)]
        if checks:
            command.append(str(export or ""))
        else:
            if "--background" in sys.argv:
                command.append("--background")
            if first:
                command.append("--first")
        subprocess.run(command, cwd=folder or temp, check=True)


def launch_error(error):
    if isinstance(error, subprocess.CalledProcessError):
        code = error.returncode & 0xffffffff
        return (f"트레이가 예기치 않게 종료됐습니다. (코드 0x{code:08X})\n"
                "업데이트 중이라면 새 버전이 실행 중인지 확인하세요. 다음에는 트레이 메뉴에서 종료하세요.")
    if isinstance(error, RuntimeError) and str(error).startswith(("Python ", "Windows ", "컨텍스트 알림")):
        return str(error)
    return "트레이를 시작할 수 없습니다. 설치 경로와 Python 및 .NET Framework 환경을 확인하세요."


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        ready = os.environ.get("CONTEXT_NOTIFIER_READY")
        if not ready or not Path(ready).parent.exists():
            ctypes.windll.user32.MessageBoxW(None, launch_error(error), "컨텍스트 알림 실행 오류", 16)
        sys.exit(1)
