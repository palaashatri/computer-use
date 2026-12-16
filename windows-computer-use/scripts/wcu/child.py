"""Child session: a second desktop of the same user with its own mouse, keyboard and focus.

The agent works there in normal mode while the user keeps their own desktop. Uses only documented
Windows calls; whether an edition can actually connect is for Windows to decide.

The parent talks to a worker inside the child session through request files under ~/.wcu/child.
"""
import base64
import csv
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from ctypes import wintypes as W

DIR = os.path.join(os.path.expanduser("~"), ".wcu", "child")
HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(os.path.dirname(HERE), "wcu.py")
ALLOWED = ("see", "do", "windows", "zoom", "watch", "lock", "unlock", "stop", "resume", "clean")

wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def enabled():
    value = W.BOOL()
    if not wts.WTSIsChildSessionsEnabled(ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(value.value)


def set_enabled(on):
    if not wts.WTSEnableChildSessions(W.BOOL(on)):
        error = ctypes.get_last_error()
        if error == 5:
            raise PermissionError("changing this setting needs an administrator")
        raise ctypes.WinError(error)


def switch(on):
    """Turn child sessions on or off, asking through Windows' own administrator prompt if needed.

    The elevated process is PowerShell running only the line below, never a file from this skill.
    """
    if enabled() == on:
        return
    try:
        return set_enabled(on)
    except PermissionError:
        pass
    script = ("Add-Type -Namespace W -Name T -MemberDefinition '[DllImport(\"wtsapi32.dll\")] public static "
              "extern bool WTSEnableChildSessions(bool enable);'; "
              f"if (-not [W.T]::WTSEnableChildSessions(${'true' if on else 'false'})) {{ exit 1 }}")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
                    f"-ArgumentList '-NoProfile','-EncodedCommand','{encoded}'"],
                   capture_output=True, timeout=180)
    if enabled() != on:
        raise RuntimeError("nothing changed: the administrator prompt was declined or failed")


def child_id():
    value = W.ULONG()
    return value.value if wts.WTSGetChildSessionId(ctypes.byref(value)) else None


def session_of(pid):
    value = W.DWORD()
    kernel.ProcessIdToSessionId(pid, ctypes.byref(value))
    return value.value


def _read(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def _worker_alive(directory):
    beat = _read(os.path.join(directory, "worker.json"))
    return bool(beat) and time.time() - beat["time"] < 10


def _host_command(*extra):
    return ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File",
            os.path.join(HERE, "child.ps1"), *extra]


def status():
    host = _read(os.path.join(DIR, "host.json")) or {}
    lines = [f"child sessions enabled: {'yes' if enabled() else 'no'}",
             f"child session: {child_id() or 'none'}",
             f"window: {host.get('state', 'not opened')} {host.get('detail', '')}".rstrip(),
             f"worker: {'ready' if _worker_alive(DIR) else 'not running'}"]
    return "\n".join(lines)


def _apps():
    """{program name: set of session ids it is running in}"""
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                         errors="replace", creationflags=subprocess.CREATE_NO_WINDOW).stdout
    found = {}
    for row in csv.reader(out.splitlines()):
        if len(row) > 3 and row[3].isdigit():
            found.setdefault(row[0], set()).add(int(row[3]))
    return found


def moved(before, after, mine, child):
    """Programs that were on the user's desktop and now run only inside the child session."""
    return sorted(name for name, sessions in before.items()
                  if mine in sessions and child in after.get(name, ()) and mine not in after[name])


