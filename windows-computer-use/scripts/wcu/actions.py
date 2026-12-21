"""The action language, the safety gates, and batch execution."""
import contextlib
import json
import os
import re
import time

from . import bg, cdp, draw, screen, uia, win


class Refused(Exception):
    """The action was deliberately not performed. The message says why and what to do."""


POINT_VERBS = {"click": ("left", 1), "double_click": ("left", 2), "triple_click": ("left", 3),
               "right_click": ("right", 1), "middle_click": ("middle", 1)}
VERBS = set(POINT_VERBS) | {"move", "drag", "scroll", "type", "set", "key", "hold", "wait", "wait_for",
                            "focus", "launch", "goto"}

RISKY_NAME = re.compile(
    r"\b(send|delete|remove|discard|erase|format (drive|disk)|submit|post|publish|pay|buy|purchase|"
    r"place order|checkout|transfer|uninstall|empty (the )?(recycle bin|trash)|"
    r"sign ?out|log ?out|shut ?down|restart|reset|overwrite|replace file|don'?t save)\b", re.I)
COMPOSE_NAME = re.compile(r"\b(message|compose|reply|chat|comment|tweet)\b", re.I)
RISKY_KEYS = {"shift+delete", "ctrl+enter", "ctrl+return", "alt+f4"}
RUNNABLE = (".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".reg", ".scr", ".hta", ".lnk", ".jar", ".py")


def parse(line):
    """'confirm click e3' -> ('click', 'e3', True). Returns None for blanks and comments."""
    line = line.lstrip().rstrip("\r\n")
    if not line.strip() or line.startswith("#"):
        return None
    confirmed = False
    if line.lower().startswith("confirm "):
        confirmed, line = True, line[8:].strip()
    verb, _, rest = line.partition(" ")
    verb = verb.lower()
    if verb not in VERBS:
        raise ValueError(f"unknown action {verb!r}; valid: {', '.join(sorted(VERBS))}")
    return verb, rest if verb in ("type", "set") else rest.strip(), confirmed


def text_arg(rest):
    """Verbatim text, so Windows paths survive. Wrap in double quotes to use \\n or \\t escapes."""
    if len(rest) >= 2 and rest[0] == rest[-1] == '"':
        try:
            return json.loads(rest)
        except ValueError:
            return rest[1:-1]
    return rest


def normalise_combo(combo):
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    alias = {"control": "ctrl", "del": "delete", "super": "win", "cmd": "win"}
    parts = [alias.get(p, p) for p in parts]
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    return "+".join(sorted(parts, key=lambda p: order.get(p, 4)))


def check_gate(verb, confirmed, element=None, combo=None, target=None):
    """Raise unless the action is safe to perform without the user's explicit go-ahead."""
    if confirmed:
        return
    reason = None
    if verb in POINT_VERBS and element and RISKY_NAME.search(element.get("name", "")):
        reason = f"the target is {element['name']!r}"
    elif verb == "key" and combo:
        if combo in RISKY_KEYS:
            reason = f"{combo} can send or destroy things"
        elif combo in ("enter", "space") and element:
            if element.get("type") == "button" and RISKY_NAME.search(element.get("name", "")):
                reason = f"{combo} would press {element['name']!r}"
            elif combo == "enter" and element.get("type") in ("edit", "document") \
                    and COMPOSE_NAME.search(element.get("name", "")):
                reason = f"enter in {element['name']!r} may send it"
        elif combo == "delete" and element and element.get("type") in ("listitem", "dataitem", "treeitem"):
            reason = f"delete on {element.get('name')!r} removes it"
    elif verb == "launch" and target and (target.lower().endswith(RUNNABLE) and os.path.dirname(target)):
        reason = f"{target!r} runs a program from a path"
    if reason:
        raise Refused(f"NEEDS CONFIRMATION: {reason}. Ask the user; only if they say yes, "
                      f"repeat the action prefixed with `confirm`.")


class Runner:
    def __init__(self, state, guard=None):
        self.state = state
        self.guard = guard
        self.first = True

    def _target(self, tokens):
        """Consume 'e7' or 'x y' from tokens -> (screen_x, screen_y, element_or_None)."""
        if not tokens:
            raise ValueError("missing target (element id like e7, or x y)")
        if re.fullmatch(r"e\d+", tokens[0]):
            eid = tokens.pop(0)
            known = self.state.get("elements", {}).get(eid)
            if not known:
                raise ValueError(f"{eid} is not in the last frame")
            l, t, r, b = known["rect"]
            x, y = (l + r) // 2, (t + b) // 2
            now = uia.at_point(x, y)
            if now and known["name"] and now["name"] and now["name"] != known["name"] \
                    and known["type"] not in ("edit", "document", "listitem", "treeitem", "dataitem"):
                raise Refused(f"STALE: {eid} was {known['name']!r} but {now['name']!r} is there now. Look again.")
            return x, y, known
        if len(tokens) < 2:
            raise ValueError("coordinates need both x and y")
        x, y = screen.to_screen(self.state, float(tokens.pop(0).rstrip(",")), float(tokens.pop(0)))
        return x, y, uia.at_point(x, y)

    def _aborted(self):
        return bool(self.guard and self.guard.interrupted)

    def run(self, line):
        parsed = parse(line)
        if parsed is None:
            return None
        verb, rest, confirmed = parsed

        if os.path.exists(screen.STOP):
            raise Refused("STOPPED by the user (Esc twice or `stop`). Do nothing until the user says to resume.")
        if self._aborted():
            raise Refused(f"INTERRUPTED: {self.guard.interrupted}. Their input wins; look again before acting.")
        uses_screen = verb not in ("wait", "wait_for", "focus", "launch", "goto")
        if uses_screen:
            if not self.state:
                raise Refused("NO FRAME: run `see` before acting.")
            if self.first and self.state.get("hwnd") != win.foreground():
                raise Refused("STALE: a different window is active than in the last frame. Look again.")
            if win.foreground_blocks_input():
                raise Refused("BLOCKED: the active window runs as administrator; Windows ignores injected "
                              "input. Ask the user to do this step.")
            self.first = False

        if verb in POINT_VERBS or verb == "move":
            tokens = rest.split()
            x, y, element = self._target(tokens)
            if verb == "move":
                win.move(x, y)
            else:
                check_gate(verb, confirmed, element=element)
                button, count = POINT_VERBS[verb]
                win.click(x, y, button, count)
        elif verb == "drag":
            tokens = rest.split()
            x1, y1, source = self._target(tokens)
            x2, y2, dest = self._target(tokens)
            if not confirmed and dest and re.search(r"recycle bin|trash", dest.get("name", ""), re.I):
                raise Refused("NEEDS CONFIRMATION: dragging onto the Recycle Bin. Ask the user first.")
            win.drag(x1, y1, x2, y2)
        elif verb == "scroll":
            tokens = rest.split()
            if not tokens or tokens[0] not in ("up", "down", "left", "right"):
                raise ValueError("usage: scroll up|down|left|right [notches] [e7 | x y]")
            direction = tokens.pop(0)
            # "scroll down 5", "... 5 e3", "... 5 x y" carry a count; "... x y" does not.
            counted = tokens and tokens[0].isdigit() and (len(tokens) != 2 or tokens[1].startswith("e"))
            notches = int(tokens.pop(0)) if counted else 3
            if tokens:
                x, y, _ = self._target(tokens)
            else:
                l, t, r, b = win.window_rect(self.state["hwnd"])
                x, y = (l + r) // 2, (t + b) // 2
            win.move(x, y)
            win.scroll(direction, max(1, min(50, notches)))
        elif verb == "type":
            field = uia.focused()
            if field and field["password"]:
                raise Refused("PASSWORD FIELD: never type credentials. Ask the user to enter it themselves.")
            text = text_arg(rest)
            if not confirmed and "\n" in text and field and COMPOSE_NAME.search(field["name"]):
                raise Refused("NEEDS CONFIRMATION: a newline in this box may send the message.")
            typed = win.type_text(text, self._aborted)
            if typed < len(text):
                raise Refused(f"INTERRUPTED after {typed} of {len(text)} characters: {self.guard.interrupted}.")
        elif verb == "goto":
            raise ValueError("`goto` needs an attached browser; here use `launch https://...`")
        elif verb == "set":
            raise ValueError("`set` is for locked windows; here use click, `key ctrl+a`, then type")
        elif verb == "key":
            combo, _, times = rest.partition(" ")
            check_gate(verb, confirmed, element=uia.focused(), combo=normalise_combo(combo))
            for _ in range(max(1, min(50, int(times or 1)))):
                win.chord(combo)
                time.sleep(0.02)
        elif verb == "hold":
            combo, _, secs = rest.partition(" ")
            check_gate("key", confirmed, combo=normalise_combo(combo))
            codes = [win.vk_for(k) for k in combo.split("+")]
            try:
                for c in codes:
                    win.key_event(c, True)
                self._sleep(min(10.0, float(secs or 1)))
            finally:
                for c in reversed(codes):
                    win.key_event(c, False)
        elif verb == "wait":
            self._sleep(min(30.0, float(rest or 1)))
        elif verb == "wait_for":
            self._wait_for(rest)
        elif verb == "focus":
            win.focus_window(text_arg(rest))
        elif verb == "launch":
            target = text_arg(rest)
            check_gate("launch", confirmed, target=target)
            os.startfile(target)
            time.sleep(0.6)
        if not uses_screen:
            self.first = False
        time.sleep(0.05)
        return f"ok: {line.strip()[:80]}"

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self._aborted():
            time.sleep(min(0.05, max(0, end - time.monotonic())))

    def _wait_for(self, rest):
        m = re.fullmatch(r'(".*"|.+?)(?:\s+(\d+(?:\.\d+)?))?', rest)
        if not m:
            raise ValueError('usage: wait_for "text in a title or element" [seconds]')
        needle, timeout = text_arg(m[1]).lower(), min(60.0, float(m[2] or 10))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            hwnd = win.foreground()
            if needle in win.window_title(hwnd).lower():
                return
            if any(needle in (e["name"] + " " + e["value"]).lower()
                   for e in uia.elements(hwnd, (-10**6, -10**6, 10**6, 10**6), 400)):
                return
            if self._aborted():
                return
            time.sleep(0.2)
        raise Refused(f"TIMEOUT: {needle!r} did not appear within {timeout:g}s.")


class BackgroundRunner(Runner):
    """The same language, confined to the locked window and never touching real input."""

    def _element(self, tokens):
        """-> (screen point, element or None). Coordinates resolve within the locked window only."""
        if not tokens:
            raise ValueError("missing target (element id like e7, or x y)")
        elements = self.state.get("elements", {})
        if re.fullmatch(r"e\d+", tokens[0]):
            eid = tokens.pop(0)
            if eid not in elements:
                raise ValueError(f"{eid} is not in the last frame")
            l, t, r, b = elements[eid]["rect"]
            return ((l + r) // 2, (t + b) // 2), elements[eid]
        if len(tokens) < 2:
            raise ValueError("coordinates need both x and y")
        x, y = screen.to_screen(self.state, float(tokens.pop(0).rstrip(",")), float(tokens.pop(0)))
        under = [e for e in elements.values()
                 if e["rect"][0] <= x < e["rect"][2] and e["rect"][1] <= y < e["rect"][3]]
        under.sort(key=lambda e: (e["rect"][2] - e["rect"][0]) * (e["rect"][3] - e["rect"][1]))
        return (x, y), under[0] if under else None

    def run(self, line):
        parsed = parse(line)
        if parsed is None:
            return None
        verb, rest, confirmed = parsed
        if verb == "wait":
            return super().run(line)
        if os.path.exists(screen.STOP):
            raise Refused("STOPPED by the user. Do nothing until the user says to resume.")
        if self._aborted():
            raise Refused(f"INTERRUPTED: {self.guard.interrupted}. Look again before acting.")
        if verb in ("focus", "launch", "hold", "move"):
            raise Refused(f"LOCKED: `{verb}` would take over the user's desktop. It is off in background mode.")
        data = bg.load()
        hwnd = bg.current(data)
        if verb == "goto":
            raise ValueError("`goto` needs an attached browser; this lock is on a window")
        if verb == "wait_for":
            self._wait_for_window(rest, hwnd)
            return f"ok: {line.strip()[:80]}"
        if not self.state.get("locked") or self.first and self.state.get("hwnd") != hwnd:
            raise Refused("STALE: look at the locked window first (`see`).")
        self.first = False
        before = win.foreground()
        note = ""

        if verb in POINT_VERBS:
            aimed = not re.match(r"e\d+", rest)
            point, element = self._element(rest.split())
            check_gate(verb, confirmed, element=element)
            element = element and dict(element)
            note = bg.activate(hwnd, element, point, *POINT_VERBS[verb], aimed=aimed)
            bg.remember_target(element)
        elif verb == "drag":
            tokens = rest.split()
            start, _ = self._element(tokens)
            end, dest = self._element(tokens)
            check_gate("click", confirmed, element=dest)
            bg.drag(hwnd, start, end)
            note = "posted drag; verify it took effect"
        elif verb == "scroll":
            tokens = rest.split()
            if not tokens or tokens[0] not in ("up", "down", "left", "right"):
                raise ValueError("usage: scroll up|down|left|right [notches] [e7 | x y]")
            direction = tokens.pop(0)
            counted = tokens and tokens[0].isdigit() and (len(tokens) != 2 or tokens[1].startswith("e"))
            notches = max(1, min(50, int(tokens.pop(0)) if counted else 3))
            if tokens:
                point, element = self._element(tokens)
            else:
                l, t, r, b = win.window_rect(hwnd)
                point, element = ((l + r) // 2, (t + b) // 2), None
            note = bg.scroll(hwnd, element, point, direction, notches)
        elif verb in ("type", "set"):
            if verb == "set":
                eid, _, rest = rest.partition(" ")
                _, element = self._element([eid])
            else:
                element = data.get("target")
            if not element:
                raise ValueError("no field selected: `click e7` first, or use `set e7 text`")
            if element["password"]:
                raise Refused("PASSWORD FIELD: never type credentials. Ask the user to enter it themselves.")
            text = text_arg(rest)
            if not confirmed and "\n" in text and COMPOSE_NAME.search(element["name"]):
                raise Refused("NEEDS CONFIRMATION: a newline in this box may send the message.")
            note = bg.set_text(hwnd, element, text, replace=verb == "set")
        elif verb == "key":
            combo, _, times = rest.partition(" ")
            check_gate(verb, confirmed, element=data.get("target"), combo=normalise_combo(combo))
            for _ in range(max(1, min(50, int(times or 1)))):
                bg.post_key(hwnd, data.get("target"), combo)
                time.sleep(0.02)
            note = "posted key; verify it took effect"

        time.sleep(0.05)
        if win.foreground() != before and win.foreground() == hwnd and before:
            win.user32.SetForegroundWindow(before)
            note += " (the app pulled itself to the front; tried to hand focus back)"
        return f"ok: {line.strip()[:80]}" + (f" [{note}]" if note else "")

    def _wait_for_window(self, rest, hwnd):
        m = re.fullmatch(r'(".*"|.+?)(?:\s+(\d+(?:\.\d+)?))?', rest)
        if not m:
            raise ValueError('usage: wait_for "text" [seconds]')
        needle, timeout = text_arg(m[1]).lower(), min(60.0, float(m[2] or 10))
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self._aborted():
            hwnd = bg.current()
            if needle in win.window_title(hwnd).lower() or any(
                    needle in (e["name"] + " " + e["value"]).lower()
                    for e in uia.elements(hwnd, (-10**6, -10**6, 10**6, 10**6), 400)):
                return
            time.sleep(0.2)
        raise Refused(f"TIMEOUT: {needle!r} did not appear within {timeout:g}s.")


class BrowserRunner(BackgroundRunner):
    """The same language sent into an attached browser tab. Windows input is never involved."""

    def run(self, line):
        parsed = parse(line)
        if parsed is None:
            return None
        verb, rest, confirmed = parsed
        if verb == "wait":
            return Runner.run(self, line)
        if os.path.exists(screen.STOP):
            raise Refused("STOPPED by the user. Do nothing until the user says to resume.")
        if self._aborted():
            raise Refused(f"INTERRUPTED: {self.guard.interrupted}. Look again before acting.")
        if verb in ("focus", "launch", "hold"):
            raise Refused(f"ATTACHED: `{verb}` acts on the desktop. Use `goto` for addresses.")
        data = bg.load()
        with cdp.Page(data) as page:
            note = self._web(page, verb, rest, confirmed)
            time.sleep(0.05)
            if page.dialogs:
                raise Refused(f"a dialog appeared and was DISMISSED: {page.dialogs[-1]!r}. "
                              "Tell the user; do not assume the action happened.")
        return f"ok: {line.strip()[:80]}" + (f" [{note}]" if note else "")

    def _web(self, page, verb, rest, confirmed):
        if verb == "wait_for":
            m = re.fullmatch(r'(".*"|.+?)(?:\s+(\d+(?:\.\d+)?))?', rest)
            if not m:
                raise ValueError('usage: wait_for "text" [seconds]')
            needle, timeout = text_arg(m[1]), min(60.0, float(m[2] or 10))
            end = time.monotonic() + timeout
            while time.monotonic() < end and not self._aborted():
                if page.contains(needle):
                    return ""
                time.sleep(0.2)
            raise Refused(f"TIMEOUT: {needle!r} did not appear within {timeout:g}s.")
        if verb == "goto":
            page.goto(text_arg(rest))
            return ""
        if not self.state.get("locked"):
            raise Refused("NO FRAME: run `see` before acting.")

        def aim(tokens):
            point, known = self._element(tokens)
            now = page.at_point(*point)
            if known and now and known["name"] and now["name"] and known["name"] != now["name"] \
                    and known["type"] != "edit":
                raise Refused(f"STALE: {known['name']!r} was there but {now['name']!r} is now. Look again.")
            return point, now or known

        if verb in POINT_VERBS or verb == "move":
            (x, y), element = aim(rest.split())
            if verb == "move":
                page.mouse("mouseMoved", x, y)
            else:
                check_gate(verb, confirmed, element=element)
                page.click(x, y, *POINT_VERBS[verb])
        elif verb == "drag":
            tokens = rest.split()
            start, _ = aim(tokens)
            end, dest = aim(tokens)
            check_gate("click", confirmed, element=dest)
            page.drag(*start, *end)
        elif verb == "scroll":
            tokens = rest.split()
            if not tokens or tokens[0] not in ("up", "down", "left", "right"):
                raise ValueError("usage: scroll up|down|left|right [notches] [e7 | x y]")
            direction = tokens.pop(0)
            counted = tokens and tokens[0].isdigit() and (len(tokens) != 2 or tokens[1].startswith("e"))
            notches = max(1, min(50, int(tokens.pop(0)) if counted else 3))
            _, _, width, height = self.state["rect"]
            point = self._element(tokens)[0] if tokens else (width // 2, height // 2)
            page.scroll(*point, direction, notches)
        elif verb in ("type", "set"):
            if verb == "set":
                eid, _, rest = rest.partition(" ")
                (x, y), element = aim([eid])
                check_gate("click", confirmed, element=element)
                page.click(x, y)
            field = page.focused()
            if field and field["password"]:
                raise Refused("PASSWORD FIELD (or one that cannot be checked): never type credentials. "
                              "Ask the user to do it.")
            if not field:
                raise ValueError("no field has the cursor: click one first, or use `set e7 text`")
            text = text_arg(rest)
            if not confirmed and "\n" in text and (COMPOSE_NAME.search(field["name"])
                                                   or RISKY_NAME.search(field["submit"])):
                raise Refused("NEEDS CONFIRMATION: a newline here may send or submit.")
            if verb == "set":
                page.key("ctrl+a")
                page.key("delete")
            page.type(text)
        elif verb == "key":
            combo, _, times = rest.partition(" ")
            combo, focused = normalise_combo(combo), page.focused()
            check_gate(verb, confirmed, element=focused, combo=combo)
            if combo == "enter" and not confirmed and focused and RISKY_NAME.search(focused["submit"]):
                raise Refused(f"NEEDS CONFIRMATION: enter would submit {focused['submit']!r}. Ask the user.")
            if combo == "ctrl+v" and focused and focused["password"]:
                raise Refused("PASSWORD FIELD: the user fills this in.")
            for _ in range(max(1, min(50, int(times or 1)))):
                page.key(combo)
        return ""


def make_guard():
    return bg.Watch() if bg.load() else win.Guard()


def make_runner(state, guard=None):
    data = bg.load()
    kind = BrowserRunner if bg.browser(data) else BackgroundRunner if data else Runner
    from .proxy import ModeRunner  # modes, instant commands, open, drawing, redaction, timing
    return ModeRunner(kind(state, guard), state)


def run_batch(lines, guard=True):
    """Execute lines in order, stopping at the first problem. Returns (log, ok)."""
    from . import extras
    state = screen.load_state()
    log, ok, done = [], True, []
    extras.BATCH = str(int(time.time() * 1000))
    watcher = make_guard() if guard else None
    stack = contextlib.ExitStack()
    # Real input on the shared desktop needs the acting lock; a locked window, an attached browser,
    # dry-run and guide mode post nothing, so they never wait for it.
    needs_lock = not bg.load() and extras.get_mode() == "drive"
    try:
        if needs_lock:
            stack.enter_context(extras.acting_lock())
        if watcher:
            watcher.__enter__()
        runner = make_runner(state, watcher)
        for line in lines:
            try:
                result = runner.run(line)
                if result:
                    log.append(result)
                if parse_safe(line) and line.split(None, 1)[0].lower() not in ("say", *draw.DRAW_VERBS):
                    done.append(re.sub(r"(?i)^\s*confirm\s+", "", line.strip()))
            except (Refused, ValueError, RuntimeError, OSError) as e:
                log.append(f"FAILED at `{extras.redact(line.strip())[:80]}`: {extras.redact(str(e))}")
                log.append("Remaining actions were not run.")
                ok = False
                break
        if ok and done:
            extras.save_last_batch(done)
        if watcher and watcher.stop_requested:
            os.makedirs(screen.HOME, exist_ok=True)
            open(screen.STOP, "w").close()
            log.append("STOPPED: the user pressed the stop keys. Do nothing until they ask you to resume.")
            ok = False
    except extras.AgentActing as e:
        log.append(f"REFUSED: {e}")
        ok = False
    finally:
        if watcher:
            watcher.__exit__(None, None, None)
        stack.close()
    return log, ok


def parse_safe(line):
    """True for a line that carries an action (not a blank or a comment)."""
    return bool(line.strip()) and not line.lstrip().startswith("#")
