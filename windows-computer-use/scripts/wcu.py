#!/usr/bin/env python3
"""wcu: Windows computer use from any shell. Run `python wcu.py -h`."""
import argparse
import contextlib
import os
import shutil
import sys
import time

if sys.platform != "win32":
    sys.exit("wcu only runs on Windows.")
try:
    import comtypes  # noqa: F401
    import PIL  # noqa: F401
except ImportError as e:
    sys.exit(f"Missing dependency {e.name}. Install with: {sys.executable} -m pip install pillow comtypes")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wcu import actions, bg, cdp, child, extras, overlay, screen, win  # noqa: E402


def _view_options(p):
    p.add_argument("--monitor", type=int, help="monitor index (default: where the active window is)")
    p.add_argument("--coords", choices=["pixel", "norm1000"], default=None)
    p.add_argument("--max-size", type=int, default=1568, help="longest image edge")
    p.add_argument("--grid", action="store_true", help="draw a labelled coordinate grid")
    p.add_argument("--no-elements", action="store_true", help="skip the accessibility tree")


def _see(a):
    coords = a.coords or os.environ.get("WCU_COORDS") or screen.load_state().get("coords", "pixel")
    frame = screen.look(a.monitor, a.max_size, coords, tree=not a.no_elements, grid=a.grid)
    print(screen.describe(frame))


