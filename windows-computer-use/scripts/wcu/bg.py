"""Locked background mode: work inside one window while the user keeps the mouse, keyboard and focus.

Nothing here calls SendInput, SetCursorPos or SetFocus. Controls are driven through UI Automation
patterns, with window messages posted straight to the target as a second route. If neither works the
action fails; it never falls back to the real pointer.
"""
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes as W

from PIL import Image

from . import win

user32 = win.user32
gdi32 = ctypes.WinDLL("gdi32")
for fn, res, args in [
    (user32.GetWindowDC, W.HDC, [W.HWND]), (user32.ReleaseDC, ctypes.c_int, [W.HWND, W.HDC]),
    (user32.PrintWindow, W.BOOL, [W.HWND, W.HDC, W.UINT]), (user32.GetWindow, W.HWND, [W.HWND, W.UINT]),
    (user32.ChildWindowFromPointEx, W.HWND, [W.HWND, W.POINT, W.UINT]),
    (user32.PostMessageW, W.BOOL, [W.HWND, W.UINT, W.WPARAM, W.LPARAM]),
    (gdi32.CreateCompatibleDC, W.HDC, [W.HDC]), (gdi32.CreateCompatibleBitmap, W.HBITMAP, [W.HDC, ctypes.c_int, ctypes.c_int]),
    (gdi32.SelectObject, W.HGDIOBJ, [W.HDC, W.HGDIOBJ]), (gdi32.DeleteObject, W.BOOL, [W.HGDIOBJ]),
    (gdi32.DeleteDC, W.BOOL, [W.HDC]),
]:
    fn.restype, fn.argtypes = res, args


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


gdi32.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p, W.UINT]


def _lock_file():
    from . import screen
    return os.path.join(screen.HOME, "lock.json")


