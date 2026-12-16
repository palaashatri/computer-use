"""Live test of locked background mode: drive a covered window while another one keeps focus."""
import sys

if "--take-over" not in sys.argv:
    sys.exit("This test opens windows that TAKE KEYBOARD FOCUS. Run it only when nobody is using the PC, with --take-over.")

import os, shutil, subprocess, sys, tempfile, time

tmp = tempfile.mkdtemp()
os.environ["WCU_HOME"] = tmp
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "windows-computer-use", "scripts"))
from wcu import actions, bg, screen, win


def start(script, log):
    proc = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                             os.path.join(here, script), "-Log", log],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        if os.path.exists(log):
            break
        time.sleep(0.25)
    time.sleep(0.5)
    return proc


def read(path):
    return open(path, encoding="utf-8-sig", errors="replace").read()


form_log, game_log = os.path.join(tmp, "form.log"), os.path.join(tmp, "game.log")
procs, results = [], {}
try:
    procs.append(start("testform.ps1", form_log))
    procs.append(start("cover.ps1", game_log))
    win.focus_window("Pretend Game")
    time.sleep(0.4)
    open(game_log, "w").write("shown\n")  # forget the Alt tap this test used to focus the game
    game = win.foreground()
    cursor = win.cursor_pos()

    bg.lock("WCU Test Form")
    frame = screen.look()
    print(screen.describe(frame))
    ids = {e["name"] + ":" + e["type"]: i for i, e in frame["elements"].items()}
    pixel = screen.grab(win.window_rect(bg.current())).resize((1, 1)).getpixel((0, 0))
    results["covered window is captured, not the cover"] = sum(pixel) > 300

    log, ok = actions.run_batch([f"click {ids['Subject:edit']}", "type typed behind ",
                                 f"click {ids['Subject:edit']}", "type the game", f"click {ids['Save:button']}",
                                 'wait_for "Saved:" 5'])
    print("\n".join(log))
    results["typed and saved in background"] = ok and "saved:typed behind the game" in read(form_log)

    screen.look()
    log, ok = actions.run_batch([f"set {ids['Subject:edit']} replaced", f"click {ids['Save:button']}"])
    print("\n".join(log))
    time.sleep(0.3)
    results["set replaces a field"] = ok and "saved:replaced\n" in read(form_log).replace("\r", "")

    frame = screen.look()
    box = frame["elements"][ids["Subject:edit"]]
    x, y = screen.to_image(frame, box["rect"][0] + 3, (box["rect"][1] + box["rect"][3]) // 2)
    log, ok = actions.run_batch([f"click {x} {y}", "type >> ", f"click {ids['Save:button']}"])
    print("\n".join(log))
    time.sleep(0.3)
    results["click at a point moves the cursor"] = ok and "saved:>> replaced" in read(form_log)

    screen.look()
    log, ok = actions.run_batch([f"click {ids['Delete everything:button']}"])
    results["delete still gated"] = not ok and "NEEDS CONFIRMATION" in log[0] and "deleted" not in read(form_log)
    log, ok = actions.run_batch([f"click {ids['Password:edit']}", "type hunter2"])
    results["password still refused"] = not ok and "PASSWORD" in " ".join(log)
    log, ok = actions.run_batch(["launch notepad"])
    results["launch refused while locked"] = not ok and "LOCKED" in log[0]

    def pings():
        return read(form_log).split().count("ping")

    frame = screen.look()
    ping = next(i for i, e in frame["elements"].items() if e["name"] == "Ping")
    log, ok = actions.run_batch([f"click {ping}"])
    print("\n".join(log))
    time.sleep(0.5)
    print("strict mode: toolbar button received the click:", pings() == 1)
    results["strict toolbar click leaves focus alone"] = win.foreground() == game

    bg.lock("WCU Test Form", allow_raise=True)
    frame = screen.look()
    ping = next(i for i, e in frame["elements"].items() if e["name"] == "Ping")
    before = pings()
    log, ok = actions.run_batch([f"click {ping}"])
    print("\n".join(log))
    time.sleep(0.5)
    print("allow-raise: received:", pings() > before, "| focus stayed on the game:", win.foreground() == game)
    results["allow-raise reaches the toolbar button"] = pings() > before
    win.focus_window("Pretend Game")  # undo any raise before the checks below
    open(game_log, "w").write("shown\n")

    if read(game_log).strip() != "shown":
        print("game log:", read(game_log))
    results["game kept focus"] = win.foreground() == game
    results["mouse never moved"] = win.cursor_pos() == cursor
    results["no input reached the game"] = read(game_log).strip() == "shown"
finally:
    bg.unlock()
    for p in procs:
        p.kill()
        p.wait()
    shutil.rmtree(tmp, ignore_errors=True)

for name, passed in results.items():
    print("PASS" if passed else "FAIL", name)
sys.exit(0 if len(results) == 12 and all(results.values()) else 1)
