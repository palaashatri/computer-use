"""Drive browser-engine apps (Edge, Chrome, Electron) over the DevTools protocol.

The page receives real mouse and keyboard events without the Windows pointer or focus being involved,
so this works behind a game, or with no window at all. Standard library only.
"""
import base64
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import time
import urllib.parse
import urllib.request

from PIL import Image

PROFILE = os.path.join(os.path.expanduser("~"), ".wcu", "browser-profile")
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class WebSocket:
    """Just enough RFC 6455 to talk to a DevTools endpoint on this machine."""

    def __init__(self, url, timeout=15):
        parts = urllib.parse.urlsplit(url)
        if parts.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError("refusing a DevTools endpoint that is not on this machine")
        self.sock = socket.create_connection((parts.hostname, parts.port), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {parts.path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        self.stream = self.sock.makefile("rb")
        status = self.stream.readline()
        if b" 101 " not in status:
            raise RuntimeError(f"DevTools refused the connection: {status.decode(errors='replace').strip()}")
        while self.stream.readline() not in (b"\r\n", b""):
            pass

    def _frame(self, opcode, payload):
        size = len(payload)
        header = bytes([0x80 | opcode])
        if size < 126:
            header += bytes([0x80 | size])
        elif size < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", size)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", size)
        mask = os.urandom(4)
        repeated = (mask * (size // 4 + 1))[:size]
        masked = (int.from_bytes(payload, "big") ^ int.from_bytes(repeated, "big")).to_bytes(size, "big") \
            if size else b""
        self.sock.sendall(header + mask + masked)

    def send(self, text):
        self._frame(1, text.encode())

    def _read(self, count):
        data = self.stream.read(count)
        if len(data) != count:
            raise RuntimeError("the browser closed the connection")
        return data

    def receive(self):
        message = b""
        while True:
            first, second = self._read(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(size)
            opcode = first & 0x0F
            if opcode == 8:
                raise RuntimeError("the browser closed the connection")
            if opcode == 9:
                self._frame(10, payload)
                continue
            if opcode == 10:
                continue
            message += payload
            if first & 0x80:
                return message.decode("utf-8", "replace")

    def close(self):
        self.stream.close()
        self.sock.close()


def _http(port, path):
    try:
        with _NO_PROXY.open(f"http://127.0.0.1:{port}{path}", timeout=3) as response:
            return json.load(response)
    except (OSError, ValueError):
        raise RuntimeError(f"nothing is answering DevTools on port {port}; is the app still running "
                           "with --remote-debugging-port?")


def pages(port):
    return [t for t in _http(port, "/json/list") if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]


def find_page(port, query=""):
    matches = [p for p in pages(port) if query.lower() in (p.get("title", "") + " " + p.get("url", "")).lower()]
    if not matches:
        raise RuntimeError(f"no page matching {query!r} on port {port}")
    return matches[0]


class Page:
    def __init__(self, data):
        target = next((p for p in pages(data["port"]) if p["id"] == data["page"]), None)
        if not target:
            raise RuntimeError("the attached tab has closed; `unlock` and attach again")
        self.title = target.get("title", "")
        self.socket = WebSocket(target["webSocketDebuggerUrl"])
        self.number = 0
        self.dialogs = []  # messages of alert/confirm boxes we dismissed
        self.call("Page.enable")
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.socket.close()

    def _send(self, method, params):
        self.number += 1
        self.socket.send(json.dumps({"id": self.number, "method": method, "params": params}))
        return self.number

    def call(self, method, **params):
        wanted = self._send(method, params)
        while True:
            reply = json.loads(self.socket.receive())
            if reply.get("method") == "Page.javascriptDialogOpening":
                # A dialog freezes the page. Dismissing is the answer that commits to nothing.
                self.dialogs.append(reply["params"].get("message", ""))
                self._send("Page.handleJavaScriptDialog", {"accept": False})
            elif reply.get("id") == wanted:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error'].get('message')}")
                return reply.get("result", {})

    def js(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError("the page script failed: " + result["exceptionDetails"].get("text", ""))
        return result["result"].get("value")

    def viewport(self):
        """CSS pixel size of the visible page. All coordinates are in these units."""
        view = self.call("Page.getLayoutMetrics")["cssVisualViewport"]
        return [0, 0, int(view["clientWidth"]), int(view["clientHeight"])]

    def screenshot(self):
        data = self.call("Page.captureScreenshot", format="jpeg", quality=80)["data"]
        image = Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")
        size = tuple(self.viewport()[2:])
        return image if image.size == size else image.resize(size, Image.LANCZOS)

    # ---- reading the page

    def elements(self, limit=150):
        return self.js(f"({_DESCRIBE}).list({limit})") or []

    def at_point(self, x, y):
        return self.js(f"({_DESCRIBE}).at({x}, {y})")

    def focused(self):
        return self.js(f"({_DESCRIBE}).focused()")

    def contains(self, text):
        return self.js("(document.title + ' ' + (document.body ? document.body.innerText : ''))"
                       f".toLowerCase().includes({json.dumps(text.lower())})")

    # ---- input

    def mouse(self, kind, x, y, button="none", **extra):
        self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, **extra)

    def click(self, x, y, button="left", count=1):
        self.mouse("mouseMoved", x, y)
        for n in range(1, count + 1):
            self.mouse("mousePressed", x, y, button, clickCount=n)
            self.mouse("mouseReleased", x, y, button, clickCount=n)

    def drag(self, x1, y1, x2, y2):
        self.mouse("mouseMoved", x1, y1)
        self.mouse("mousePressed", x1, y1, "left", clickCount=1)
        for i in range(1, 11):
            self.mouse("mouseMoved", x1 + (x2 - x1) * i / 10, y1 + (y2 - y1) * i / 10, "left", buttons=1)
        self.mouse("mouseReleased", x2, y2, "left", clickCount=1)

    def scroll(self, x, y, direction, notches):
        step = 100 * notches * (1 if direction in ("down", "right") else -1)
        horizontal = direction in ("left", "right")
        self.mouse("mouseWheel", x, y, deltaX=step if horizontal else 0, deltaY=0 if horizontal else step)

    def key(self, combo):
        *held, name = [p.strip().lower() for p in combo.split("+")] if combo != "+" else ["+"]
        modifiers = 0
        for h in held:
            if h not in _MODIFIERS:
                raise ValueError(f"unknown modifier {h!r}")
            modifiers |= _MODIFIERS[h]
        if name in _KEYS:
            key, code, vk, text = _KEYS[name]
        elif name.startswith("f") and name[1:].isdigit() and 1 <= int(name[1:]) <= 12:
            key, code, vk, text = name.upper(), name.upper(), 111 + int(name[1:]), ""
        elif len(name) == 1:
            key = name.upper() if modifiers & 8 else name
            code = f"Key{name.upper()}" if name.isalpha() else f"Digit{name}" if name.isdigit() else ""
            vk, text = ord(name.upper()), key
        else:
            raise ValueError(f"unknown key {name!r}")
        if modifiers & 7:  # ctrl, alt or win: a shortcut, not text
            text = ""
        event = {"key": key, "code": code, "windowsVirtualKeyCode": vk, "modifiers": modifiers}
        down = dict(event, type="keyDown" if text else "rawKeyDown", text=text)
        if modifiers & 2 and name in _EDITING:  # synthetic ctrl+a etc. need the editor command named
            down["commands"] = [_EDITING[name]]
        self.call("Input.dispatchKeyEvent", **down)
        self.call("Input.dispatchKeyEvent", type="keyUp", **event)

    def type(self, text):
        for i, line in enumerate(text.replace("\r\n", "\n").split("\n")):
            if i:
                self.key("enter")
            if line:
                self.call("Input.insertText", text=line)

    def goto(self, url):
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("goto takes an http or https address")
        error = self.call("Page.navigate", url=url).get("errorText")
        if error:
            raise RuntimeError(f"could not open {url}: {error}")
        end = time.monotonic() + 15
        while time.monotonic() < end and self.js("document.readyState") == "loading":
            time.sleep(0.1)


_MODIFIERS = {"alt": 1, "ctrl": 2, "control": 2, "win": 4, "cmd": 4, "shift": 8}
_EDITING = {"a": "selectAll", "c": "copy", "x": "cut", "v": "paste", "z": "undo", "y": "redo"}
_KEYS = {
    "enter": ("Enter", "Enter", 13, "\r"), "return": ("Enter", "Enter", 13, "\r"),
    "tab": ("Tab", "Tab", 9, ""), "space": (" ", "Space", 32, " "),
    "esc": ("Escape", "Escape", 27, ""), "escape": ("Escape", "Escape", 27, ""),
    "backspace": ("Backspace", "Backspace", 8, ""), "delete": ("Delete", "Delete", 46, ""),
    "del": ("Delete", "Delete", 46, ""), "home": ("Home", "Home", 36, ""), "end": ("End", "End", 35, ""),
    "pageup": ("PageUp", "PageUp", 33, ""), "pagedown": ("PageDown", "PageDown", 34, ""),
    "up": ("ArrowUp", "ArrowUp", 38, ""), "down": ("ArrowDown", "ArrowDown", 40, ""),
    "left": ("ArrowLeft", "ArrowLeft", 37, ""), "right": ("ArrowRight", "ArrowRight", 39, ""),
}

# Runs inside the page. Returns plain data in the same shape as the Windows accessibility elements.
_DESCRIBE = r"""(() => {
  const clean = (s, n) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const secret = e => e.type === 'password' || /(^|\s)(cc-|one-time-code|current-password|new-password)/.test(e.autocomplete || '');
  const kind = e => {
    const tag = e.tagName, role = e.getAttribute('role');
    if (role) return role === 'textbox' ? 'edit' : role;
    if (tag === 'A') return 'link';
    if (tag === 'BUTTON' || tag === 'SUMMARY') return 'button';
    if (tag === 'SELECT') return 'combobox';
    if (tag === 'TEXTAREA' || e.isContentEditable) return 'edit';
    if (tag === 'INPUT') return {checkbox: 'checkbox', radio: 'radio', range: 'slider', button: 'button',
      submit: 'button', reset: 'button', image: 'button'}[e.type] || 'edit';
    return 'other';
  };
  const describe = e => {
    const r = e.getBoundingClientRect(), k = kind(e);
    const label = e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText)
      || (k === 'edit' || k === 'combobox' ? e.getAttribute('placeholder') || e.name || e.title
          : e.innerText || e.value || e.title || e.alt);
    let submit = '';
    const form = e.form || e.closest('form');
    if (form) {
      const b = form.querySelector('button:not([type]), button[type=submit], input[type=submit]');
      if (b) submit = clean(b.innerText || b.value, 60);
    }
    return {type: k, name: clean(label, 80), value: secret(e) ? '' : clean(k === 'edit' || k === 'combobox'
      ? (e.value !== undefined ? e.value : e.innerText) : '', 60),
      rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
      password: secret(e), focused: e === e.getRootNode().activeElement, focusable: true,
      enabled: !e.disabled, submit};
  };
  const SELECTOR = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role],[onclick],[contenteditable=""],[contenteditable=true],[tabindex]';
  const roots = (root, out) => { out.push(root); for (const e of root.querySelectorAll('*'))
    if (e.shadowRoot) roots(e.shadowRoot, out); return out; };
  const deep = (x, y) => { let e = document.elementFromPoint(x, y);
    while (e && e.shadowRoot && e.shadowRoot.elementFromPoint(x, y) !== e && e.shadowRoot.elementFromPoint(x, y))
      e = e.shadowRoot.elementFromPoint(x, y);
    return e; };
  return {
    list: limit => {
      const out = [];
      for (const root of roots(document, [])) for (const e of root.querySelectorAll(SELECTOR)) {
        const r = e.getBoundingClientRect(), s = getComputedStyle(e);
        const x = r.left + r.width / 2, y = r.top + r.height / 2;
        if (r.width < 3 || r.height < 3 || s.visibility === 'hidden' || x < 0 || y < 0
            || x >= innerWidth || y >= innerHeight) continue;
        out.push(describe(e));
        if (out.length >= limit) return out;
      }
      return out;
    },
    at: (x, y) => { const e = deep(x, y);
      return e ? describe(e.closest('a[href],button,input,select,textarea,summary,[role=button],[role=menuitem],label') || e) : null; },
    focused: () => { let e = document.activeElement;
      while (e) {
        if (e.shadowRoot && e.shadowRoot.activeElement) { e = e.shadowRoot.activeElement; continue; }
        if (e.tagName === 'IFRAME') {
          try { if (e.contentDocument && e.contentDocument.activeElement) { e = e.contentDocument.activeElement; continue; } }
          catch (_) {}
          if (!e.contentDocument) return {type: 'frame', name: '', password: true, submit: ''};
        }
        break;
      }
      return e && e !== document.body ? describe(e) : null; },
  };
})()"""


# ---------------------------------------------------------------- starting a browser

def find_browser(app="edge"):
    if os.path.isfile(app):
        return app
    spots = {"edge": [r"Microsoft\Edge\Application\msedge.exe"],
             "chrome": [r"Google\Chrome\Application\chrome.exe"]}
    if app not in spots:
        raise ValueError("app is `edge`, `chrome` or the full path of a Chromium-based program")
    for base in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        for tail in spots[app]:
            path = os.path.join(os.environ.get(base, ""), tail)
            if os.path.isfile(path):
                return path
    found = shutil.which("msedge" if app == "edge" else "chrome")
    if found:
        return found
    raise RuntimeError(f"{app} is not installed")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(app="edge", url="about:blank", visible=False, profile=None, port=None):
    """Start a browser with its own profile and DevTools on a local port. Returns the port."""
    if url != "about:blank" and urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("the start address must be http or https")
    port = port or free_port()
    profile = profile or PROFILE
    os.makedirs(profile, exist_ok=True)
    command = [find_browser(app), f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
               f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
               "--window-size=1280,900", "--disable-backgrounding-occluded-windows",
               "--disable-renderer-backgrounding", "--disable-background-timer-throttling"]
    if not visible:
        command += ["--headless=new", "--mute-audio"]
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 4  # SW_SHOWNOACTIVATE: ask the window not to take focus
    subprocess.Popen(command + [url], startupinfo=startup, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    end = time.monotonic() + 20
    while time.monotonic() < end:
        try:
            if pages(port):
                return port
        except RuntimeError:
            pass
        time.sleep(0.2)
    raise RuntimeError("the browser started but DevTools never answered (is this profile already open?)")


def quit_browser(port):
    socket_ = WebSocket(_http(port, "/json/version")["webSocketDebuggerUrl"])
    try:
        socket_.send(json.dumps({"id": 1, "method": "Browser.close"}))
        socket_.receive()
    except RuntimeError:
        pass  # closing the connection is how it says goodbye
    finally:
        socket_.close()
