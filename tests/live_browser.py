"""Live test of the browser route with a headless Edge: nothing appears on screen."""
import os, shutil, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

tmp = tempfile.mkdtemp()
os.environ["WCU_HOME"] = os.path.join(tmp, "home")
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "windows-computer-use", "scripts"))
from wcu import actions, bg, cdp, screen, win

HTML = b"""<!doctype html><title>WCU Web Test</title><body style="font:16px sans-serif">
<input id=s aria-label=Subject> <input type=password aria-label=Password>
<button id=save>Save</button> <button id=del>Delete everything</button>
<button id=ask>Ask me</button> <div id=out>Idle</div>
<div id=blob style="width:80px;height:40px;background:#c36;margin:20px"></div>
<form onsubmit="log('submitted');return false"><input aria-label=Note><button>Send</button></form>
<div contenteditable=true aria-label=Editor style="border:1px solid;width:300px">hello world</div>
<script>
window.events = []; const log = m => { events.push(m); out.textContent = m };
save.onclick = () => log('saved:' + s.value); del.onclick = () => log('deleted');
ask.onclick = () => log('answer:' + confirm('Wipe the disk?'));
blob.onmousedown = e => log('blob:' + e.isTrusted);
</script>"""


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(HTML)

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
results, port = {}, None


def events():
    with cdp.Page(bg.load()) as page:
        return page.js("window.events")


def run(*lines):
    screen.look()
    log, ok = actions.run_batch(list(lines))
    print("\n".join(log))
    return " ".join(log), ok


try:
    cursor, focus = win.cursor_pos(), win.foreground()
    port = cdp.start(url=f"http://127.0.0.1:{server.server_port}/", profile=os.path.join(tmp, "profile"))
    bg.attach(port)
    frame = screen.look()
    print(screen.describe(frame))
    ids = {e["name"] + ":" + e["type"]: i for i, e in frame["elements"].items()}

    _, ok = run(f"click {ids['Subject:edit']}", "type from behind ", "type the game", f"click {ids['Save:button']}")
    results["click and type"] = ok and "saved:from behind the game" in events()
    _, ok = run(f"set {ids['Subject:edit']} replaced", f"click {ids['Save:button']}")
    results["set replaces"] = ok and "saved:replaced" in events()

    # an unlabelled div: invisible to the element list, reachable by coordinates with a real event
    with cdp.Page(bg.load()) as page:
        box = page.js("(r => [r.left + r.width / 2, r.top + r.height / 2])(blob.getBoundingClientRect())")
    x, y = screen.to_image(screen.look(), round(box[0]), round(box[1]))
    _, ok = run(f"click {x} {y}")
    results["coordinates reach unlabelled UI with a trusted event"] = ok and "blob:true" in events()

    text, ok = run(f"click {ids['Delete everything:button']}")
    results["delete gated"] = not ok and "NEEDS CONFIRMATION" in text and "deleted" not in events()
    text, ok = run(f"click {ids['Password:edit']}", "type hunter2")
    results["password refused"] = not ok and "PASSWORD" in text
    text, ok = run(f"click {ids['Note:edit']}", "type hi", "key enter")
    results["enter that submits Send is gated"] = not ok and "NEEDS CONFIRMATION" in text and "submitted" not in events()
    text, ok = run(f"click {ids['Ask me:button']}")
    results["dialog dismissed, not accepted"] = not ok and "DISMISSED" in text and "answer:false" in events()

    frame = screen.look()
    editor = next(i for i, e in frame["elements"].items() if e["name"] == "Editor")
    _, ok = run(f"click {editor}", "key ctrl+a", "type shortcuts work")
    with cdp.Page(bg.load()) as page:
        results["ctrl shortcuts work"] = ok and page.js("document.querySelector('[contenteditable]').innerText") == "shortcuts work"

    text, ok = run("goto file:///C:/Windows/win.ini")
    results["goto refuses file addresses"] = not ok
    text, ok = run("launch notepad")
    results["desktop launch refused"] = not ok and "ATTACHED" in text

    results["mouse and focus untouched"] = win.cursor_pos() == cursor and win.foreground() == focus
finally:
    bg.unlock()
    if port:
        cdp.quit_browser(port)
    server.shutdown()
    time.sleep(1)
    shutil.rmtree(tmp, ignore_errors=True)

for name, passed in results.items():
    print("PASS" if passed else "FAIL", name)
sys.exit(0 if len(results) == 11 and all(results.values()) else 1)