def _agent(a):
    from wcu import agent, live
    model, base_url, key_env = a.model, a.base_url, a.api_key_env
    extras.require_consent(base_url if a.media != "live" else "https://generativelanguage.googleapis.com", a.yes)
    if a.media == "live" or a.media == "auto" and live.supports_live(model):
        try:
            key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            with extras.acting_lock() if extras.get_mode() == "drive" and not bg.load() else contextlib.nullcontext():
                return live.run(a.task, model, key, voice=not a.no_voice)
        except live.Unavailable as e:
            print(f"live mode unavailable: {e}")
            if not a.fallback_model:
                return "nothing was done; pass --fallback-model <name> to use screenshots instead"
            print(f"falling back to screenshots with {a.fallback_model}")
            model = a.fallback_model
            if model.startswith("gemini"):
                base_url, key_env = "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"
    return agent.run(a.task, base_url, model, os.environ.get(key_env), a.max_steps, a.coords)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wcu", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    _view_options(sub.add_parser("see", help="screenshot + UI elements"))
    do = sub.add_parser("do", help="run actions, then look again")
    do.add_argument("actions", nargs="*", help='e.g. "click e3" "type hello" "key enter"; or pipe lines on stdin')
    do.add_argument("--no-see", action="store_true")
    _view_options(do)
    sub.add_parser("windows", help="list open windows")
    k = sub.add_parser("lock", help="background mode: confine everything to one window")
    k.add_argument("title")
    k.add_argument("--allow-raise", action="store_true",
                   help="also use commands that may pull the app over your window")
    b = sub.add_parser("browser", help="start a separate browser and attach to it (no mouse or focus used)")
    b.add_argument("url", nargs="?", default="about:blank")
    b.add_argument("--app", default="edge", help="edge, chrome, or the path of a Chromium/Electron program")
    b.add_argument("--visible", action="store_true", help="show a window (default: headless)")
    t = sub.add_parser("attach", help="attach to an app already started with --remote-debugging-port")
    t.add_argument("query", nargs="?", default="", help="part of the tab title or address")
    t.add_argument("--port", type=int, default=9222)
    sub.add_parser("close", help="quit the attached browser")
    c = sub.add_parser("child", help="a second desktop with its own mouse and keyboard")
    c.add_argument("action", choices=["status", "enable", "disable", "open", "run", "close"])
    c.add_argument("rest", nargs=argparse.REMAINDER, help="for run: a wcu command, e.g. see")
    sub.add_parser("child-worker").add_argument("directory")
    sub.add_parser("unlock", help="leave background mode (uses the real mouse again)")
    z = sub.add_parser("zoom", help="full-resolution crop around x y")
    z.add_argument("x", type=float)
    z.add_argument("y", type=float)
    w = sub.add_parser("watch", help="frames over time on one sheet")
    w.add_argument("--seconds", type=float, default=2.0)
    w.add_argument("--frames", type=int, default=4)
    p = sub.add_parser("point", help="circle a spot for the user without clicking")
    p.add_argument("target", nargs="+", help="element id, or x y")
    p.add_argument("--label", default="")
    p.add_argument("--seconds", type=float, default=12)
    sub.add_parser("clear", help="remove annotations")
    m = sub.add_parser("mode", help="drive (default) | dry-run (show, never act) | guide (explain and draw only)")
    m.add_argument("mode", nargs="?", choices=extras.MODES)
    d = sub.add_parser("draw", help='draw on the user\'s screen, e.g. circle e3 "here" | box e3 | arrow e3 | step 1 e3')
    d.add_argument("lines", nargs="+")
    n = sub.add_parser("note", help="per-app notes shown only while that app is in front: add|list|remove")
    n.add_argument("action", choices=["add", "list", "remove"])
    n.add_argument("app", nargs="?", default="")
    n.add_argument("text", nargs="?", default="")
    x = sub.add_parser("exclude", help="apps whose windows are blacked out of every capture: add|remove|clear|list")
    x.add_argument("action", choices=["add", "remove", "clear", "list"])
    x.add_argument("name", nargs="?", default="", help="part of a window title or program name, e.g. keepass")
    r = sub.add_parser("routine", help="save the last successful batch as a replayable routine: save|show|list|delete|run")
    r.add_argument("action", choices=["save", "show", "list", "delete", "run"])
    r.add_argument("name", nargs="?", default="")
    _view_options(r)
    sub.add_parser("replay", help="timing table of recent actions")
    s = sub.add_parser("say", help="speak a reply on this PC (only when WCU_SPEAK=1)")
    s.add_argument("text", nargs="+")
    sub.add_parser("stop", help="block all further actions")
    sub.add_parser("resume", help="allow actions again (only when the user says so)")
    sub.add_parser("clean", help="delete stored screenshots and state")
    sub.add_parser("mcp", help="serve as an MCP stdio server")
    g = sub.add_parser("agent", help="run a task with any OpenAI-compatible vision model")
    g.add_argument("task")
    g.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    g.add_argument("--model", default=os.environ.get("WCU_MODEL"), required=not os.environ.get("WCU_MODEL"))
    g.add_argument("--api-key-env", default="OPENAI_API_KEY", help="environment variable holding the key")
    g.add_argument("--coords", choices=["pixel", "norm1000"], default="pixel")
    g.add_argument("--max-steps", type=int, default=30)
    g.add_argument("--window", help="lock to this window and work in the background")
    g.add_argument("--media", choices=["auto", "live", "images"], default="auto",
                   help="auto: live video+voice for Gemini Live models, else screenshots")
    g.add_argument("--yes", action="store_true",
                   help="accept that a hosted model receives your screen (asked once per service otherwise)")
    g.add_argument("--no-voice", action="store_true", help="live mode: type instead of using the microphone")
    g.add_argument("--fallback-model", default=os.environ.get("WCU_FALLBACK_MODEL"),
                   help="screenshot model to use if a live session cannot start")
    a = parser.parse_args(argv)

    if a.cmd == "see":
        _see(a)
    elif a.cmd == "do":
        lines = a.actions or ([] if sys.stdin.isatty() else sys.stdin.read().splitlines())
        if not lines:
            parser.error("no actions given")
        log, ok = actions.run_batch(lines)
        print("\n".join(log))
        state = screen.load_state()
        if not a.no_see and state:
            began = time.perf_counter()
            screen.settle(state["rect"])
            extras.log_timing(batch=extras.BATCH, settle_ms=(time.perf_counter() - began) * 1000)
            _see(a)
        return 0 if ok else 1
    elif a.cmd == "mode":
        print(extras.set_mode(a.mode) if a.mode else f"mode: {extras.get_mode()}")
    elif a.cmd == "draw":
        log, ok = actions.run_batch(a.lines, guard=False)
        print("\n".join(log))
        return 0 if ok else 1
    elif a.cmd == "note":
        print(extras.notes_edit(a.action, a.app, a.text))
    elif a.cmd == "exclude":
        items = extras.set_exclusions(a.action, a.name) if a.action != "list" else extras.exclusions()
        print("excluded from every capture: " + (", ".join(items) or "nothing"))
    elif a.cmd == "routine":
        if a.action == "run":
            log, ok = actions.run_batch(extras.load_routine(a.name))
            print("\n".join(log))
            state = screen.load_state()
            if state:
                screen.settle(state["rect"])
                _see(a)
            return 0 if ok else 1
        print(extras.routine(a.action, a.name))
    elif a.cmd == "replay":
        print(extras.replay())
    elif a.cmd == "say":
        print(extras.say(" ".join(a.text)))
    elif a.cmd == "windows":
        fg = win.foreground()
        for hwnd, title in win.list_windows():
            print(("* " if hwnd == fg else "  ") + title)
    elif a.cmd == "lock":
        print(f"locked to {bg.lock(a.title, a.allow_raise)!r} (background mode). Stop keys: Ctrl+Alt+End")
    elif a.cmd == "child-worker":
        child.worker(a.directory)
    elif a.cmd == "child":
        if a.action == "status":
            print(child.status())
        elif a.action in ("enable", "disable"):
            child.switch(a.action == "enable")
            print(f"child sessions {a.action}d")
        elif a.action == "open":
            print(child.open_desktop())
        elif a.action == "close":
            print(child.close())
        else:
            piped = a.rest == ["do"] and not sys.stdin.isatty()
            code, output = child.run(a.rest, sys.stdin.read() if piped else "")
            print(output, end="")
            sys.exit(code)
    elif a.cmd == "browser":
        port = cdp.start(a.app, a.url, a.visible)
        print(f"attached to {bg.attach(port)!r} on port {port}. Stop keys: Ctrl+Alt+End")
    elif a.cmd == "attach":
        print(f"attached to {bg.attach(a.port, a.query)!r}. Stop keys: Ctrl+Alt+End")
    elif a.cmd == "close":
        data = bg.browser()
        if not data:
            sys.exit("no browser is attached")
        cdp.quit_browser(data["port"])
        bg.unlock()
        print("closed")
    elif a.cmd == "unlock":
        bg.unlock()
        print("unlocked")
    elif a.cmd == "zoom":
        print(screen.zoom(a.x, a.y))
    elif a.cmd == "watch":
        print(screen.watch(a.seconds, a.frames))
    elif a.cmd == "point":
        if bg.load():
            sys.exit("point draws on the user's screen; it is off while locked to a background window")
        state = screen.load_state()
        if not state:
            sys.exit("run `see` first")
        if len(a.target) == 1:
            element = state["elements"].get(a.target[0])
            if not element:
                sys.exit(f"{a.target[0]} is not in the last frame")
            l, t, r, b = element["rect"]
            x, y = (l + r) // 2, (t + b) // 2
        else:
            x, y = screen.to_screen(state, float(a.target[0]), float(a.target[1]))
        overlay.show([{"kind": "circle", "x": x, "y": y, "label": a.label, "color": "#ff3b7f", "r": 34}], a.seconds)
        print("annotation shown")
    elif a.cmd == "clear":
        overlay.clear()
    elif a.cmd == "stop":
        os.makedirs(screen.HOME, exist_ok=True)
        open(screen.STOP, "w").close()
        overlay.clear()
        extras.stop_speaking()
        print("stopped")
    elif a.cmd == "resume":
        if os.path.exists(screen.STOP):
            os.remove(screen.STOP)
        print("resumed")
    elif a.cmd == "clean":
        shutil.rmtree(screen.HOME, ignore_errors=True)
        print("removed", screen.HOME)
    elif a.cmd == "mcp":
        from wcu import mcp
        mcp.serve()
    elif a.cmd == "agent":
        if a.window:
            print(f"locked to {bg.lock(a.window)!r} (background mode). Stop keys: Ctrl+Alt+End")
        try:
            print(_agent(a))
        finally:
            if a.window:
                bg.unlock()
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream:  # pythonw, used inside the child session, has neither
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        sys.exit(main())
    except (RuntimeError, ValueError) as e:
        sys.exit(f"error: {e}")
