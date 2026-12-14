"""Windows-only companion. Run via tray.cmd; no startup registration."""
import ctypes as c
import os
import sqlite3
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dashboard import dashboard, read_setting, save_setting
from tray_icon import Tray, user, w, ptr

BG, PANEL, FG, MUTED = "#181b21", "#242932", "#f3f6fa", "#acb7c7"
MINT, GOLD, RED = "#62dfbf", "#ffbf69", "#ff8083"
FONT = "Malgun Gothic"


def number(value):
    return f"{value:,}" if type(value) is int and value >= 0 else "—"


def difference(a, b):
    return number(max(0, a-b)) if a and b is not None else "—"


class Monitor(c.Structure):
    _fields_ = [('size', w.DWORD), ('screen', w.RECT), ('work', w.RECT), ('flags', w.DWORD)]


class Popup:
    def __init__(self, root, home, data, name="ContextNotifier.Tray"):
        self.root, self.home, self.data = root, home, data
        self.selected = None
        self.values = {}
        self.current = {}
        self.busy = False
        self.expanded = False
        root.withdraw()
        root.title("컨텍스트 알림")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg="#393e48")
        root.bind("<Escape>", lambda e: root.withdraw())
        root.protocol("WM_DELETE_WINDOW", root.withdraw)
        box = tk.Frame(root, bg=BG, padx=19, pady=15)
        box.pack(padx=1, pady=1)
        head = tk.Frame(box, bg=BG)
        head.pack(fill="x")
        self.label(head, "컨텍스트", FG, 14, True).pack(side="left")
        self.button(head, "닫기", root.withdraw).pack(side="right")
        self.button(head, "새로고침", self.refresh).pack(side="right", padx=6)
        self.choice = ttk.Combobox(box, state="readonly", font=(FONT, 10), width=39)
        self.choice.pack(fill="x", pady=(14, 6))
        self.choice.bind("<<ComboboxSelected>>", self.choose)
        self.line(box, "chat", "조회 대상", small=True)
        self.line(box, "percent", "사용률", bold=True)
        self.bar = tk.Canvas(box, height=7, width=310, highlightthickness=0, bg="#393f4b")
        self.bar.pack(fill="x", pady=(3, 6))
        self.line(box, "size", "최근 요청 / 크기", small=True)
        self.line(box, "free", "계산  ·  컨텍스트 여유")
        self.toggle = self.button(box, "＋  실측 내역", self.expand)
        self.toggle.pack(fill="x", pady=(10, 5))
        self.more = tk.Frame(box, bg=BG)
        for key, caption in [('input_tokens','입력'),('cached_input_tokens','    캐시 입력'),
                             ('output_tokens','출력'),('reasoning_output_tokens','    추론 출력')]:
            self.line(self.more, key, caption)
        self.label(self.more, "캐시·추론은 중복 합산하지 않습니다.", MUTED, 9).pack(anchor="w")
        self.anchor = tk.Frame(box, bg=BG)
        self.anchor.pack(fill="x")
        self.line(box, "warning", "추정  ·  사전 알림")
        self.line(box, "limit", "추정  ·  자동 압축")
        self.line(box, "left", "압축까지 남은 토큰", bold=True)
        tk.Frame(box, bg="#393e48", height=1).pack(fill="x", pady=10)
        self.line(box, "time", "측정", small=True)
        self.line(box, "compact", "최근 압축", small=True)
        foot = tk.Frame(box, bg=BG)
        foot.pack(fill="x", pady=(10, 0))
        self.settings = self.button(foot, "압축 기준 설정", self.configure)
        self.settings.pack(side="left")
        self.button(foot, "트레이 종료", root.destroy).pack(side="right")
        self.tray = Tray(root, self.show, self.menu, name)
        self.menu_widget = tk.Menu(root, tearoff=False)
        self.menu_widget.add_command(label="컨텍스트 상세", command=self.show)
        self.menu_widget.add_command(label="종료", command=root.destroy)
        root.after(5000, self.tick)

    def label(self, owner, text, color=FG, size=10, bold=False):
        return tk.Label(owner, text=text, bg=BG, fg=color, anchor="w",
                        font=(FONT, size, "bold" if bold else "normal"))

    def button(self, owner, text, command):
        return tk.Button(owner, text=text, command=command, font=(FONT, 9), borderwidth=0,
                         padx=8, pady=5, bg=PANEL, fg=FG, activebackground="#374456",
                         activeforeground=MINT, cursor="hand2")

    def line(self, box, key, caption, small=False, bold=False):
        row = tk.Frame(box, bg=BG)
        row.pack(fill="x", pady=4 if bold else 2)
        self.label(row, caption, FG if bold else MUTED, 9 if small else 10, bold).pack(side="left")
        self.values[key] = self.label(row, "—", MINT if bold else FG, 9 if small else 12 if bold else 10, bold)
        self.values[key].pack(side="right")

    def menu(self):
        user.SetForegroundWindow(ptr(self.tray.hwnd))
        self.menu_widget.tk_popup(*self.root.winfo_pointerxy())

    def position(self):
        self.root.update_idletasks()
        user.MonitorFromPoint.restype = ptr
        handle = user.MonitorFromPoint(w.POINT(*self.root.winfo_pointerxy()), 2)
        info = Monitor(c.sizeof(Monitor))
        user.GetMonitorInfoW(ptr(handle), c.byref(info))
        area = info.work
        x = max(area.left, area.right - self.root.winfo_reqwidth() - 12)
        y = max(area.top, area.bottom - self.root.winfo_reqheight() - 12)
        self.root.geometry(f"+{x}+{y}")

    def show(self):
        if self.busy:
            return
        self.refresh()
        self.position()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def expand(self):
        self.expanded = not self.expanded
        self.toggle.configure(text="－  실측 내역" if self.expanded else "＋  실측 내역")
        if self.expanded:
            self.more.pack(before=self.anchor, fill="x")
        else:
            self.more.pack_forget()
        self.position()

    def choose(self, _):
        self.selected = self.ids[self.choice.current()]
        self.refresh()

    def tick(self):
        if self.root.winfo_viewable() and not self.busy:
            self.refresh()
        self.root.after(5000, self.tick)

    def refresh(self):
        try:
            choices, d = dashboard(self.home, self.data, self.selected)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            choices, d = [], {}
        self.current = d
        self.ids = [None] + [i for i, _ in choices]
        self.choice["values"] = ["최근 활동 자동 선택"] + [t for _, t in choices]
        self.choice.current(self.ids.index(self.selected) if self.selected in self.ids else 0)
        if self.selected not in self.ids:
            self.selected = None
        used, window = d.get("used"), d.get("window")
        ratio = used/window if window and used is not None else None
        color = RED if d.get("warning") and used and used >= d["warning"] else GOLD if ratio and ratio >= .7 else MINT
        self.values["percent"].configure(fg=color)
        self.bar.delete("all")
        if ratio is not None:
            self.bar.create_rectangle(0, 0, max(self.bar.winfo_width(), self.bar.winfo_reqwidth()) * min(1, ratio),
                                      7, fill=color, width=0)
        fields = dict(chat=d.get("title", "신뢰 후 한 번 대화해 주세요"), size=number(used)+" / "+number(window),
                      percent=f"{ratio:.1%}" if ratio is not None else "측정 대기",
                      free=difference(window, used), limit=number(d.get("limit")), warning=number(d.get("warning")),
                      left=difference(d.get("limit"), used), time=d.get("time","—"), compact=d.get("compact","—"))
        for k,v in self.values.items():
            v.configure(text=fields[k] if k in fields else number(d.get("usage",{}).get(k)))
        self.settings.configure(state="normal" if window else "disabled")

    def configure(self):
        try:
            raw, old = read_setting(self.home)
        except (OSError, ValueError):
            messagebox.showerror("컨텍스트 알림", "설정 파일을 읽을 수 없습니다.", parent=self.root)
            return
        dialog = tk.Toplevel(self.root, bg=BG, padx=16, pady=14)
        dialog.title("자동 압축 기준")
        dialog.transient(self.root)
        dialog.attributes("-topmost", True)
        dialog.resizable(False, False)
        window = self.current["window"]
        self.label(dialog, "사용자 전체 설정  ·  토큰", FG, 11, True).pack(anchor="w")
        self.label(dialog, f"자동 또는 10,000 ~ {window:,} 사이의 정수", MUTED).pack(anchor="w")
        field = ttk.Combobox(dialog, values=["자동"]+[str(x) for x in (100000,150000,200000,300000,400000) if x<=window])
        field.set(str(old) if old is not None else "자동")
        field.pack(fill="x", pady=10)
        self.label(dialog, "자동은 사용자 지정값을 제거합니다.\n프로젝트 설정과 모델 한도에 따라 달라질 수 있습니다.", MUTED, 9).pack()
        def apply():
            value = field.get().strip()
            if value != "자동" and not (value.isascii() and value.isdigit() and len(value)<=10 and 10000<=int(value)<=window):
                messagebox.showerror("범위 확인", "범위 안의 숫자만 입력하세요.", parent=dialog)
                return
            if not messagebox.askyesno("설정 변경", f"모든 프로젝트의 사용자 기본값을 변경할까요?\n{old or '자동'} → {value}\n낮은 값은 더 잦은 압축을 유발할 수 있습니다.\n현재 채팅에는 즉시 적용되지 않을 수 있습니다.", parent=dialog, default="no"):
                return
            try:
                save_setting(self.home, raw, None if value=="자동" else int(value), window)
            except (ValueError, OSError):
                messagebox.showerror("저장 실패", "설정 파일과 권한을 확인하고 다시 열어 주세요.", parent=dialog)
                return
            messagebox.showinfo("저장 완료", "새 채팅에서 확인하세요. 필요하면 Codex를 다시 시작하세요.", parent=dialog)
            dialog.destroy()
        self.button(dialog, "변경 검토", apply).pack(fill="x", pady=8)
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        dialog.update_idletasks()
        dialog.geometry(f"+{self.root.winfo_rootx()}+{self.root.winfo_rooty()}")
        dialog.grab_set()
        self.busy = True
        self.root.wait_window(dialog)
        self.busy = False
        self.refresh()


if __name__ == "__main__":
    user.SetProcessDPIAware()
    root = tk.Tk()
    home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
    data = home / "plugins/data/context-notifier-context-notifier-local"
    try:
        app = Popup(root, home, data)
        app.show()
        try:
            root.mainloop()
        finally:
            app.tray.close()
    except Exception as exc:
        messagebox.showerror("컨텍스트 알림", str(exc), parent=root)

