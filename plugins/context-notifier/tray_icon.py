"""Windows notification area adapter, using a private invisible message window."""
import ctypes as c
from ctypes import wintypes as w
import math

user, shell, kernel = c.windll.user32, c.windll.shell32, c.windll.kernel32
ptr = c.c_void_p
proc = c.WINFUNCTYPE(c.c_ssize_t, ptr, w.UINT, w.WPARAM, w.LPARAM)
CALLBACK = 0x8001
LEFT, RIGHT = 0x202, 0x205


class IconData(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('hwnd', ptr), ('uid', w.UINT), ('flags', w.UINT),
                ('message', w.UINT), ('icon', ptr), ('tip', c.c_wchar * 128),
                ('state', w.DWORD), ('mask', w.DWORD), ('info', c.c_wchar * 256),
                ('version', w.UINT), ('title', c.c_wchar * 64), ('infoflags', w.DWORD),
                ('guid', c.c_byte * 16), ('balloon', ptr)]


class Identity(c.Structure):
    _fields_ = [('size', w.DWORD), ('hwnd', ptr), ('uid', w.UINT), ('guid', c.c_byte * 16)]


user.CreateWindowExW.restype = ptr
user.CreateIcon.restype = ptr
user.CallWindowProcW.argtypes = [ptr, ptr, w.UINT, w.WPARAM, w.LPARAM]
user.CallWindowProcW.restype = c.c_ssize_t
set_proc = getattr(user, "SetWindowLongPtrW", user.SetWindowLongW)
set_proc.argtypes = [ptr, c.c_int, ptr]
set_proc.restype = ptr
kernel.CreateMutexW.restype = ptr


def icon():
    # Mint C-shaped gauge with an amber indicator on a graphite disc.
    pixels = bytearray()
    for y in reversed(range(32)):
        for x in range(32):
            r = math.hypot(x - 15.5, y - 15.5)
            color = (36, 32, 26, 255) if r <= 16 else (0, 0, 0, 0)
            if 8 < r < 13 and (x < 16 or abs(y - 16) > 4):
                color = (183, 224, 91, 255)
            if math.hypot(x - 22, y - 16) < 3.5:
                color = (90, 182, 255, 255)
            pixels.extend(color)
    return user.CreateIcon(None, 32, 32, 1, 32, bytes(128), bytes(pixels))


class Tray:
    def __init__(self, root, show, menu, name="ContextNotifier.Tray"):
        self.lock = kernel.CreateMutexW(None, False, "Local\\" + name)
        if kernel.GetLastError() == 183:
            prior = user.FindWindowW("Static", name)
            if prior:
                user.PostMessageW(prior, CALLBACK, 1, LEFT)
            raise SystemExit
        self.pending = None
        self.root = root
        self.show = show
        self.menu = menu
        self.created = user.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user.CreateWindowExW(0, "Static", name, 0, 0, 0, 0, 0, None, None, None, None)
        self.callback = proc(self.receive)
        self.original = set_proc(self.hwnd, -4, self.callback)
        if not self.original:
            raise c.WinError()
        self.data = IconData(c.sizeof(IconData), self.hwnd, 1, 7, CALLBACK, icon(), "컨텍스트 알림 · 클릭해서 상세 보기")
        if not self.data.icon or not shell.Shell_NotifyIconW(0, c.byref(self.data)):
            raise c.WinError()

        # Never re-enter Tcl from a Win32 window procedure.
        root.after(100, self.dispatch)

    def dispatch(self):
        action, self.pending = self.pending, None
        if action:
            action()
        self.root.after(100, self.dispatch)

    def bounds(self):
        target = Identity(c.sizeof(Identity), self.hwnd, 1)
        rect = w.RECT()
        if shell.Shell_NotifyIconGetRect(c.byref(target), c.byref(rect)) == 0:
            return rect

    def receive(self, hwnd, msg, wp, lp):
        if msg == CALLBACK:
            if lp == LEFT:
                self.pending = self.show
            elif lp == RIGHT:
                self.pending = self.menu
            return 0
        if msg == self.created:
            shell.Shell_NotifyIconW(0, c.byref(self.data))
            return 0
        return user.CallWindowProcW(self.original, hwnd, msg, wp, lp)

    def close(self):
        shell.Shell_NotifyIconW(2, c.byref(self.data))
        user.DestroyIcon(ptr(self.data.icon))
        set_proc(self.hwnd, -4, self.original)
        user.DestroyWindow(ptr(self.hwnd))
        kernel.CloseHandle(ptr(self.lock))

