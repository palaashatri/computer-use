"""Thin ctypes layer over Win32: DPI, monitors, windows, input injection, user-takeover guard."""
import ctypes
import os
import threading
import time
from ctypes import wintypes as W

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
# Tag stamped on everything we inject, so the guard never mistakes it for the user.
OUR_TAG = 0x57435531


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD),
                ("dwFlags", W.DWORD), ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.GetForegroundWindow.restype = W.HWND
user32.CallNextHookEx.argtypes = [W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.MapVirtualKeyW.restype = W.UINT


def set_dpi_aware():
    """Without this, coordinates are silently virtualised on scaled displays and clicks miss."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


# ---------------------------------------------------------------- monitors / windows

def monitors():
    """Monitor rects (left, top, right, bottom); primary first."""
    found = []
    proc_type = ctypes.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)

    def cb(handle, _dc, _rect, _l):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        user32.GetMonitorInfoW(W.HANDLE(handle), ctypes.byref(info))
        r = info.rcMonitor
        found.append((not info.dwFlags & 1, (r.left, r.top, r.right, r.bottom)))
        return True

    user32.EnumDisplayMonitors(None, None, proc_type(cb), 0)
    return [rect for _, rect in sorted(found)]


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(W.HWND(hwnd))
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(W.HWND(hwnd), buf, n + 1)
    return buf.value


def window_rect(hwnd):
    r = W.RECT()
    user32.GetWindowRect(W.HWND(hwnd), ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def foreground():
    return user32.GetForegroundWindow() or 0


def list_windows():
    out = []
    proc_type = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(hwnd, _l):
        if not user32.IsWindowVisible(W.HWND(hwnd)):
            return True
        cloaked = W.DWORD(0)
        dwmapi.DwmGetWindowAttribute(W.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        title = window_title(hwnd)
        if title and not cloaked.value and title != "Program Manager":
            out.append((hwnd, title))
        return True

    user32.EnumWindows(proc_type(cb), 0)
    return out


def monitor_index_for(hwnd, mons):
    l, t, r, b = window_rect(hwnd)
    cx, cy = (l + r) // 2, (t + b) // 2
    for i, (ml, mt, mr, mb) in enumerate(mons):
        if ml <= cx < mr and mt <= cy < mb:
            return i
    return 0


def focus_window(query):
    """Bring the first window whose title contains `query` to the front. Returns its title."""
    matches = [(h, t) for h, t in list_windows() if query.lower() in t.lower()]
    if not matches:
        raise ValueError(f"no visible window with title containing {query!r}")
    hwnd, title = matches[0]
    if user32.IsIconic(W.HWND(hwnd)):
        user32.ShowWindow(W.HWND(hwnd), 9)  # SW_RESTORE
    # Windows only lets a process steal focus right after it has produced input; a bare Alt tap qualifies.
    _send([_key(0x12, 0, 0), _key(0x12, 0, 2)])
    user32.SetForegroundWindow(W.HWND(hwnd))
    user32.BringWindowToTop(W.HWND(hwnd))
    time.sleep(0.15)
    if foreground() != hwnd:
        raise RuntimeError(f"Windows refused to focus {title!r}; click it in the taskbar instead")
    return title


def _is_elevated(pid):
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return True
    token = W.HANDLE()
    try:
        if not advapi32.OpenProcessToken(W.HANDLE(handle), 0x8, ctypes.byref(token)):
            return True
        value, size = W.DWORD(), W.DWORD()
        advapi32.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size))
        kernel32.CloseHandle(token)
        return bool(value.value)
    finally:
        kernel32.CloseHandle(W.HANDLE(handle))


def foreground_blocks_input():
    """True when the active window runs as admin and we don't: Windows drops our input silently."""
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(W.HWND(foreground()), ctypes.byref(pid))
    if not pid.value:
        return False
    return _is_elevated(pid.value) and not _is_elevated(os.getpid())


# ---------------------------------------------------------------- input

def _send(events):
    arr = (INPUT * len(events))(*events)
    if user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)) != len(events):
        raise RuntimeError("Windows rejected the input (locked screen, UAC prompt or admin window?)")


def _mouse(flags, dx=0, dy=0, data=0):
    return INPUT(type=0, u=_INPUTUNION(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, OUR_TAG)))


def _key(vk, scan, flags):
    return INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, OUR_TAG)))


