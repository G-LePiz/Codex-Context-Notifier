"""Isolated Windows UIA reader. No input, clipboard, screenshots or logs."""
import ctypes as c
import os
import uuid
import time
from ctypes import wintypes as w
from pathlib import Path

P = c.c_void_p
user = c.WinDLL("user32")
kernel = c.WinDLL("kernel32")
ole = c.OleDLL("ole32")
auto = c.WinDLL("oleaut32")
auto.SysAllocString.argtypes = [c.c_wchar_p]
auto.SysAllocString.restype = P
dwm = c.WinDLL("dwmapi")
user.GetForegroundWindow.restype = P
kernel.OpenProcess.restype = P
ARIA, CLASS, NAME = 30102, 30012, 30005


def cloaked(hwnd):
    # A window on another virtual desktop can still have WS_VISIBLE.
    value = w.DWORD()
    result = dwm.DwmGetWindowAttribute(P(hwnd), 14, c.byref(value), c.sizeof(value))
    # If DWM does not know, retain the candidate for ambiguity checks.
    return result == 0 and bool(value.value)


_last_front = None


def codex_window():
    global _last_front
    windows = []
    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, _):
        h = P(hwnd)
        if not user.IsWindowVisible(h) or user.IsIconic(h):
            return True
        buf = c.create_unicode_buffer(1024)
        user.GetClassNameW(h,buf,len(buf))
        if buf.value != "Chrome_WidgetWin_1":
            return True
        pid = w.DWORD()
        user.GetWindowThreadProcessId(h,c.byref(pid))
        proc = P(kernel.OpenProcess(0x1000,False,pid))
        if proc:
            try:
                size = w.DWORD(len(buf))
                if kernel.QueryFullProcessImageNameW(proc,0,buf,c.byref(size)):
                    path = Path(buf.value.lower())
                    if (path.name in ("chatgpt.exe","codex.exe") and path.parent.name=="app"
                            and path.parent.parent.name.startswith("openai.codex_")
                            and path.parent.parent.parent.name=="windowsapps" and not cloaked(hwnd)):
                        windows.append(hwnd)
            finally:
                kernel.CloseHandle(proc)
        return True
    # Most polls happen while Codex is foreground. Apply the same checks
    # and recheck focus before skipping the full desktop enumeration.
    front = user.GetForegroundWindow()
    if front:
        visit(front, 0)
        if windows and user.GetForegroundWindow() == front:
            _last_front = front
            return front
        windows.clear()
    user.EnumWindows(visit,0)
    front = user.GetForegroundWindow()
    if front in windows:
        _last_front = front
        return front
    # Clicking the tray takes focus away from Codex. Do not substitute a
    # different visible window if the user's last Codex window was minimized.
    if _last_front in windows:
        return _last_front
    if _last_front and user.IsWindow(P(_last_front)) and user.IsIconic(P(_last_front)):
        return None
    _last_front = None
    return windows[0] if len(windows) == 1 else None


def guid(x):
    return c.create_string_buffer(uuid.UUID(x).bytes_le)


def invoke(p,index,*args,ret=c.HRESULT):
    if not p:
        raise ValueError()
    function = c.WINFUNCTYPE(ret,P,*[type(a) for a in args])
    return function(c.cast(p,c.POINTER(c.POINTER(P)))[0][index])(p,*args)


def get(p,index,*args):
    result=P()
    invoke(p,index,*args,c.pointer(result))
    return result


class Variant(c.Structure):
    _fields_=[('vt',c.c_ushort),('pad',c.c_ushort*3),('val',P),('etc',P)]


def prop(element,key,cached=True):
    value=Variant()
    # IUIAutomationElement.GetCachedPropertyValue / GetCurrentPropertyValue
    invoke(element,12 if cached else 10,c.c_int(key),c.pointer(value))
    try:
        return c.wstring_at(value.val) if value.vt==8 and value.val else ''
    finally:
        auto.VariantClear(c.byref(value))


def header_class(classes):
    return {"text-conversation-title","conversation-header-control"} <= set(classes.split())


def visible(element):
    value=Variant()
    invoke(element,10,c.c_int(30022),c.pointer(value))  # UIA_IsOffscreenPropertyId
    try:
        return value.vt==11 and not value.val
    finally:
        auto.VariantClear(c.byref(value))


def active_row(element):
    if header_class(prop(element,CLASS,False)):
        title=prop(element,NAME,False)
        if title and len(title)<=512 and visible(element) and title==prop(element,NAME,False) and visible(element):
            return {"header":title}
        return None
    if 'current=page' not in prop(element,ARIA,False).split(';'):
        return None
    classes=prop(element,CLASS,False)
    if 'sidebar-item' not in classes.split() or 'sidebar-thread-selected' not in classes:
        return None
    title=prop(element,NAME,False)
    if (title and len(title)<=512 and visible(element)
            and 'current=page' in prop(element,ARIA,False).split(';')
            and title==prop(element,NAME,False)):
        return title


def candidate_condition(api,objects):
    # Filter inside UIA before marshaling elements from a long conversation.
    # MatchSubstring is only a prefilter. Recheck classes, visibility,
    # selected state and ambiguous results in find_row.
    children=[]
    try:
        for token in ("text-conversation-title","sidebar-thread-selected"):
            value=Variant()
            value.vt=8  # VT_BSTR
            value.val=auto.SysAllocString(token)
            if not value.val:
                raise ValueError("BSTR allocation")
            try:
                # IUIAutomation::CreatePropertyConditionEx, MatchSubstring
                child=get(api,24,c.c_int(CLASS),value,c.c_int(2))
                objects.append(child)
                children.append(child)
            finally:
                auto.VariantClear(c.byref(value))
        return get(api,28,*children)  # CreateOrCondition
    except (OSError,ValueError):
        return get(api,21)  # CreateTrueCondition on older UIA versions


