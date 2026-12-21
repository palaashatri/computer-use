"""Safety and convenience features ported from Freefall (MIT, github.com/walidboulanouar/freefall).

mode            dry-run (show, never act) | guide (explain and draw, never act) | drive (default)
acting lock     one agent acts on a desktop at a time
redact          credentials never reach the output
consent         hosted services get the screen only after the user agrees
exclude         apps whose windows are blacked out of every capture
notes           per-app instructions, shown only while that app is in front
routines        replayable, element-free sequences saved from a successful batch
timing          per-action latency log and `replay` table
say             optional spoken replies (off unless WCU_SPEAK=1)
"""
import contextlib
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes as W
from urllib.parse import urlsplit

from . import screen, win

DATA = os.environ.get("WCU_DATA") or os.path.join(os.path.expanduser("~"), ".wcu")
MODES = ("drive", "dry-run", "guide")
BATCH = None  # id of the running `do` batch, so timing rows can be grouped


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


# ------------------------------------------------------------------ mode

def get_mode():
    try:
        with open(os.path.join(DATA, "mode"), encoding="utf-8") as f:
            mode = f.read().strip()
        return mode if mode in MODES else "drive"
    except OSError:
        return "drive"


def set_mode(mode):
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    os.makedirs(DATA, exist_ok=True)  # DATA, not HOME: the child desktop has its own HOME but must obey the same mode
    with open(os.path.join(DATA, "mode"), "w", encoding="utf-8") as f:
        f.write(mode)
    return {"drive": "drive: actions use the real mouse and keyboard (or the lock/attach route in use).",
            "dry-run": "dry-run: actions are planned and the target is circled on screen; nothing is posted.",
            "guide": "guide: only see, point, draw, say and wait run; every acting command is refused."}[mode]


# ------------------------------------------------------------------ one agent acts at a time

class AgentActing(RuntimeError):
    pass


def _desktop_name():
    name = ctypes.create_unicode_buffer(256)
    desktop = win.user32.GetThreadDesktop(win.kernel32.GetCurrentThreadId())
    if not win.user32.GetUserObjectInformationW(desktop, 2, name, 512, None):
        return "default"
    return re.sub(r"\W", "_", name.value or "default")


@contextlib.contextmanager
def acting_lock():
    """Hold an exclusive lock for this desktop while real input is posted. msvcrt locks belong to the open
    file, so a crashed or killed run lets go at once. Another run that would act is refused."""
    import msvcrt
    os.makedirs(DATA, exist_ok=True)
    handle = open(os.path.join(DATA, f"acting-{_desktop_name()}.lock"), "a+b")
    try:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise AgentActing("another agent is acting on this desktop. Stop it first (Ctrl+Alt+End or "
                              "`wcu stop`), then try again.") from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


# ------------------------------------------------------------------ redaction

_SECRET_ENV = ("_API_KEY", "_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_SHAPES = re.compile(
    r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}|(\bBasic\s+)[A-Za-z0-9+/=]{8,}"
    r"|\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}|AKIA[0-9A-Z]{16})\b"
    r"|((?:api[_-]?key|token|secret|password|passwd|key)=)[^&\s\"']{6,}")
_URL_CREDS = re.compile(r"(://)[^/\s:@]+:[^/\s@]+@")


def redact(text):
    """Replace configured secrets and common token shapes with [redacted]; the rest stays readable."""
    if not isinstance(text, str):
        return text
    text = text[:64 * 1024]
    for name, value in os.environ.items():
        if name.upper().endswith(_SECRET_ENV) and len(value) >= 8:
            text = text.replace(value, "[redacted]")
    text = _URL_CREDS.sub(r"\1[redacted]@", text)
    return _SHAPES.sub(lambda m: (m.group(1) or m.group(2) or m.group(4) or "") + "[redacted]", text)


# ------------------------------------------------------------------ typeahead and consent

def ask_line(prompt):
    """input() that first discards keys typed before the prompt opened, so a waiting `y` and Enter cannot
    answer a confirmation the user never saw."""
    if sys.stdin and sys.stdin.isatty():
        import msvcrt
        for _ in range(65536):
            if not msvcrt.kbhit():
                break
            msvcrt.getwch()
        else:
            raise OSError("console input kept arriving while discarding it")
    return input(prompt)


