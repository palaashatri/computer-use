"""Click-through on-screen annotations (circle + label) for showing the user where to click."""
import json
import os
import subprocess
import sys
import time

from . import screen, win

FILE = os.path.join(screen.HOME, "overlay.json")


def _normal(mark):
    """Legacy [x, y, label] marks become circle dicts."""
    if isinstance(mark, dict):
        return mark
    return {"kind": "circle", "x": mark[0], "y": mark[1], "label": mark[2], "color": "#ff3b7f", "r": 34}


def show(marks, seconds=12, add=False):
    """marks: dicts from draw.parse, or legacy [screen_x, screen_y, label]. Runs in a detached process and
    expires; `add` keeps the marks of an overlay that is still showing, and a `keep` mark stays an hour."""
    os.makedirs(screen.HOME, exist_ok=True)
    token = time.time()
    marks = [_normal(m) for m in marks]
    if add:
        try:
            with open(FILE, encoding="utf-8") as f:
                old = json.load(f)
            if old["until"] > token:
                marks = old["marks"] + marks
        except (OSError, ValueError, KeyError):
            pass
    if any(m.get("keep") for m in marks):
        seconds = max(seconds, 3600)
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump({"token": token, "until": token + seconds, "marks": marks}, f)
    exe = sys.executable.replace("python.exe", "pythonw.exe")
    subprocess.Popen([exe, "-m", "wcu.overlay", str(token)],
                     cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def clear():
    try:
        os.remove(FILE)
    except OSError:
        pass


def _main(token):
    """One click-through transparent window per monitor (one window spanning mixed-size monitors is placed
    wrongly by Windows), each drawn with the same marks shifted to that monitor."""
    import ctypes
    import tkinter as tk

    win.set_dpi_aware()
    with open(FILE, encoding="utf-8") as f:
        data = json.load(f)
    key = "#010203"
    root = tk.Tk()
    root.withdraw()
    for left, top, right, bottom in win.monitors():
        width, height = right - left, bottom - top
        top_level = tk.Toplevel(root)
        top_level.overrideredirect(True)
        top_level.attributes("-topmost", True)
        top_level.attributes("-transparentcolor", key)
        top_level.geometry(f"{width}x{height}{left:+d}{top:+d}")
        canvas = tk.Canvas(top_level, width=width, height=height, bg=key, highlightthickness=0)
        canvas.pack()
        _draw(canvas, tk, data["marks"], left, top)
        top_level.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(top_level.winfo_id()) or top_level.winfo_id()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        # layered | transparent (click-through) | toolwindow | noactivate
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)

    def tick():
        try:
            with open(FILE, encoding="utf-8") as f:
                current = json.load(f)
            if current["token"] == token and time.time() < current["until"]:
                root.after(150, tick)
                return
        except (OSError, ValueError):
            pass
        root.destroy()

    tick()
    root.mainloop()


def _draw(canvas, tk, marks, ox, oy):
    def tag(x, y, text, color, anchor="n"):
        item = canvas.create_text(x, y, text=text, fill="white", font=("Segoe UI", 12, "bold"), anchor=anchor)
        b = canvas.bbox(item)
        canvas.tag_lower(canvas.create_rectangle(b[0] - 8, b[1] - 4, b[2] + 8, b[3] + 4, fill=color, outline=""), item)

    for m in map(_normal, marks):
        kind, color = m["kind"], m.get("color", "#ff3b7f")
        x, y = m["x"] - ox, m["y"] - oy
        label = m.get("label", "")
        if kind == "circle":
            r = m.get("r", 34)
            canvas.create_oval(x - r, y - r, x + r, y + r, outline=color, width=5)
            if label:
                tag(x, y + r + 8, label, color)
        elif kind == "box":
            canvas.create_rectangle(x, y, x + m["w"], y + m["h"], outline=color, width=4)
            if label:
                tag(x, y + m["h"] + 6, label, color, "nw")
        elif kind in ("arrow", "line"):
            x2, y2 = m["x2"] - ox, m["y2"] - oy
            canvas.create_line(x, y, x2, y2, fill=color, width=5, arrow=tk.LAST if kind == "arrow" else None,
                               arrowshape=(18, 22, 8))
            if label:
                tag(x, y - 8, label, color, "s")
        elif kind == "step":
            canvas.create_oval(x - 16, y - 16, x + 16, y + 16, fill=color, outline="white", width=2)
            canvas.create_text(x, y, text=str(m.get("n") or ""), fill="white", font=("Segoe UI", 13, "bold"))
            if label:
                tag(x + 22, y - 12, label, color, "nw")
        elif kind == "label":
            tag(x, y, label, color, "nw")


def pointer(owner):
    """A large click-through arrow that follows this desktop's pointer while process `owner` lives.

    For the child session, where a pointer moved by a program is otherwise hard or impossible to see.
    """
    import ctypes
    import tkinter as tk

    win.set_dpi_aware()
    kernel = ctypes.windll.kernel32
    process = kernel.OpenProcess(0x00100000, False, owner)  # SYNCHRONIZE
    key = "#010203"
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-transparentcolor", key)
    root.geometry("110x80+0+0")
    canvas = tk.Canvas(root, width=110, height=80, bg=key, highlightthickness=0)
    canvas.pack()
    canvas.create_polygon(1, 1, 1, 42, 12, 32, 20, 50, 29, 46, 21, 29, 35, 29,
                          fill="#ff3b7f", outline="white", width=2)
    canvas.create_rectangle(30, 48, 90, 70, fill="#ff3b7f", outline="white")
    canvas.create_text(60, 59, text="agent", fill="white", font=("Segoe UI", 10, "bold"))
    root.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
    style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
    # layered | transparent (click-through) | toolwindow | noactivate
    ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)

    def tick(count=0):
        if not process or kernel.WaitForSingleObject(process, 0) == 0:
            root.destroy()
            return
        x, y = win.cursor_pos()
        root.geometry(f"+{x}+{y}")
        if count % 30 == 0:
            root.attributes("-topmost", True)  # stay above menus opened since
        root.after(16, tick, count + 1)

    tick()
    root.mainloop()


if __name__ == "__main__":
    if sys.argv[1] == "pointer":
        pointer(int(sys.argv[2]))
    else:
        _main(float(sys.argv[1]))
