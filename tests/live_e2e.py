"""Live end-to-end: takeover hooks, MCP over stdio, and the agent loop against a scripted fake model.
Opens its own test window and takes the mouse for a few seconds. Do not touch the PC while it runs."""
import sys

if "--take-over" not in sys.argv:
    sys.exit("This test TAKES OVER the real mouse and keyboard. Run it only when nobody is using the PC, with --take-over.")

import json, os, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

tmp = tempfile.mkdtemp()
os.environ["WCU_HOME"] = tmp
here = os.path.dirname(os.path.abspath(__file__))
scripts = os.path.join(here, "..", "windows-computer-use", "scripts")
sys.path.insert(0, scripts)
from wcu import agent, screen, win

log = os.path.join(tmp, "form.log")
form = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                         os.path.join(here, "testform.ps1"), "-Log", log],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
results = {}
try:
    for _ in range(60):
        if os.path.exists(log):
            break
        time.sleep(0.25)
    win.focus_window("WCU Test Form")

    # Hooks: an input without our tag must look like the user; our own must not.
    with win.Guard() as g:
        time.sleep(0.4)
        win.key_event(0x7E, True); win.key_event(0x7E, False)  # F15, ours
        time.sleep(0.2)
        results["own input ignored"] = g.interrupted is None
        for down in (0, 2, 0, 2):  # Esc twice, untagged, as a person's keyboard would look
            win._send([win.INPUT(type=1, u=win._INPUTUNION(ki=win.KEYBDINPUT(0x1B, 0, down, 0, 0)))])
        time.sleep(0.3)
        results["foreign input interrupts"] = g.interrupted is not None
        results["double Esc requests stop"] = g.stop_requested

    # MCP over a real stdio pipe.
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "see", "arguments": {}}}]
    out = subprocess.run([sys.executable, os.path.join(scripts, "wcu.py"), "mcp"],
                         input="".join(json.dumps(r) + "\n" for r in requests).encode(),
                         capture_output=True, timeout=30).stdout.decode()
    replies = [json.loads(x) for x in out.splitlines()]
    content = replies[1]["result"]["content"]
    results["mcp returns inline image"] = content[1]["type"] == "image" and "Delete everything" in content[0]["text"]

    # Agent loop: a fake model that reads the element list and tries to self-confirm a delete.
    turns, questions = [], []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = body["messages"][-1]["content"][0]["text"]
            ids = {l.split("'")[1]: l.split()[0] for l in text.splitlines() if l.startswith("  e")}
            turns.append(text)
            reply = [f"click {ids['Subject']}\ntype from the agent\nclick {ids['Save']}\n",
                     f"confirm click {ids['Delete everything']}\n", "done finished\n"][len(turns) - 1]
            self.send_response(200); self.end_headers()
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': reply}}]})}\n\ndata: [DONE]\n\n".encode())

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    win.focus_window("WCU Test Form")
    answer = agent.run("test", f"http://127.0.0.1:{server.server_port}/v1", "fake",
                       ask=lambda q: questions.append(q) or "n", show=lambda *_: None)
    server.shutdown()
    text = open(log, encoding="utf-8-sig").read()
    results["agent finished"] = answer == "finished"
    results["agent typed and saved"] = "saved:from the agent" in text
    results["model cannot self-confirm"] = bool(questions) and "deleted" not in text
finally:
    form.kill()
    form.wait()
    __import__("shutil").rmtree(tmp, ignore_errors=True)

for name, passed in results.items():
    print("PASS" if passed else "FAIL", name)
sys.exit(0 if len(results) == 7 and all(results.values()) else 1)