def _pid(hwnd):
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(W.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def load():
    try:
        with open(_lock_file(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(data):
    os.makedirs(os.path.dirname(_lock_file()), exist_ok=True)
    with open(_lock_file(), "w", encoding="utf-8") as f:
        json.dump(data, f)


def may_raise():
    """Whether the user accepted routes that can pull the locked app over what they are doing."""
    return bool((load() or {}).get("allow_raise"))


def lock(query, allow_raise=False):
    """Lock onto one window. Every later command sees and touches only that process."""
    matches = [(h, t) for h, t in win.list_windows() if query.lower() in t.lower()]
    if not matches:
        raise ValueError(f"no visible window with title containing {query!r}")
    if len(matches) > 1:
        raise ValueError(f"{query!r} matches several windows, be more specific: "
                         + "; ".join(t for _, t in matches))
    hwnd, title = matches[0]
    _save({"hwnd": hwnd, "pid": _pid(hwnd), "title": title, "target": None, "allow_raise": allow_raise})
    return title


def unlock():
    try:
        os.remove(_lock_file())
    except OSError:
        pass


def browser(data=None):
    """The lock data when it points at a browser tab rather than a window, else None."""
    data = data or load()
    return data if data and "port" in data else None


def attach(port, query=""):
    """Lock onto a tab of a browser-engine app that has DevTools on `port`."""
    from . import cdp
    page = cdp.find_page(port, query)
    title = page.get("title") or page.get("url", "")
    _save({"port": port, "page": page["id"], "title": title, "target": None})
    return title


def current(data=None):
    """The window to act on: the locked one, or the dialog it has open."""
    data = data or load()
    hwnd = data["hwnd"]
    if not user32.IsWindow(W.HWND(hwnd)) or _pid(hwnd) != data["pid"]:
        raise RuntimeError(f"the locked window {data['title']!r} has closed; `unlock` or `lock` another")
    popup = user32.GetWindow(hwnd, 6)  # GW_ENABLEDPOPUP
    if popup and popup != hwnd and _pid(popup) == data["pid"] and user32.IsWindowVisible(popup):
        return popup
    return hwnd


def capture(hwnd):
    """Render a window's own content, even when other windows cover it."""
    if user32.IsIconic(W.HWND(hwnd)):
        raise RuntimeError("the locked window is minimised; ask the user to restore it (it can stay behind)")
    left, top, right, bottom = win.window_rect(hwnd)
    width, height = right - left, bottom - top
    window_dc = user32.GetWindowDC(hwnd)
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    old = gdi32.SelectObject(memory_dc, bitmap)
    try:
        if not user32.PrintWindow(hwnd, memory_dc, 2):  # PW_RENDERFULLCONTENT
            raise RuntimeError("this window refuses to be captured in the background")
        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
        pixels = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(memory_dc, bitmap, 0, height, pixels, ctypes.byref(header), 0)
    finally:
        gdi32.SelectObject(memory_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(hwnd, window_dc)
    return Image.frombuffer("RGB", (width, height), pixels.raw, "raw", "BGRX", 0, 1)


class Watch:
    """Same interface as win.Guard, without hooks: the user's own input is none of our business."""

    def __init__(self):
        self.interrupted = None
        self.stop_requested = False
        self._done = threading.Event()

    def __enter__(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._done.set()

    def _run(self):
        data = load()
        in_front = 0
        while data and not self._done.wait(0.05):
            keys = [user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x11, 0x12, 0x23)]
            if all(keys):  # Ctrl+Alt+End
                self.stop_requested = True
                self.interrupted = "you pressed Ctrl+Alt+End"
                continue
            # Sustained, so an app briefly raising itself after our own action does not count.
            in_front = in_front + 1 if data.get("hwnd") and win.foreground() == data["hwnd"] else 0
            if in_front >= 12:
                self.interrupted = self.interrupted or "you switched to the locked window"


# ---------------------------------------------------------------- driving controls

def _live_element(hwnd, rid):
    from . import uia
    client = uia._client()
    request = client.CreateCacheRequest()
    request.AddProperty(30000)
    request.AddProperty(30020)  # native window handle
    found = client.ElementFromHandle(hwnd).FindAllBuildCache(4, client.CreateTrueCondition(), request)
    for i in range(found.Length):
        element = found.GetElement(i)
        if list(element.GetCachedPropertyValue(30000) or []) == rid:
            return element
    return None


def _pattern(element, ident, interface):
    from . import uia
    try:
        raw = element.GetCurrentPattern(ident)
        return raw.QueryInterface(getattr(uia._mod, interface)) if raw else None
    except Exception:  # comtypes raises several unrelated types here
        return None


def _child_at(hwnd, sx, sy):
    """Deepest child of *this* window under a screen point, ignoring whatever covers it."""
    while True:
        point = W.POINT(sx, sy)
        user32.ScreenToClient(W.HWND(hwnd), ctypes.byref(point))
        child = user32.ChildWindowFromPointEx(hwnd, point, 0x1 | 0x2)  # skip invisible, disabled
        if not child or child == hwnd:
            return hwnd, (point.x & 0xFFFF) | ((point.y & 0xFFFF) << 16)
        hwnd = child


def _post(hwnd, message, wparam=0, lparam=0):
    if not user32.PostMessageW(hwnd, message, wparam, lparam):
        raise RuntimeError("the window rejected the message (it may run as administrator)")


_BUTTON_MESSAGES = {"left": (0x201, 0x202, 1), "right": (0x204, 0x205, 2), "middle": (0x207, 0x208, 0x10)}


def _place_in_edit(element, point):
    """Plain Windows edit boxes have no text interface; ask the control which character is there."""
    control = _native_control(element, "edit")
    if not control or _native_control(element, "rich"):
        return False
    spot = W.POINT(*point)
    user32.ScreenToClient(W.HWND(control), ctypes.byref(spot))
    lparam = (spot.x & 0xFFFF) | ((spot.y & 0xFFFF) << 16)
    found = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(W.HWND(control), 0x00D7, W.WPARAM(0), W.LPARAM(lparam),
                                      2, 2000, ctypes.byref(found)):  # EM_CHARFROMPOS
        return False
    index = found.value & 0xFFFF
    _post(control, 0x00B1, index, index)  # EM_SETSEL
    return True


def place_cursor(hwnd, element_info, point, count):
    """Put the text cursor at a screen point, or select the word/paragraph there.

    Posted clicks do not move the cursor in apps like Word, so this goes through UI Automation's
    text interface. Returns False when the control has none.
    """
    from . import uia
    live = _live_element(hwnd, element_info["rid"])
    if live is None:
        return False
    pattern = _pattern(live, 10014, "IUIAutomationTextPattern")
    if not pattern:
        return count == 1 and _place_in_edit(live, point)
    try:
        spot = pattern.RangeFromPoint(uia._mod.tagPOINT(*point))
        if count > 1:
            spot.ExpandToEnclosingUnit(2 if count == 2 else 4)  # word, paragraph
        spot.Select()
    except Exception:  # comtypes raises several unrelated types here
        return False
    return True


def activate(hwnd, element_info, point, button, count, aimed=False):
    """Click in the background. Returns how it was done. `aimed` means x y were given."""
    if aimed and button == "left" and element_info and element_info.get("rid") \
            and element_info["type"] in ("edit", "document") \
            and place_cursor(hwnd, element_info, point, count):
        element_info["placed"] = True  # type at the cursor from now on, not at the end
        return "cursor placed" if count == 1 else "text selected"
    if button == "left" and count == 1 and element_info and element_info.get("rid"):
        live = _live_element(hwnd, element_info["rid"])
        if live is not None:
            control = _native_control(live, "button")
            if control:  # measured: UI Automation's Invoke pulls some apps forward, this does not
                _post(control, 0x00F5)  # BM_CLICK
                return "button message"
            for ident, interface, method in [
                    (10000, "IUIAutomationInvokePattern", "Invoke"),
                    (10015, "IUIAutomationTogglePattern", "Toggle"),
                    (10010, "IUIAutomationSelectionItemPattern", "Select"),
                    (10005, "IUIAutomationExpandCollapsePattern", "Expand")] if may_raise() else []:
                pattern = _pattern(live, ident, interface)
                if pattern:
                    getattr(pattern, method)()
                    return method.lower()
            if element_info["type"] in ("edit", "document"):
                return "selected for typing"
    child, lparam = _child_at(hwnd, *point)
    down, up, mask = _BUTTON_MESSAGES[button]
    for i in range(count):
        _post(child, down + (2 if i else 0), mask, lparam)  # second press is *DBLCLK
        _post(child, up, 0, lparam)
    if may_raise():
        return "posted click; verify it took effect"
    return "posted click; verify it took effect (accessibility commands are off, they can take focus)"


def _native_control(element, kind):
    """The element's own HWND if its window class is of this kind ("edit", "button"), else None."""
    handle = element.GetCachedPropertyValue(30020)
    if not handle:
        return None
    name = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(W.HWND(handle), name, 128)
    return handle if kind in name.value.lower() else None


def _send_text(hwnd, message, wparam, text):
    buffer = ctypes.create_unicode_buffer(text)
    done = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(W.HWND(hwnd), message, W.WPARAM(wparam),
                                      ctypes.cast(buffer, ctypes.c_void_p), 2, 2000, ctypes.byref(done)):
        raise RuntimeError("the control did not accept the text (hung, or running as administrator)")


def set_text(hwnd, element_info, text, replace):
    live = _live_element(hwnd, element_info["rid"]) if element_info.get("rid") else None
    if live is not None:
        control = _native_control(live, "edit")
        if control and not user32.GetWindowLongW(W.HWND(control), -16) & 0x800:  # not ES_READONLY
            # Edit messages never activate the window; UI Automation's SetValue sometimes does.
            native = text.replace("\r\n", "\n").replace("\n", "\r\n")
            if replace:
                _send_text(control, 0x000C, 0, native)  # WM_SETTEXT
            else:
                if not element_info.get("placed"):
                    user32.PostMessageW(W.HWND(control), 0x00B1, 0x7FFFFFFF, 0x7FFFFFFF)  # caret to end
                _send_text(control, 0x00C2, 1, native)  # EM_REPLACESEL
            return "text sent to the control"
        value = may_raise() and _pattern(live, 10002, "IUIAutomationValuePattern")
        if value and not value.CurrentIsReadOnly and (replace or not element_info.get("placed")):
            value.SetValue(text if replace else value.CurrentValue + text)
            return "value set"
    if replace:
        raise RuntimeError("this control cannot be replaced in the background")
    l, t, r, b = element_info["rect"]
    child, _ = _child_at(hwnd, (l + r) // 2, (t + b) // 2)
    data = text.replace("\r\n", "\n").replace("\n", "\r").encode("utf-16-le")
    for i in range(0, len(data), 2):
        _post(child, 0x102, int.from_bytes(data[i:i + 2], "little"), 1)  # WM_CHAR
    return "posted characters; verify they arrived"


def post_key(hwnd, element_info, combo):
    if "+" in combo and combo != "+":
        raise RuntimeError("modifier shortcuts cannot be sent to a background window; "
                           "use the menu item or button instead")
    vk = win.vk_for(combo)
    if element_info:
        l, t, r, b = element_info["rect"]
        hwnd, _ = _child_at(hwnd, (l + r) // 2, (t + b) // 2)
    scan = user32.MapVirtualKeyW(vk, 0)
    extended = (1 << 24) if vk in win._EXTENDED else 0
    _post(hwnd, 0x100, vk, 1 | scan << 16 | extended)
    _post(hwnd, 0x101, vk, 1 | scan << 16 | extended | 0xC0000000)


def scroll(hwnd, element_info, point, direction, notches):
    if element_info and element_info.get("rid"):
        live = _live_element(hwnd, element_info["rid"])
        pattern = live is not None and may_raise() and _pattern(live, 10004, "IUIAutomationScrollPattern")
        if pattern:
            step = 4 if direction in ("down", "right") else 1  # small increment / decrement
            horizontal, vertical = (step, 2) if direction in ("left", "right") else (2, step)
            for _ in range(notches):
                pattern.Scroll(horizontal, vertical)  # 2 = no amount
            return "scrolled"
    child, _ = _child_at(hwnd, *point)
    delta = 120 if direction in ("up", "right") else -120
    screen_lparam = (point[0] & 0xFFFF) | ((point[1] & 0xFFFF) << 16)
    for _ in range(notches):
        _post(child, 0x20E if direction in ("left", "right") else 0x20A, (delta & 0xFFFF) << 16, screen_lparam)
        time.sleep(0.01)
    return "posted scroll; verify it took effect"


def drag(hwnd, start, end):
    child, lparam = _child_at(hwnd, *start)
    _post(child, 0x201, 1, lparam)
    for i in range(1, 13):
        point = W.POINT(start[0] + (end[0] - start[0]) * i // 12, start[1] + (end[1] - start[1]) * i // 12)
        user32.ScreenToClient(W.HWND(child), ctypes.byref(point))
        lparam = (point.x & 0xFFFF) | ((point.y & 0xFFFF) << 16)
        _post(child, 0x200, 1, lparam)
        time.sleep(0.012)
    _post(child, 0x202, 0, lparam)


def remember_target(element_info):
    data = load()
    data["target"] = element_info
    _save(data)
