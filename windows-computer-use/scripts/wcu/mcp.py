"""Minimal MCP stdio server, so clients get screenshots inline as images. No SDK needed."""
import base64
import json
import sys

from . import actions, bg, cdp, child, extras, overlay, screen, win

SEE_PROPS = {
    "monitor": {"type": "integer", "description": "Monitor index; default is the active window's."},
    "coords": {"type": "string", "enum": ["pixel", "norm1000"],
               "description": "Use norm1000 if you ground in 0-1000 coordinates."},
    "max_size": {"type": "integer", "description": "Longest image edge in pixels (default 1568)."},
    "grid": {"type": "boolean", "description": "Overlay a labelled coordinate grid."},
}


def _tool(name, description, props, required=()):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": list(required)}}


TOOLS = [
    _tool("see", "Screenshot plus the active window's UI elements. Call before acting.", SEE_PROPS),
    _tool("do", "Run a batch of actions, wait for the screen to settle, return the new view. Lines: "
                "click|double_click|right_click e7 or x y; drag a b; scroll down 5 [e7]; type text; "
                "key ctrl+s; wait 2; wait_for \"text\" 10; focus title; launch notepad; open <app|folder|site|mailto>; "
                "instant phrases (scroll down a page, next tab, zoom in, find, back, reload, again); "
                "draw lines (circle|box|arrow|step|label|clear, e.g. circle e3 \"here\"); say <text>. "
                "Prefix `confirm` only after the user approved that action.",
          {"actions": {"type": "array", "items": {"type": "string"}}, **SEE_PROPS}, ["actions"]),
    _tool("windows", "List open windows.", {}),
    _tool("lock", "Background mode: see and act on one window only, without using the user's mouse, "
                  "keyboard or focus.", {"title": {"type": "string"}}, ["title"]),
    _tool("browser", "Start a separate headless browser and work in it without the user's mouse or focus; "
                     "or attach to an app already running with a DevTools port. Then use see and do.",
          {"url": {"type": "string"}, "port": {"type": "integer", "description": "attach instead of starting"},
           "visible": {"type": "boolean"}}),
    _tool("child", "A second desktop with its own mouse and keyboard, so the user keeps theirs. open it, "
                   "see and do inside it, close it when the task is done (closing ends its programs). "
                   "enable and disable change a Windows setting: only after the user agrees.",
          {"action": {"type": "string", "enum": ["status", "open", "see", "do", "windows", "close",
                                                 "enable", "disable"]},
           "actions": {"type": "array", "items": {"type": "string"}, "description": "for do"}}, ["action"]),
    _tool("zoom", "Full-resolution crop around x,y to read small text.",
          {"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"]),
    _tool("watch", "Several frames over a few seconds on one sheet, for animations or progress.",
          {"seconds": {"type": "number"}, "frames": {"type": "integer"}}),
    _tool("mode", "drive (default) acts; dry-run circles where each action would land and posts nothing; guide "
                  "refuses every acting command so you only explain, point and draw.",
          {"mode": {"type": "string", "enum": list(extras.MODES)}}),
    _tool("note", "Per-app notes from the user, shown in `see` only while that app is in front. Add only what the "
                  "user asked you to remember.",
          {"action": {"type": "string", "enum": ["add", "list", "remove"]}, "app": {"type": "string"},
           "text": {"type": "string"}}, ["action"]),
    _tool("replay", "Timing table of the most recent actions.", {}),
    _tool("point", "Circle and label a spot on the user's screen without clicking (teaching mode).",
          {"x": {"type": "number"}, "y": {"type": "number"}, "label": {"type": "string"},
           "seconds": {"type": "number"}}, ["x", "y"]),
]


def _image(path):
    mime = "image/png" if path.endswith(".png") else "image/jpeg"
    with open(path, "rb") as f:
        return {"type": "image", "mimeType": mime, "data": base64.b64encode(f.read()).decode()}


def _text(text):
    return {"type": "text", "text": text}


def _view(args):
    frame = screen.look(args.get("monitor"), args.get("max_size", 1568), args.get("coords", "pixel"),
                        grid=args.get("grid", False))
    return [_text(screen.describe(frame)), _image(frame["image"])]


def _child(args):
    action = args["action"]
    if action == "status":
        return [_text(child.status())], False
    if action == "open":
        return [_text(child.open_desktop())], False
    if action == "close":
        return [_text(child.close())], False
    if action in ("enable", "disable"):
        child.switch(action == "enable")
        return [_text(f"child sessions {action}d")], False
    if action not in ("see", "do", "windows"):
        raise ValueError(f"unknown child action {action}")
    code, output = child.run([action], "\n".join(args.get("actions", [])))
    content = [_text(output)]
    images = [line[7:].split("  (")[0] for line in output.splitlines() if line.startswith("image: ")]
    if images:
        content.append(_image(images[-1]))
    return content, code != 0


def call(name, args):
    if name == "child":
        return _child(args)
    if name == "see":
        return _view(args), False
    if name == "do":
        log, ok = actions.run_batch(args["actions"])
        previous = screen.load_state()
        if previous:
            screen.settle(previous["rect"])
            args.setdefault("coords", previous["coords"])
        return [_text("\n".join(log))] + _view(args), not ok
    if name == "windows":
        return [_text("\n".join(t for _, t in win.list_windows()))], False
    if name == "lock":
        bg.lock(args["title"])
        return _view(args), False
    if name == "browser":
        port = args.get("port") or cdp.start(url=args.get("url", "about:blank"), visible=args.get("visible", False))
        bg.attach(port)
        return _view(args), False
    if name == "zoom":
        return [_image(screen.zoom(args["x"], args["y"]))], False
    if name == "watch":
        return [_image(screen.watch(args.get("seconds", 2), args.get("frames", 4)))], False
    if name == "mode":
        return [_text(extras.set_mode(args["mode"]) if args.get("mode") else f"mode: {extras.get_mode()}")], False
    if name == "note":
        return [_text(extras.notes_edit(args["action"], args.get("app", ""), args.get("text", "")))], False
    if name == "replay":
        return [_text(extras.replay())], False
    if name == "point":
        if bg.load():
            raise RuntimeError("point is off while locked to a background window")
        state = screen.load_state()
        x, y = screen.to_screen(state, args["x"], args["y"])
        overlay.show([{"kind": "circle", "x": x, "y": y, "label": args.get("label", ""), "color": "#ff3b7f"}],
                     args.get("seconds", 12))
        return [_text("annotation shown to the user")], False
    raise ValueError(f"unknown tool {name}")


def handle(message):
    method, ident = message.get("method"), message.get("id")
    if ident is None:
        return None  # notification
    params = message.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "windows-computer-use", "version": "0.1.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            content, failed = call(params["name"], params.get("arguments") or {})
        except Exception as e:  # report to the model instead of killing the server
            content, failed = [_text(f"error: {e}")], True
        result = {"content": content, "isError": failed}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def serve():
    for raw in sys.stdin.buffer:
        try:
            reply = handle(json.loads(raw))
        except ValueError:
            continue
        if reply is not None:
            sys.stdout.buffer.write(json.dumps(reply).encode() + b"\n")
            sys.stdout.buffer.flush()