def open_desktop(width=1568, height=882, wait=300):
    if not enabled():
        raise RuntimeError("child sessions are off. Ask the user; if they agree, run `child enable` "
                           "and they click Yes on the Windows prompt.")
    if _worker_alive(DIR):
        return "already open"
    os.makedirs(DIR, exist_ok=True)
    before, mine = _apps(), session_of(os.getpid())
    for name in ("host.json", "worker.json"):
        if os.path.exists(os.path.join(DIR, name)):
            os.remove(os.path.join(DIR, name))
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0  # hide the console; the desktop window is created by the script
    host = subprocess.Popen(
        _host_command("-Dir", DIR, "-Python", pythonw if os.path.exists(pythonw) else sys.executable,
                      "-Cli", CLI, "-Width", str(width), "-Height", str(height)),
        startupinfo=startup, creationflags=subprocess.CREATE_NEW_CONSOLE)
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if _worker_alive(DIR):
            time.sleep(10)  # startup programs take a moment to take over from the user's copy
            gone = moved(before, _apps(), mine, child_id())
            return "child desktop ready. Keep its window behind other things, not minimised." + (
                f"\nMOVED off the user's desktop into the child (tell the user): {', '.join(gone)}" if gone else "")
        state = _read(os.path.join(DIR, "host.json")) or {}
        if state.get("state") == "failed" or host.poll() is not None:
            raise RuntimeError(f"Windows did not open the child session ({state.get('detail') or 'host exited'}). "
                               "This edition may not allow it.")
        time.sleep(0.5)
    state = _read(os.path.join(DIR, "host.json")) or {}
    raise RuntimeError(f"no worker after {wait}s (window: {state.get('state')} {state.get('detail', '')}). "
                       "Look at the 'WCU Child Desktop' window: it may be waiting for a sign-in.")


def run(argv, stdin="", timeout=180, directory=None):
    """Run a wcu command inside the child session. Returns (exit code, output)."""
    directory = directory or DIR
    if not argv or argv[0] not in ALLOWED:
        raise ValueError(f"child run takes one of: {', '.join(ALLOWED)}")
    if not _worker_alive(directory):
        raise RuntimeError("the child desktop is not open; run `child open`")
    name = os.path.join(directory, uuid.uuid4().hex)
    _write(name + ".req", {"argv": argv, "stdin": stdin})
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        reply = _read(name + ".res")
        if reply:
            os.remove(name + ".res")
            return reply["code"], reply["output"]
        time.sleep(0.05)
    raise RuntimeError("the child session did not answer in time")


def serve_one(directory, request):
    """Carry out one request file and write its reply."""
    data = _read(request)
    if not data:
        return
    os.remove(request)
    argv = data.get("argv") or []
    if argv and argv[0] in ALLOWED:
        env = dict(os.environ, WCU_HOME=os.path.join(directory, "home"), PYTHONIOENCODING="utf-8")
        done = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), CLI, *argv],
                              input=(data.get("stdin") or "").encode(), capture_output=True, env=env,
                              timeout=170, creationflags=subprocess.CREATE_NO_WINDOW)
        code, output = done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")
    else:
        code, output = 2, "refused: not a command the child session accepts"
    _write(request[:-4] + ".res", {"code": code, "output": output})


def worker(directory):
    """Runs inside the child session. Refuses to run on a desktop someone is sitting at."""
    if session_of(os.getpid()) == kernel.WTSGetActiveConsoleSessionId():
        sys.exit("the child worker must not run on the user's own desktop")
    subprocess.Popen([sys.executable, "-m", "wcu.overlay", "pointer", str(os.getpid())],
                     cwd=os.path.dirname(HERE), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while True:
        _write(os.path.join(directory, "worker.json"), {"pid": os.getpid(), "time": time.time()})
        for entry in os.listdir(directory):
            if entry.endswith(".req"):
                try:
                    serve_one(directory, os.path.join(directory, entry))
                except Exception as error:  # one bad request must not end the worker
                    _write(os.path.join(directory, entry[:-4] + ".res"), {"code": 1, "output": str(error)})
        time.sleep(0.1)


def close():
    """Sign the child session out. Programs open inside it are closed."""
    session = child_id()
    if session:
        wts.WTSLogoffSession(None, session, True)
    host = _read(os.path.join(DIR, "host.json"))
    if host and host.get("host"):
        subprocess.run(["taskkill", "/PID", str(host["host"]), "/F"], capture_output=True)
    shutil.rmtree(DIR, ignore_errors=True)
    return "closed"