def cursor_pos():
    p = W.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def move(x, y):
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    nx = ((x - vx) * 65536 + vw // 2) // vw
    ny = ((y - vy) * 65536 + vh // 2) // vh
    _send([_mouse(0x0001 | 0x8000 | 0x4000, nx, ny)])  # MOVE | ABSOLUTE | VIRTUALDESK


_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


def button(name, down):
    _send([_mouse(_BUTTONS[name][0 if down else 1])])


def click(x, y, name="left", count=1):
    move(x, y)
    time.sleep(0.02)
    for _ in range(count):
        button(name, True)
        button(name, False)
        time.sleep(0.03)


def drag(x1, y1, x2, y2):
    move(x1, y1)
    button("left", True)
    try:
        for i in range(1, 13):
            move(x1 + (x2 - x1) * i // 12, y1 + (y2 - y1) * i // 12)
            time.sleep(0.012)
    finally:
        button("left", False)


def scroll(direction, notches):
    horizontal = direction in ("left", "right")
    sign = 1 if direction in ("up", "right") else -1
    for _ in range(notches):
        _send([_mouse(0x1000 if horizontal else 0x0800, data=sign * 120)])
        time.sleep(0.01)


VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "super": 0x5B,
    "cmd": 0x5B, "capslock": 0x14, "printscreen": 0x2C, "apps": 0x5D,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
_EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}


def vk_for(name):
    low = name.lower()
    if low in VK:
        return VK[low]
    if len(name) == 1:
        code = user32.VkKeyScanW(ctypes.c_wchar(low)) & 0xFF
        if code != 0xFF:
            return code
    raise ValueError(f"unknown key {name!r}")


def key_event(vk, down):
    flags = (0 if down else 2) | (1 if vk in _EXTENDED else 0)
    _send([_key(vk, user32.MapVirtualKeyW(vk, 0), flags)])


def chord(combo):
    codes = [vk_for(k) for k in (combo.split("+") if combo != "+" else ["+"])]
    pressed = []
    try:
        for c in codes:
            key_event(c, True)
            pressed.append(c)
    finally:
        for c in reversed(pressed):
            key_event(c, False)


def type_text(text, should_abort=lambda: False):
    text = text.replace("\r\n", "\n")
    for i, ch in enumerate(text):
        if should_abort():
            return i
        if ch == "\n":
            chord("enter")
        elif ch == "\t":
            chord("tab")
        else:
            data = ch.encode("utf-16-le")
            events = []
            for j in range(0, len(data), 2):
                unit = int.from_bytes(data[j:j + 2], "little")
                events += [_key(0, unit, 4), _key(0, unit, 4 | 2)]
            _send(events)
        if i % 8 == 7:
            time.sleep(0.005)
    return len(text)


# ---------------------------------------------------------------- user takeover guard

class Guard:
    """Low-level hooks that watch for *physical* input while the agent acts.

    Any real mouse movement, click or key press sets `interrupted`; Esc twice within a
    second sets `stop_requested`. Injected events carry OUR_TAG and are ignored.
    """

    # pixels of hand movement before we treat it as a takeover; WCU_POINTER_TOLERANCE=assistive raises it for
    # gamepads, head pointers and other assistive pointers whose drift is not a takeover (clicks and keys still are)
    MOVE_THRESHOLD = 400 if os.environ.get("WCU_POINTER_TOLERANCE") == "assistive" else 40

    def __init__(self):
        self.interrupted = None
        self.stop_requested = False
        self._ready = threading.Event()
        self._tid = None
        self._travel = 0
        self._last = None
        self._last_esc = 0.0
        self._armed_at = 0.0

    def __enter__(self):
        self._armed_at = time.monotonic() + 0.25  # ignore the tail of the keystroke that launched us
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(2)
        return self

    def __exit__(self, *exc):
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT

    def on_event(self, kind, injected, vk=0, pos=None):
        if injected or time.monotonic() < self._armed_at:
            return
        if kind == "move":
            if self._last:
                self._travel += abs(pos[0] - self._last[0]) + abs(pos[1] - self._last[1])
            self._last = pos
            if self._travel > self.MOVE_THRESHOLD:
                self.interrupted = self.interrupted or "you moved the mouse"
        elif kind == "button":
            self.interrupted = self.interrupted or "you clicked"
        elif kind == "key":
            if vk == 0x1B:
                now = time.monotonic()
                if now - self._last_esc < 1.0:
                    self.stop_requested = True
                self._last_esc = now
            self.interrupted = self.interrupted or "you pressed a key"

    def _run(self):
        hook_type = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)

        class MSLL(ctypes.Structure):
            _fields_ = [("pt", W.POINT), ("mouseData", W.DWORD), ("flags", W.DWORD),
                        ("time", W.DWORD), ("extra", ULONG_PTR)]

        class KBLL(ctypes.Structure):
            _fields_ = [("vk", W.DWORD), ("scan", W.DWORD), ("flags", W.DWORD),
                        ("time", W.DWORD), ("extra", ULONG_PTR)]

        def mouse_proc(code, wp, lp):
            if code >= 0:
                s = MSLL.from_address(lp)
                injected = s.extra == OUR_TAG
                if wp == 0x0200:
                    self.on_event("move", injected, pos=(s.pt.x, s.pt.y))
                elif wp in (0x0201, 0x0204, 0x0207, 0x020A):
                    self.on_event("button", injected)
            return user32.CallNextHookEx(None, code, wp, lp)

        def key_proc(code, wp, lp):
            if code >= 0 and wp in (0x0100, 0x0104):  # key down only
                s = KBLL.from_address(lp)
                self.on_event("key", s.extra == OUR_TAG, vk=s.vk)
            return user32.CallNextHookEx(None, code, wp, lp)

        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hook_type, W.HINSTANCE, W.DWORD]
        user32.SetWindowsHookExW.restype = W.HHOOK
        mp, kp = hook_type(mouse_proc), hook_type(key_proc)
        hooks = [user32.SetWindowsHookExW(14, mp, None, 0), user32.SetWindowsHookExW(13, kp, None, 0)]
        self._tid = kernel32.GetCurrentThreadId()
        msg = W.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in hooks:
            user32.UnhookWindowsHookEx(h)
