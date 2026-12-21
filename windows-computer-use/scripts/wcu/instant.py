"""Instant commands: a small English grammar matched before any model call (ported from Freefall, MIT).

    scroll up|down [N | a bit | a lot]     scroll down a page | half a page | 2 pages | page down
    next tab | previous tab                zoom in | zoom out
    find | back | forward | reload | new tab   (browser windows only; also Spanish phrasings)
    undo | press <chord> | type <text> | open <app, folder, site or mailto link>
    click | double click | right click      (at the pointer)
    again | a little more | another page    (repeats the last scroll within 15 s)

A match becomes ordinary wcu action lines that run through the same safety gate and mode as any other.
Phrases that merely look like these ("open settings and turn on dark mode", "type a reply to Anna")
return None: the caller should treat the line as a task for the model, not as a command.
"""
import math
import re
import unicodedata
from dataclasses import dataclass

from . import links

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 100          # shortcut: one wheel notch is ~3 lines, about 100 px at 100% scale; page maths is approximate
DEFAULT_NOTCHES, MAX_NOTCHES, MAX_PAGES = 3, 30, 10
PAGE_FRACTION = 0.85    # a page is 85% of the window height, so a little context stays
MAX_TYPE_CHARS, MAX_OPEN_CHARS = 500, 60

_TASKY = re.compile(r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+claude[,\s]+|claude[,\s]+|can you\s+|could you\s+)+", re.I)
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
_SCROLL = re.compile(r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?"
                     r"|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$", re.I)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?(?:(half)\s+(?:a\s+|of\s+a\s+)?"
                          r"|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)(?:page|screen)s?$", re.I)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", re.I)
_REPEAT = re.compile(r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
                     r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$", re.I)
_SHORTCUTS = {
    "find": r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?"
            r"|search\s+(?:on\s+)?(?:this|the)\s+page|abr[ea]\s+(?:la\s+)?barra\s+de\s+b[uú]squeda|buscar\s+en\s+(?:la|esta)\s+p[aá]gina",
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page|(?:ir\s+)?atr[aá]s|vuelve\s+atr[aá]s|volver(?:\s+atr[aá]s)?|regresar",
    "forward": r"go\s+forward|(?:ir\s+)?adelante|avanzar",
    "reload": r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?|(?:recarga|recargar|actualiza|actualizar)(?:\s+(?:la|esta)\s+p[aá]gina)?",
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab|(?:abr[ea]\s+)?(?:una\s+)?nueva\s+pesta[nñ]a",
    "undo": r"undo(?:\s+(?:that|it|this))?|deshac(?:er|e)(?:\s+eso)?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{n}>{rx})" for n, rx in _SHORTCUTS.items()) + ")$", re.I)
_KEYS = {"find": "ctrl+f", "back": "alt+left", "forward": "alt+right", "reload": "ctrl+r", "new_tab": "ctrl+t",
         "undo": "ctrl+z"}
# These chords mean something else outside a browser (ctrl+r is Replace in editors, ctrl+t a new tab or a
# different command), so they match only when the window is a known browser.
BROWSER_ONLY = frozenset({"find", "back", "forward", "reload", "new_tab"})
_BROWSERS = frozenset({"chrome", "msedge", "edge", "arc", "zen", "duckduckgo", "librewolf", "tor browser",
                       "waterfox", "floorp", "vivaldi", "thorium", "yandex", "whale", "firefox", "brave", "opera",
                       "opera_gx", "chromium"})


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""


@dataclass(frozen=True)
class Intent:
    kind: str            # open | scroll | press | click | type | repeat
    text: str = ""
    keys: str = ""
    notches: int = 0     # scroll: signed, down > 0
    pages: float = 0.0   # scroll: signed pages; plan() turns it into notches
    button: str = "left"
    count: int = 1
    scale: float = 1.0   # repeat: 1 = again, 0.5 = a little more


def is_browser(app):
    """True when `app` (a process name like 'chrome.exe' or a window title tail) is a known browser."""
    if not isinstance(app, str):
        return False
    name = re.sub(r"\.exe$", "", app.strip().lower())
    return name in _BROWSERS


def _quoted(s):
    s = s.strip()
    if len(s) >= 2 and (s[0] == s[-1] and s[0] in "\"'" or (s[0], s[-1]) == ("“", "”")):
        return s[1:-1]
    return None