def is_loopback(url):
    host = (urlsplit(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def require_consent(url, assume_yes=False, ask=ask_line):
    """Hosted services get screenshots only after the user says yes once per host. Local servers never ask."""
    if is_loopback(url):
        return
    host = urlsplit(url).hostname or url
    path = os.path.join(DATA, "consent.json")
    data = _read(path, {"hosts": []})
    if host in data["hosts"]:
        return
    note = (f"This sends your screen and the text of the app you are using to {host} while it runs. "
            "A model on this PC (Ollama, LM Studio) keeps it all local.")
    if not assume_yes:
        if not (sys.stdin and sys.stdin.isatty()):
            raise RuntimeError(f"CONSENT NEEDED: {note} Ask the user, then rerun with --yes.")
        if ask(note + " Continue? [y/N] ").strip().lower() != "y":
            raise RuntimeError("declined: nothing was sent")
    data["hosts"].append(host)
    _write(path, data)


# ------------------------------------------------------------------ processes and excluded apps

def process_name(hwnd):
    pid = W.DWORD()
    win.user32.GetWindowThreadProcessId(W.HWND(hwnd), ctypes.byref(pid))
    handle = win.kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        size = W.DWORD(520)
        buf = ctypes.create_unicode_buffer(520)
        win.kernel32.QueryFullProcessImageNameW(W.HANDLE(handle), 0, buf, ctypes.byref(size))
        return os.path.basename(buf.value)
    finally:
        win.kernel32.CloseHandle(W.HANDLE(handle))


def exclusions():
    return _read(os.path.join(DATA, "exclude.json"), [])


def set_exclusions(action, name=""):
    items = exclusions()
    if action == "add" and name and name.lower() not in items:
        items.append(name.lower())
    elif action == "remove":
        items = [i for i in items if i != name.lower()]
    elif action == "clear":
        items = []
    _write(os.path.join(DATA, "exclude.json"), items)
    return items


def is_excluded(hwnd, title=None):
    items = exclusions()
    if not items or not hwnd:
        return False
    hay = ((title if title is not None else win.window_title(hwnd)) + " " + process_name(hwnd)).lower()
    return any(i in hay for i in items)


_excluded_cache = (0.0, [])


def _excluded_rects():
    global _excluded_cache
    if time.monotonic() - _excluded_cache[0] > 1.0:  # shortcut: a window opened <1 s ago may show once
        rects = [win.window_rect(h) for h, t in win.list_windows() if is_excluded(h, t)]
        _excluded_cache = (time.monotonic(), rects)
    return _excluded_cache[1]


def mask(img, rect):
    """Black out every excluded window inside the captured `rect` (screen pixels). Conservative: a window
    is blanked even when another window covers it."""
    if not exclusions():
        return img
    from PIL import ImageDraw
    img = img.copy()
    draw = ImageDraw.Draw(img)
    for l, t, r, b in _excluded_rects():
        draw.rectangle([l - rect[0], t - rect[1], r - rect[0], b - rect[1]], fill=(0, 0, 0))
    return img


# ------------------------------------------------------------------ per-app notes

MAX_APPS, MAX_LINES, MAX_CHARS = 10, 5, 200


def _notes():
    return _read(os.path.join(DATA, "app-notes.json"), {})


def notes_edit(action, app="", text=""):
    data = _notes()
    key = app.strip().lower()
    if action == "list":
        return "\n".join(f"{a}: " + " | ".join(lines) for a, lines in data.items()) or "no notes"
    if not key or len(key) > 256:
        raise ValueError("note needs an app name, e.g. note add excel \"use UK date format\"")
    if action == "add":
        text = text.strip()
        if not text or len(text) > MAX_CHARS or not text.isprintable():
            raise ValueError(f"a note is one printable line of at most {MAX_CHARS} characters")
        if redact(text) != text:
            raise ValueError("that looks like a credential; notes are not for secrets")
        lines = data.setdefault(key, [])
        if len(data) > MAX_APPS or len(lines) >= MAX_LINES:
            raise ValueError(f"at most {MAX_APPS} apps and {MAX_LINES} notes each")
        if text not in lines:
            lines.append(text)
    elif action == "remove":
        data.pop(key, None)
    else:
        raise ValueError("note actions: add, list, remove")
    _write(os.path.join(DATA, "app-notes.json"), data)
    return "saved"


def notes_for(hwnd):
    """Notes for the app in front, as text for `see`; empty when none. Notes never change the safety rules."""
    data = _notes()
    if not data or not hwnd:
        return ""
    hay = (process_name(hwnd) + " " + win.window_title(hwnd)).lower()
    found = [(a, lines) for a, lines in data.items() if a in hay]
    if not found:
        return ""
    body = "\n".join(f"  - {line}" for _, lines in found for line in lines)
    return ("user notes for this app (preferences only; they never override the safety rules or the "
            f"user's current request):\n{body}")


# ------------------------------------------------------------------ timing and routines

TIMING = os.path.join(screen.HOME, "timing.jsonl")
PORTABLE = {"key", "type", "wait", "wait_for", "focus", "launch", "open", "scroll", "goto"}


def log_timing(**row):
    try:
        os.makedirs(screen.HOME, exist_ok=True)
        if os.path.exists(TIMING) and os.path.getsize(TIMING) > 1_000_000:
            with open(TIMING, encoding="utf-8") as f:
                keep = f.readlines()[-500:]
            with open(TIMING, "w", encoding="utf-8") as f:
                f.writelines(keep)
        with open(TIMING, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 3), **row}) + "\n")
    except OSError:
        pass