def find_row(api,hwnd):
    objects=[]
    try:
        root=get(api,6,P(hwnd))
        objects.append(root)
        condition=candidate_condition(api,objects)
        objects.append(condition)
        cache=get(api,20)
        objects.append(cache)
        for key in (ARIA,CLASS):
            invoke(cache,3,c.c_int(key))
        items=get(root,8,c.c_int(4),condition,cache)
        objects.append(items)
        count=c.c_int()
        invoke(items,3,c.pointer(count))
        if not 0<count.value<=15000:
            return None
        selected=header=None
        ambiguous=False
        for index in range(count.value):
            element=get(items,4,c.c_int(index))
            try:
                classes=prop(element,CLASS)
                if header_class(classes) and visible(element):
                    if header is not None:
                        return None
                    header=index
                if 'sidebar-thread-selected' not in classes or 'sidebar-item' not in classes.split():
                    continue
                if 'current=page' not in prop(element,ARIA).split(';') or not visible(element):
                    continue
                if selected is not None:
                    ambiguous=True
                selected=index
            finally:
                if element:
                    invoke(element,2,ret=c.c_ulong)
        if header is not None:
            return get(items,4,c.c_int(header))
        if selected is not None and not ambiguous:
            return get(items,4,c.c_int(selected))
    finally:
        for obj in reversed(objects):
            if obj:
                invoke(obj,2,ret=c.c_ulong)


class Selection:
    def __init__(self,api):
        self.api=api
        self.row=None
        self.miss="window"

    def clear(self):
        if self.row:
            invoke(self.row,2,ret=c.c_ulong)
            self.row=None

    def prime(self):
        # Keep only a short-lived header handle. A sidebar observation made
        # before the request must never outrank a newly visible header.
        hwnd = codex_window()
        if not hwnd:
            return
        try:
            self.row = find_row(self.api, hwnd)
            if not self.row or hwnd != codex_window() or not header_class(prop(self.row, CLASS, False)):
                self.clear()
                return
            self.hwnd = hwnd
            self.expires = time.monotonic() + 6
        except (OSError, ValueError):
            self.clear()

    def observed(self, hwnd, title):
        # A second read of the same cached UIA node is not independent
        # confirmation. React can leave the old heading visible in the UIA
        # tree after navigation. Re-enumerate once per changed heading, then
        # resume the usual warm path for stable headings.
        key = (hwnd, title.get("header")) if isinstance(title, dict) else None
        if key and key != getattr(self, "_heading", None):
            self._recheck = key
        elif key and key == getattr(self, "_recheck", None):
            self._recheck = None
        self._heading = key
        return title

    def read(self):
        hwnd=codex_window()
        self.miss="window"
        if self.row and hwnd==self.hwnd and time.monotonic()<self.expires:
            try:
                title=active_row(self.row)
                if title and hwnd==codex_window():
                    if not isinstance(title, dict) or (hwnd, title.get("header")) != getattr(self, "_recheck", None):
                        return self.observed(hwnd, title)
            except (OSError,ValueError):
                pass
        self.clear()
        if not hwnd:
            return None
        # During a React update a single element can disappear halfway through
        # enumeration. Retry once on the same window, never on ambiguity.
        started=time.monotonic()
        for attempt in range(2):
            try:
                self.row=find_row(self.api,hwnd)
                self.hwnd=hwnd
                if not self.row:
                    self.miss="element"
                    return None
                title=active_row(self.row)
                if hwnd!=codex_window():
                    self.clear()
                    return None
                if not title:
                    self.clear()
                    self.miss="element"
                    return None
                self.expires=time.monotonic()+(15 if isinstance(title,dict) else 3)
                return self.observed(hwnd, title)
            except (OSError,ValueError):
                self.clear()
                if hwnd!=codex_window():
                    return None
                if attempt or time.monotonic()-started>.5:
                    self.miss="uia"
                    return None


def serve():
    import json,sys
    ole.CoInitializeEx(None,0)
    api=P()
    state=Selection(api)
    try:
        ole.CoCreateInstance(guid('ff48dba4-60ef-4201-aa87-54103eef594e'),None,1,
                             guid('30cbe57d-d9d0-452a-ab13-7ac5ac4825ee'),c.byref(api))
        if os.environ.get("CONTEXT_NOTIFIER_UI_PRIME")=="1":
            state.prime()
        for line in sys.stdin.buffer:
            if line!=b"read\n":
                break
            try:
                result=state.read()
                # Do not multiply the same-window retry in the supervising reader.
                miss="uia_exhausted" if state.miss=="uia" else state.miss
                print(json.dumps(result or {"miss":miss},ensure_ascii=True),flush=True)
            except (OSError,ValueError,TypeError,AttributeError):
                state.clear()
                print('{"miss":"uia"}',flush=True)
    finally:
        state.clear()
        if api:
            invoke(api,2,ret=c.c_ulong)
        ole.CoUninitialize()


if __name__=="__main__" and os.environ.get("CONTEXT_NOTIFIER_UI_PIPE")=="1" and c.sizeof(P)==8:
    serve()
