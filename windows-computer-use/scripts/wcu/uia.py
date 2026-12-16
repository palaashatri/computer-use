"""UI Automation: the Windows accessibility tree, fetched in one cached cross-process call."""
import comtypes
import comtypes.client

_uia = None
_mod = None

TYPES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link",
    50006: "image", 50007: "listitem", 50008: "list", 50009: "menu", 50011: "menuitem",
    50013: "radio", 50015: "slider", 50016: "spinner", 50019: "tab", 50020: "text",
    50024: "treeitem", 50025: "custom", 50026: "group", 50029: "dataitem", 50030: "document",
    50031: "splitbutton", 50032: "window", 50033: "pane", 50035: "header", 50036: "table",
}
INTERACTIVE = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio",
               "slider", "spinner", "tab", "treeitem", "dataitem", "splitbutton", "document"}

_P = {"type": 30003, "name": 30005, "focus": 30008, "focusable": 30009, "enabled": 30010,
      "password": 30019, "value": 30045, "rid": 30000}


def _client():
    global _uia, _mod
    if _uia is None:
        comtypes.CoInitialize()
        _mod = comtypes.client.GetModule("UIAutomationCore.dll")
        _uia = comtypes.client.CreateObject(_mod.CUIAutomation, interface=_mod.IUIAutomation)
    return _uia


def _info(el, get):
    kind = TYPES.get(get(el, _P["type"]), "other")
    rect = el.CurrentBoundingRectangle if get is _current else el.CachedBoundingRectangle
    password = bool(get(el, _P["password"]))
    value = "" if password else (get(el, _P["value"]) or "")
    return {
        "type": kind,
        "rid": list(get(el, _P["rid"]) or []) if get is _cached else [],
        "name": " ".join(str(get(el, _P["name"]) or "").split())[:80],
        "value": " ".join(str(value).split())[:60],
        "rect": [rect.left, rect.top, rect.right, rect.bottom],
        "password": password,
        "focused": bool(get(el, _P["focus"])),
        "focusable": bool(get(el, _P["focusable"])),
        "enabled": bool(get(el, _P["enabled"])),
    }


def _current(el, prop):
    return el.GetCurrentPropertyValue(prop)


def _cached(el, prop):
    return el.GetCachedPropertyValue(prop)


def elements(hwnd, clip, limit=120):
    """Visible, useful elements of a window, clipped to the `clip` rect (screen pixels)."""
    try:
        uia = _client()
        request = uia.CreateCacheRequest()
        for prop in list(_P.values()) + [30001]:
            request.AddProperty(prop)
        on_screen = uia.CreatePropertyCondition(30022, False)
        found = uia.ElementFromHandle(hwnd).FindAllBuildCache(4, on_screen, request)  # descendants
        out = []
        for i in range(min(found.Length, 1500)):
            info = _info(found.GetElement(i), _cached)
            l, t, r, b = info["rect"]
            cx, cy = (l + r) // 2, (t + b) // 2
            if r - l < 3 or b - t < 3 or not (clip[0] <= cx < clip[2] and clip[1] <= cy < clip[3]):
                continue
            useful = info["type"] in INTERACTIVE or info["focusable"] and info["name"]
            if useful or info["type"] == "text" and info["name"]:
                out.append(info)
        # Typing targets first: in ribbon-heavy apps the page itself would otherwise be cut off.
        out.sort(key=lambda e: 0 if e["type"] in ("document", "edit") else 2 if e["type"] == "text" else 1)
        return out[:limit]
    except (comtypes.COMError, OSError, ValueError):
        return []  # some apps expose nothing; the screenshot still works


def at_point(x, y):
    try:
        uia = _client()
        point = _mod.tagPOINT(x, y)
        return _info(uia.ElementFromPoint(point), _current)
    except (comtypes.COMError, OSError, ValueError):
        return None


def focused():
    try:
        return _info(_client().GetFocusedElement(), _current)
    except (comtypes.COMError, OSError, ValueError):
        return None
