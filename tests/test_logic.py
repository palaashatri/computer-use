"""Pure-logic tests: no input is injected and nothing on screen is touched."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ["WCU_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "windows-computer-use", "scripts"))
from PIL import Image  # noqa: E402

from wcu import actions, agent, live, mcp, screen, win  # noqa: E402

try:
    from google.genai import types
except ImportError:
    types = None


class Parse(unittest.TestCase):
    def test_confirm_and_comments(self):
        self.assertEqual(actions.parse("confirm click e3"), ("click", "e3", True))
        self.assertIsNone(actions.parse("# looking"))
        with self.assertRaises(ValueError):
            actions.parse("rm -rf /")

    def test_type_keeps_trailing_space(self):
        self.assertEqual(actions.parse("type hello \n"), ("type", "hello ", False))
        self.assertEqual(actions.parse("click e1  "), ("click", "e1", False))

    def test_type_keeps_windows_paths(self):
        self.assertEqual(actions.text_arg(r"C:\Users\n\temp"), r"C:\Users\n\temp")
        self.assertEqual(actions.text_arg(r'"a\nb"'), "a\nb")


class Gate(unittest.TestCase):
    def blocked(self, *a, **k):
        with self.assertRaises(actions.Refused):
            actions.check_gate(*a, **k)

    def test_risky(self):
        self.blocked("click", False, element={"name": "Send"})
        self.blocked("click", False, element={"name": "Delete everything"})
        self.blocked("key", False, combo="shift+delete")
        self.blocked("key", False, combo="enter", element={"type": "edit", "name": "Message #general"})
        self.blocked("launch", False, target=r"C:\x\setup.exe")

    def test_safe_and_confirmed(self):
        actions.check_gate("click", False, element={"name": "Save"})
        actions.check_gate("click", False, element={"name": "Format"})
        actions.check_gate("click", True, element={"name": "Send"})
        actions.check_gate("launch", False, target="notepad")


class Coordinates(unittest.TestCase):
    state = {"rect": [3440, -232, 4520, 1688], "scale": 0.5, "size": [540, 960]}

    def test_pixel_on_offset_monitor(self):
        self.assertEqual(screen.to_screen(self.state, 100, 200), (3640, 168))
        self.assertEqual(screen.to_image(self.state, 3640, 168), (100, 200))
        with self.assertRaises(ValueError):
            screen.to_screen(self.state, 900, 10)

    def test_norm1000(self):
        state = dict(self.state, coords="norm1000")
        self.assertEqual(screen.to_screen(state, 500, 500), (3980, 728))


class Settle(unittest.TestCase):
    def test_waits_for_motion_to_end(self):
        frames = iter([Image.new("L", (192, 108), v) for v in (0, 90, 180)])
        last = Image.new("L", (192, 108), 255)
        self.assertGreater(screen.settle(None, grab_fn=lambda _: next(frames, last)), 0.4)


class Takeover(unittest.TestCase):
    def test_injected_ignored_physical_wins(self):
        g = win.Guard()
        g.on_event("key", True, vk=0x1B)
        self.assertIsNone(g.interrupted)
        g.on_event("move", False, pos=(0, 0))
        g.on_event("move", False, pos=(3, 0))
        self.assertIsNone(g.interrupted, "desk jitter is not a takeover")
        g.on_event("move", False, pos=(90, 0))
        self.assertEqual(g.interrupted, "you moved the mouse")
        g.on_event("key", False, vk=0x1B)
        g.on_event("key", False, vk=0x1B)
        self.assertTrue(g.stop_requested)

    def test_stop_file_blocks(self):
        os.makedirs(screen.HOME, exist_ok=True)
        open(screen.STOP, "w").close()
        try:
            with self.assertRaises(actions.Refused):
                actions.Runner({}).run("wait 0")
        finally:
            os.remove(screen.STOP)


class Mcp(unittest.TestCase):
    def test_handshake_and_errors(self):
        self.assertIsNone(mcp.handle({"method": "notifications/initialized"}))
        names = [t["name"] for t in mcp.handle({"id": 1, "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(names, ["see", "do", "windows", "lock", "browser", "child", "zoom", "watch", "mode", "note", "replay", "point"])
        bad = mcp.handle({"id": 2, "method": "tools/call", "params": {"name": "nope"}})
        self.assertTrue(bad["result"]["isError"])


class Live(unittest.TestCase):
    def test_fallback_reasons(self):
        self.assertTrue(live.supports_live("models/gemini-4-live"))
        self.assertFalse(live.supports_live("some-vision-model"))
        with self.assertRaises(live.Unavailable):
            live.run("x", "some-vision-model")
        with self.assertRaises(live.Unavailable):
            live.run("x", api_key=None, voice=False)

    @unittest.skipUnless(types, "google-genai not installed")
    def test_session_streams_video_and_answers_tool_calls(self):
        sent = {"video": 0, "text": [], "tools": []}
        finished = threading.Event()

        class Fake:
            async def send_realtime_input(self, video=None, audio=None, text=None):
                if video:
                    self.assert_jpeg = video.data[:2] == b"\xff\xd8"
                    sent["video"] += self.assert_jpeg
                if text:
                    sent["text"].append(text)

            async def send_tool_response(self, function_responses):
                sent["tools"] += function_responses
                finished.set()

            async def receive(self):
                import asyncio
                if not finished.is_set():
                    yield types.LiveServerMessage(tool_call=types.LiveServerToolCall(
                        function_calls=[types.FunctionCall(id="1", name="do", args={"actions": ["wait 0"]})]))
                await asyncio.sleep(60)

        class Connect:
            def __init__(self, model, config):
                types.LiveConnectConfig.model_validate(config)  # the real SDK must accept it

            async def __aenter__(self):
                return Fake()

            async def __aexit__(self, *a):
                return False

        class Client:
            class aio:
                class live:
                    connect = Connect

        class Desk(live.Session):  # no screen access in unit tests
            def frame_jpeg(self):
                return b"\xff\xd8frame"

            def do(self, lines):
                return "did " + lines[0]

        def console(loop, lines, pending, ready):
            finished.wait(10)
            import time
            time.sleep(0.2)
            loop.call_soon_threadsafe(lines.put_nowait, "quit")

        original = live.Session, live._read_console
        live.Session, live._read_console = Desk, console
        try:
            result = live.run("do the thing", voice=False, client=Client(), show=lambda *_: None)
        finally:
            live.Session, live._read_console = original
        self.assertEqual(result, "live session ended")
        self.assertEqual(sent["text"], ["do the thing"])
        self.assertGreaterEqual(sent["video"], 1)
        self.assertEqual(sent["tools"][0].response, {"result": "did wait 0"})


class Stream(unittest.TestCase):
    def test_lines_arrive_before_reply_ends(self):
        release = threading.Event()

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                for i, piece in enumerate(["click ", "e1\ndo", "ne ok"]):
                    if i == 2:
                        release.wait(5)
                    chunk = json.dumps({"choices": [{"delta": {"content": piece}}]})
                    self.wfile.write(f"data: {chunk}\n\n".encode())
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            lines = agent.stream_lines(f"http://127.0.0.1:{server.server_port}/v1", "m", None, [])
            self.assertEqual(next(lines), "click e1")
            self.assertFalse(release.is_set())
            release.set()
            self.assertEqual(list(lines), ["done ok"])
        finally:
            release.set()
            server.shutdown()


class FocusSafety(unittest.TestCase):
    """Accessibility commands can pull an app forward, so they are opt-in."""

    def click(self, allowed):
        from unittest import mock
        from wcu import bg
        used = []
        pattern = mock.Mock()
        with mock.patch.object(bg, "may_raise", lambda: allowed), \
                mock.patch.object(bg, "_live_element", lambda *a: object()), \
                mock.patch.object(bg, "_native_control", lambda *a: None), \
                mock.patch.object(bg, "_pattern", lambda *a: used.append(a[1]) or pattern), \
                mock.patch.object(bg, "_child_at", lambda *a: (1, 0)), \
                mock.patch.object(bg, "_post", lambda *a: None):
            note = bg.activate(1, {"rid": [1], "type": "button"}, (5, 5), "left", 1)
        return note, used

    def test_off_by_default(self):
        note, used = self.click(False)
        self.assertEqual(used, [])
        self.assertIn("posted click", note)

    def test_opt_in(self):
        note, used = self.click(True)
        self.assertEqual((note, used), ("invoke", [10000]))


class ChildRelay(unittest.TestCase):
    """The file relay into the child session, run here without any child session."""

    def test_moved_apps(self):
        from wcu import child
        before = {"steam.exe": {1}, "drive.exe": {1}, "both.exe": {1}, "svc.exe": {0}}
        after = {"steam.exe": {3}, "drive.exe": {1}, "both.exe": {1, 3}, "svc.exe": {0}, "new.exe": {3}}
        self.assertEqual(child.moved(before, after, 1, 3), ["steam.exe"])
        self.assertIn(os.getpid() and "python.exe", child._apps())

    def test_round_trip_and_refusal(self):
        import json, tempfile
        from wcu import child
        with tempfile.TemporaryDirectory() as d:
            for argv, code, words in [(["windows"], 0, ""), (["agent", "x"], 2, "refused")]:
                request = os.path.join(d, "a.req")
                child._write(request, {"argv": argv, "stdin": ""})
                child.serve_one(d, request)
                with open(os.path.join(d, "a.res"), encoding="utf-8") as f:
                    reply = json.load(f)
                self.assertEqual(reply["code"], code, reply["output"])
                self.assertIn(words, reply["output"])
        with self.assertRaises(ValueError):
            child.run(["agent"])


if __name__ == "__main__":
    unittest.main()
