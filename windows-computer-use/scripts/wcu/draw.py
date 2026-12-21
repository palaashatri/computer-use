"""Drawing lines for the user's screen (after Freefall's draw grammar, MIT). Nothing is clicked or typed.

    circle X Y [R] ["label"]      circle eN ["label"]
    box X Y W H ["label"]         box eN ["label"]        (highlight is an alias)
    arrow X1 Y1 X2 Y2 ["label"]   arrow eN ["label"]      line X1 Y1 X2 Y2
    step K X Y ["label"]          step K eN ["label"]     (numbered badge 1-99, for "do these in order")
    label X Y "text"              label eN "text"         clear
Options after the geometry, any order: color=red|#RRGGBB   keep (stay until `clear`, default fades in 12 s)
Coordinates are screenshot pixels of the last `see` (or eN element ids), the same as every other action.
"""
import re
import shlex

from . import screen

DRAW_VERBS = {"circle", "box", "highlight", "arrow", "line", "step", "label", "clear"}
COLORS = {"red": "#ff3b3b", "green": "#22c55e", "blue": "#3b82f6", "yellow": "#facc15", "orange": "#fb923c",
          "pink": "#ff3b7f", "purple": "#a855f7", "white": "#ffffff", "black": "#111111"}
DEFAULT = "#ff3b7f"


def _point(state, tokens):
    """Consume 'eN' or 'x y' -> (screen_x, screen_y, element rect or None)."""
    if not tokens:
        raise ValueError("missing target (element id like e7, or x y)")
    if re.fullmatch(r"e\d+", tokens[0]):
        known = state.get("elements", {}).get(tokens.pop(0))
        if not known:
            raise ValueError("that element is not in the last frame")
        l, t, r, b = known["rect"]
        return (l + r) // 2, (t + b) // 2, known["rect"]
    if len(tokens) < 2:
        raise ValueError("coordinates need both x and y")
    x, y = screen.to_screen(state, float(tokens.pop(0).rstrip(",")), float(tokens.pop(0)))
    return x, y, None


def _length(state, ix, iy, dx, dy):
    """A width/height given in screenshot pixels, in screen pixels."""
    x0, y0 = screen.to_screen(state, ix, iy)
    x1, y1 = screen.to_screen(state, ix + dx, iy + dy)
    return abs(x1 - x0), abs(y1 - y0)


def parse(line, state):
    """-> marks (dicts in screen pixels), or [] for `clear`."""
    words = shlex.split(line.strip(), posix=True)
    verb, tokens = words[0].lower(), words[1:]
    if verb == "clear":
        return []
    keep = "keep" in [t.lower() for t in tokens]
    color = DEFAULT
    rest = []
    for t in tokens:
        if t.lower() == "keep":
            continue
        if t.lower().startswith("color="):
            c = t[6:]
            color = COLORS.get(c.lower()) or (c if re.fullmatch(r"#[0-9a-fA-F]{6}", c) else DEFAULT)
        else:
            rest.append(t)
    tokens = rest
    number = None
    if verb == "step":
        number = int(tokens.pop(0))
        if not 1 <= number <= 99:
            raise ValueError("step number must be 1-99")

    def label():  # called after the geometry was consumed, so what is left is the text, even "3"
        return tokens[0] if tokens else ""

    mark = {"kind": "box" if verb == "highlight" else verb, "color": color, "keep": keep, "n": number}
    if verb in ("circle", "box", "highlight", "step", "label"):
        x, y, rect = _point(state, tokens)
        if verb == "label" and not label():
            raise ValueError('label needs text: label X Y "text"')
        if verb in ("box", "highlight"):
            if rect:
                mark.update(x=rect[0], y=rect[1], w=rect[2] - rect[0], h=rect[3] - rect[1])
            else:  # x,y was the top-left corner in screenshot pixels, then W H
                ix, iy = float(tokens_first(state, line)[0]), float(tokens_first(state, line)[1])
                w, h = float(tokens.pop(0)), float(tokens.pop(0))
                mark.update(x=x, y=y, **dict(zip("wh", _length(state, ix, iy, w, h))))
        else:
            if verb == "circle":
                r = 34
                if rect:
                    r = max(28, max(rect[2] - rect[0], rect[3] - rect[1]) // 2 + 8)
                elif tokens and re.fullmatch(r"\d+(\.\d+)?", tokens[0]):
                    r = max(12, int(_length(state, 0, 0, float(tokens.pop(0)), 0)[0]))
                mark["r"] = r
            mark.update(x=x, y=y)
    elif verb in ("arrow", "line"):
        if tokens and re.fullmatch(r"e\d+", tokens[0]) and (len(tokens) == 1 or not re.fullmatch(r"e\d+|-?\d+", tokens[1])):
            x2, y2, _ = _point(state, tokens)       # arrow eN: point at it from the upper left
            x, y = x2 - 90, y2 - 90
        else:
            x, y, _ = _point(state, tokens)
            x2, y2, _ = _point(state, tokens)
        mark.update(x=x, y=y, x2=x2, y2=y2)
    else:
        raise ValueError(f"unknown draw verb {verb!r}")
    mark["label"] = label()
    return [mark]


def tokens_first(state, line):
    """The first two numbers after the verb (the box's top-left, in screenshot pixels)."""
    nums = re.findall(r"-?\d+(?:\.\d+)?", line.split(None, 1)[1] if " " in line else "")
    if len(nums) < 4:
        raise ValueError("box needs X Y W H (or an element id)")
    return nums[0], nums[1]