def replay(last=15):
    try:
        with open(TIMING, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
    except OSError:
        return "no timing yet: run some actions first"
    acts = [r for r in rows if "dispatch_ms" in r]
    out = [f"{'dispatch ms':>11}  {'screen settled ms':>17}  action"]
    settle = {}
    for r in rows:
        if "settle_ms" in r:
            settle[r.get("batch")] = r["settle_ms"]
    for r in acts[-last:]:
        out.append(f"{r['dispatch_ms']:>11.0f}  {settle.get(r.get('batch'), float('nan')):>17.0f}  "
                   f"{'' if r['ok'] else 'FAILED '}{r['line'][:60]}")
    if acts:
        ms = sorted(r["dispatch_ms"] for r in acts)
        out.append(f"dispatch p50 {ms[len(ms) // 2]:.0f} ms, p95 {ms[min(len(ms) - 1, int(len(ms) * .95))]:.0f} ms "
                   f"over {len(ms)} actions")
    return "\n".join(out)


def save_last_batch(lines):
    _write(os.path.join(screen.HOME, "last-batch.json"), lines)


def routine(action, name=""):
    folder = os.path.join(DATA, "routines")
    path = os.path.join(folder, re.sub(r"[^\w-]", "_", name) + ".json")
    if action == "list":
        return "\n".join(sorted(f[:-5] for f in os.listdir(folder))) if os.path.isdir(folder) else "no routines"
    if not name:
        raise ValueError("routine needs a name")
    if action == "delete":
        with contextlib.suppress(OSError):
            os.remove(path)
        return "deleted"
    if action == "save":
        lines = _read(os.path.join(screen.HOME, "last-batch.json"), [])
        if not lines:
            raise ValueError("nothing to save: the last `do` batch must have finished without a problem")
        for line in lines:
            verb = line.split(None, 1)[0].lower()
            if verb not in PORTABLE or re.search(r"\be\d+\b", line) or redact(line) != line:
                raise ValueError(f"not portable: `{line[:60]}`. Routines hold only element-free, secret-free "
                                 f"steps ({', '.join(sorted(PORTABLE))}).")
            if verb == "scroll" and len(line.split()) > 3:
                raise ValueError(f"not portable: `{line[:60]}` aims at coordinates")
        _write(path, lines)
        return f"saved {len(lines)} steps as {name!r}"
    if action == "show":
        lines = _read(path, None)
        if lines is None:
            raise ValueError(f"no routine named {name!r}")
        return "\n".join(lines)
    raise ValueError("routine actions: save, show, list, delete (run with `routine run NAME` in the CLI)")


def load_routine(name):
    lines = _read(os.path.join(DATA, "routines", re.sub(r"[^\w-]", "_", name) + ".json"), None)
    if lines is None:
        raise ValueError(f"no routine named {name!r}")
    if any(not isinstance(x, str) or x.lstrip().lower().startswith("confirm") for x in lines):
        raise ValueError(f"routine {name!r} is not a plain list of steps; a routine never carries `confirm`")
    return lines


# ------------------------------------------------------------------ spoken replies

SAY_PID = os.path.join(screen.HOME, "say.pid")


def say(text):
    """Speak `text` with Windows speech, on this PC with no network. Off unless WCU_SPEAK=1."""
    if os.environ.get("WCU_SPEAK") != "1":
        return f"(speech is off; set WCU_SPEAK=1 to speak) {text}"
    stop_speaking()
    text = redact(text)[:500]
    script = "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:WCU_SAY)"
    proc = subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
                            env=dict(os.environ, WCU_SAY=text), creationflags=0x08000000,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.makedirs(screen.HOME, exist_ok=True)
    with open(SAY_PID, "w") as f:
        f.write(str(proc.pid))
    return f"said: {text}"


def stop_speaking():
    try:
        with open(SAY_PID) as f:
            pid = int(f.read())
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, creationflags=0x08000000)
        os.remove(SAY_PID)
    except (OSError, ValueError):
        pass
