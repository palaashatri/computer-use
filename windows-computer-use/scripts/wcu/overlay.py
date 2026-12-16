"""Click-through on-screen annotations (circle + label) for showing the user where to click."""
import json
import os
import subprocess
import sys
import time

from . import screen, win

FILE = os.path.join(screen.HOME, "overlay.json")


def show(marks, seconds=12):
    """marks: [[screen_x, screen_y, label], ...]. Runs in a detached process and expires."""
    os.makedirs(screen.HOME, exist_ok=True)
    token = time.time()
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
    import ctypes
    import tkinter as tk

    win.set_dpi_aware()
    with open(FILE, encoding="utf-8") as f:
        data = json.load(f)
    key = "#010203"
    root = tk.Tk()
    root.withdraw()
    for x, y, label in data["marks"]:
        top = tk.Toplevel(root)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.attributes("-transparentcolor", key)
        width = max(120, 11 * len(label) + 30)
        top.geometry(f"{width}x130+{x - width // 2}+{y - 40}")
        canvas = tk.Canvas(top, width=width, height=130, bg=key, highlightthickness=0)
        canvas.pack()
        canvas.create_oval(width // 2 - 32, 8, width // 2 + 32, 72, outline="#ff3b7f", width=5)
        if label:
            text = canvas.create_text(width // 2, 100, text=label, fill="white", font=("Segoe UI", 12, "bold"))
            box = canvas.bbox(text)
            back = canvas.create_rectangle(box[0] - 8, box[1] - 4, box[2] + 8, box[3] + 4,
                                           fill="#ff3b7f", outline="")
            canvas.tag_lower(back, text)
        top.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(top.winfo_id()) or top.winfo_id()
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
