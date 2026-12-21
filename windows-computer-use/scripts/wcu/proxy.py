"""The layer between a batch and the real runners: modes, instant commands, `open`, drawing, `say`,
redaction and timing (ideas from Freefall, MIT). Everything still reaches the same safety gate."""
import json
import os
import re
import time

from . import actions, bg, draw, extras, instant, links, overlay, screen, win
from .actions import Refused, POINT_VERBS, check_gate, text_arg

ACTING = set(POINT_VERBS) | {"move", "drag", "scroll", "type", "set", "key", "hold", "focus", "launch", "goto", "open"}
NATIVE_SCROLL = re.compile(r"scroll\s+(up|down|left|right)(\s+\d+)?(\s+(e\d+|-?[\d.]+,?\s+-?[\d.]+))?", re.I)
FOLDERS = {"downloads": "shell:Downloads", "documents": "shell:Personal", "desktop": "shell:Desktop",
           "pictures": "shell:My Pictures", "music": "shell:My Music", "videos": "shell:My Video"}
SCROLL_FILE = os.path.join(screen.HOME, "last-scroll.json")


class ModeRunner:
    def __init__(self, inner, state):
        self.inner, self.state = inner, state

    # -------------------------------------------------------------- entry
    def run(self, line):
        raw = line.strip()
        if not raw or raw.startswith("#"):
            return None
        started = time.perf_counter()
        ok = False
        try:
            out = self._route(raw)
            ok = True
            return extras.redact(out) if out else out
        except (Refused, ValueError, RuntimeError, OSError) as e:
            raise type(e)(extras.redact(str(e))) from None
        finally:
            extras.log_timing(batch=extras.BATCH, line=raw.split(None, 1)[0][:20],  # the verb only: typed text never reaches the log
                              
                              dispatch_ms=(time.perf_counter() - started) * 1000, ok=ok)

    # -------------------------------------------------------------- routing
    def _route(self, raw):
        confirmed = raw.lower().startswith("confirm ")
        body = raw[8:].strip() if confirmed else raw
        word, _, rest = body.partition(" ")
        word = word.lower()
        if word in draw.DRAW_VERBS:
            return self._draw(body)
        if word == "say":
            return extras.say(text_arg(rest.strip()))
        if self._wants_instant(word, body):
            return self._instant(body, confirmed)
        mode = extras.get_mode()
        if word == "open":
            return self._open(text_arg(rest.strip()), confirmed, mode)
        if word in ACTING:
            if mode == "guide":
                raise Refused(f"GUIDE MODE: `{word}` would act. In guide mode explain, then `point` or draw "
                              "(circle, box, arrow, step, label) and let the user do it.")
            if mode == "dry-run":
                return self._dry(word, rest, confirmed)
        out = self.inner.run(raw)
        if word == "scroll":
            self._remember_scroll(rest)
        return out

    def _wants_instant(self, word, body):
        if word in ("open", "say") or word in draw.DRAW_VERBS:
            return False
        if word not in actions.VERBS:
            return True
        if word == "scroll":
            return not NATIVE_SCROLL.fullmatch(body)
        return word in ("click", "double_click", "right_click") and body.strip().lower() == word

    # -------------------------------------------------------------- instant commands
    def _app(self):
        data = bg.load()
        if bg.browser(data):
            return "chrome"  # an attached browser tab is a browser
        return extras.process_name(bg.current(data) if data else win.foreground())

    def _instant(self, body, confirmed):
        last = None
        try:
            with open(SCROLL_FILE, encoding="utf-8") as f:
                last = tuple(json.load(f))
        except (OSError, ValueError):
            pass
        intent = instant.match(body, last, time.time(), self._app())
        if intent is None:
            first = body.split(None, 1)[0]
            raise ValueError(f"{first!r} is not an action or an instant command. Actions: "
                             f"{', '.join(sorted(actions.VERBS))}, open, say, "
                             f"{', '.join(sorted(draw.DRAW_VERBS))}. Phrases like `scroll down a page`, "
                             "`next tab`, `find` (browsers only) or `again` also work.")
        if not self.state:
            raise Refused("NO FRAME: run `see` before acting.")
        l, t, r, b = self.state["rect"]
        pointer = None
        if intent.kind == "click" and not bg.load():
            sx, sy = win.cursor_pos()
            if l <= sx < r and t <= sy < b:
                pointer = tuple(round(v) for v in screen.to_image(self.state, sx, sy))
        try:
            lines = instant.plan(intent, b - t, pointer)
        except instant.InstantError as e:
            raise ValueError(str(e)) from None
        results = [self.run(("confirm " if confirmed else "") + ln) for ln in lines]
        return " | ".join(x for x in results if x) or f"ok: {body[:60]}"

    @staticmethod
    def _remember_scroll(rest):
        m = NATIVE_SCROLL.fullmatch("scroll " + rest.strip())
        if m and m.group(1).lower() in ("up", "down"):
            n = int(m.group(2) or 3) * (1 if m.group(1).lower() == "down" else -1)
            os.makedirs(screen.HOME, exist_ok=True)
            with open(SCROLL_FILE, "w", encoding="utf-8") as f:
                json.dump([time.time(), n], f)

    # -------------------------------------------------------------- drawing
    def _draw(self, body):
        if bg.load():
            raise Refused("LOCKED: drawing happens on the user's own screen, which is off in background mode.")
        if not self.state:
            raise Refused("NO FRAME: run `see` before drawing.")
        marks = draw.parse(body, self.state)
        if not marks:
            overlay.clear()
            return "ok: cleared"
        overlay.show(marks, add=True)
        return f"ok: drew {marks[0]['kind']} (the user can see it; nothing was clicked)"

    # -------------------------------------------------------------- open
    def _open(self, target, confirmed, mode):
        link = links.to_link(target) or target
        if err := links.error(link):
            raise Refused(err.replace("open_scheme_refused: ", "").replace("open_invalid_url: ", ""))
        if bg.load():
            raise Refused("LOCKED: `open` would take over the user's desktop. It is off in background mode.")
        if mode == "guide":
            raise Refused("GUIDE MODE: `open` would act. Tell the user what to open instead.")
        shown = link if len(link) < 60 else link[:57] + "..."
        if mode == "dry-run":
            return f"dry-run: would open {shown!r}"
        check_gate("launch", confirmed, target=link)
        known = FOLDERS.get(re.sub(r"\s+folder$", "", link.lower()).strip())
        try:
            os.startfile(known or link)
        except OSError as e:
            raise Refused(f"could not open {shown!r} ({e.strerror or e}). Use `launch` with a full path, "
                          "or look at the Start menu.") from None
        time.sleep(0.6)
        return f"ok: open {shown}"

    # -------------------------------------------------------------- dry run
    def _resolve(self, tokens):
        if hasattr(self.inner, "_target") and not bg.load():
            return self.inner._target(tokens)
        point, element = self.inner._element(tokens)
        return point[0], point[1], element

    def _dry(self, word, rest, confirmed):
        if word in ("focus", "launch", "goto", "move", "hold", "set"):
            return f"dry-run: would {word} {rest.strip()[:60]!r}"
        if not self.state and word not in ("focus", "launch"):
            raise Refused("NO FRAME: run `see` before acting.")
        tokens = rest.split()
        if word in POINT_VERBS or word == "drag":
            x, y, element = self._resolve(tokens)
            if word in POINT_VERBS:
                check_gate(word, confirmed, element=element)
            name = f" on {element['name']!r}" if element and element.get("name") else ""
            if not bg.load():
                overlay.show([{"kind": "circle", "x": x, "y": y, "color": "#3b82f6", "label": f"would {word}"}],
                             8, add=True)
            return f"dry-run: would {word}{name} at {x},{y}"
        if word == "key":
            combo = rest.partition(" ")[0]
            check_gate("key", confirmed, combo=actions.normalise_combo(combo))
            return f"dry-run: would press {combo}"
        if word == "type":
            text = text_arg(rest)
            return f"dry-run: would type {len(text)} characters"
        return f"dry-run: would {word} {rest.strip()[:60]}"