def match(text, last_scroll=None, now=None, app=None):
    """The instant command `text` asks for, or None (it is not one). `last_scroll` is (time, notches)."""
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    request = _POLITE.sub("", text.strip())
    if please := _PLEASE_SUFFIX.search(request):
        request = request[: please.start()].rstrip().removesuffix(",")
    if m := re.fullmatch(r"open\s+(.+)", request, re.I):
        rest = m[1]
        quoted = _quoted(rest)
        if quoted is not None or not any(c.isspace() for c in rest):
            link = links.to_link(quoted or rest)
            # dictated "Open Amazon.com." ends in a full stop that is not part of the address
            if quoted is None and rest.endswith(".") and not any(c in rest for c in "/#?") \
                    and (link is None or not link.startswith("https://")):
                retry = links.to_link(rest[:-1])
                if retry and retry.startswith("https://"):
                    link = retry
            if link:
                return Intent("open", text=link)
    s = request.replace("’", "'").rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()
    parts = re.match(r"^(\S+)(?:\s+(.*))?$", s, re.S)
    if parts is None:
        return None
    verb, rest = parts.group(1).lower(), (parts.group(2) or "").strip()

    if not any(q in s for q in "\"'“”‘«»"):  # quoted words are text to act on, never a shortcut
        m = _SHORTCUT.match(unicodedata.normalize("NFC", low).lstrip("¡¿").strip())
        if m and m.lastgroup:
            if m.lastgroup in BROWSER_ONLY and not is_browser(app):
                return None  # not here, and not as anything else either: "open the find bar" must not open "find bar"
            return Intent("press", keys=_KEYS[m.lastgroup])

    if verb == "type" and rest:
        q = _quoted(rest)
        body = q if q is not None else rest
        if q is None and (_ARTICLE.match(body) or _TASKY.search(body)):
            return None  # "type a reply to Anna" is a task; quote the text to type it literally
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if verb == "open" and rest:
        name = re.sub(r"^(the|my)\s+", "", rest, flags=re.I).strip()
        name = re.sub(r"\s(app|application|folder)$", "", name, flags=re.I).strip()
        if (not name or len(name) > MAX_OPEN_CHARS or len(name.split()) > 4 or not _OPEN_NAME.match(name)
                or _ARTICLE.match(name) or _TASKY.search(name)
                or name.lower() in {"tab", "window", "it", "this", "that", "up", "a new tab", "new tab"}):
            return None
        return Intent("open", text=name)

    if m := _SCROLL.match(low):
        sign = 1 if m.group(1) == "down" else -1
        n = DEFAULT_NOTCHES
        if m.group(2):
            n = int(m.group(2))
            if not 1 <= n <= MAX_NOTCHES:
                return None
        elif m.group(3):
            n = 8 if "lot" in m.group(3) else DEFAULT_NOTCHES if m.group(3) == "more" else 1
        return Intent("scroll", notches=sign * n)
    if m := _PAGE_SCROLL.match(low):
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        return Intent("scroll", pages=float(sign * n)) if 1 <= n <= MAX_PAGES else None
    if m := _PAGE_KEY.match(low):
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)
    if _ANOTHER_PAGE.match(low):
        if last_scroll and now is not None and 0 <= now - last_scroll[0] <= REPEAT_WINDOW_S and last_scroll[1]:
            return Intent("repeat", notches=last_scroll[1])
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None
        return Intent("scroll", pages=1.0)
    if m := _TAB.match(low):
        return Intent("press", keys="ctrl+tab" if m.group(1) == "next" else "ctrl+shift+tab")
    if m := _ZOOM.match(low):
        return Intent("press", keys="ctrl+=" if m.group(1) == "in" else "ctrl+-")
    if verb == "press" and rest:
        chord = re.sub(r"\s(key|keys)$", "", re.sub(r"^the\s+", "", rest, flags=re.I), flags=re.I).strip()
        words = chord.replace("+", " ").split()
        if not words or len(words) > 5:
            return None
        return Intent("press", keys="+".join(words))
    if m := _CLICK.match(low):
        return Intent("click", count=2 if m.group(1) == "double" else 1, button="right" if m.group(1) == "right" else "left")
    if (m := _REPEAT.match(low)) and last_scroll and now is not None \
            and 0 <= now - last_scroll[0] <= REPEAT_WINDOW_S and last_scroll[1]:
        return Intent("repeat", notches=last_scroll[1], scale=0.5 if m.group(2) else 1.0)
    return None


def plan(intent, height, pointer=None):
    """wcu action lines for `intent` in a window `height` px tall. `pointer` is (x, y) in frame pixels or None."""
    at = f" {pointer[0]} {pointer[1]}" if pointer else ""
    k = intent.kind
    if k in ("scroll", "repeat"):
        n = intent.notches
        if k == "scroll" and intent.pages:
            n = int(math.copysign(max(1, round(abs(intent.pages) * height * PAGE_FRACTION / NOTCH_PX)), intent.pages))
        if k == "repeat":
            n = int(math.copysign(max(1, round(abs(n) * intent.scale)), n))
        return [f"scroll {'down' if n > 0 else 'up'} {min(50, abs(n))}{at}"]
    if k == "press":
        return ["key " + intent.keys]
    if k == "type":
        return ["type " + intent.text]
    if k == "open":
        if err := links.error(intent.text):
            raise InstantError(err)
        return ["open " + intent.text]
    if k == "click":
        if pointer is None:
            raise InstantError("the pointer is not over the screen being watched: move it onto the target, or use `click eN`")
        verb = "double_click" if intent.count == 2 else "right_click" if intent.button == "right" else "click"
        return [f"{verb} {pointer[0]} {pointer[1]}"]
    raise InstantError(f"unknown instant command {k!r}")
