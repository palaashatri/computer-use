"""Capture, change detection, frames and the state that maps image coordinates back to the desktop."""
import json
import os
import tempfile
import time

from PIL import Image, ImageChops, ImageDraw, ImageGrab

from . import bg, cdp, uia, win

HOME = os.environ.get("WCU_HOME") or os.path.join(tempfile.gettempdir(), "wcu")
STATE = os.path.join(HOME, "state.json")
STOP = os.path.join(HOME, "STOPPED")
KEEP_FRAMES = 12


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(HOME, exist_ok=True)
    tmp = STATE + f".{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE)


def grab(rect):
    data = bg.load()
    if bg.browser(data):
        with cdp.Page(data) as page:
            return page.screenshot().crop(tuple(rect))
    if data:  # locked: only ever the target window's own pixels
        hwnd = bg.current(data)
        image = bg.capture(hwnd)
        left, top = win.window_rect(hwnd)[:2]
        return image.crop((rect[0] - left, rect[1] - top, rect[2] - left, rect[3] - top))
    try:
        from . import extras
        return extras.mask(ImageGrab.grab(bbox=tuple(rect), all_screens=True), rect)
    except OSError as e:
        raise RuntimeError(f"cannot capture the screen (locked or on the secure desktop?): {e}")


def _thumb(img):
    return img.convert("L").resize((192, 108), Image.BILINEAR)


def changed_fraction(a, b):
    diff = ImageChops.difference(a, b).point(lambda v: 255 if v > 24 else 0)
    return diff.histogram()[255] / (a.width * a.height)


def settle(rect, timeout=3.0, quiet=0.25, grab_fn=None):
    """Return as soon as the screen stops changing. Replaces fixed sleeps after actions."""
    grab_fn = grab_fn or grab
    start = time.monotonic()
    time.sleep(0.08)  # give the app a chance to start reacting
    previous, still_since = _thumb(grab_fn(rect)), time.monotonic()
    while time.monotonic() - start < timeout:
        time.sleep(0.07)
        current = _thumb(grab_fn(rect))
        if changed_fraction(previous, current) > 0.002:  # tolerates a blinking caret
            still_since = time.monotonic()
        elif time.monotonic() - still_since >= quiet:
            break
        previous = current
    return time.monotonic() - start


def scale_for(width, height, max_size):
    return min(1.0, max_size / max(width, height))


def to_screen(state, x, y):
    """Image (or 0-1000 normalised) coordinates from the last frame -> desktop pixels."""
    left, top, right, bottom = state["rect"]
    if state.get("coords") == "norm1000":
        sx, sy = x / 1000 * (right - left), y / 1000 * (bottom - top)
        limit = (1000, 1000)
    else:
        sx, sy = x / state["scale"], y / state["scale"]
        limit = tuple(state["size"])
    if not (0 <= x <= limit[0] and 0 <= y <= limit[1]):
        raise ValueError(f"({x}, {y}) is outside the last frame {limit[0]}x{limit[1]}")
    return (min(right - 1, left + round(sx)), min(bottom - 1, top + round(sy)))


def to_image(state, sx, sy):
    left, top, right, bottom = state["rect"]
    if state.get("coords") == "norm1000":
        return round((sx - left) * 1000 / (right - left)), round((sy - top) * 1000 / (bottom - top))
    return round((sx - left) * state["scale"]), round((sy - top) * state["scale"])


def _save(img, number):
    frames = os.path.join(HOME, "frames")
    os.makedirs(frames, exist_ok=True)
    path = os.path.join(frames, f"frame-{number:06d}.jpg")
    img.convert("RGB").save(path, quality=80)
    for old in sorted(os.listdir(frames))[:-KEEP_FRAMES]:
        try:
            os.remove(os.path.join(frames, old))
        except OSError:
            pass
    return path


def look(monitor=None, max_size=1568, coords="pixel", tree=True, grid=False):
    """Capture one frame plus the active window's elements. Returns a dict describing it."""
    previous = load_state()
    mons = win.monitors()
    locked = bg.load()
    web = bg.browser(locked)
    if web:
        with cdp.Page(web) as page:
            title, rect, shot = page.title, page.viewport(), page.screenshot()
            web_elements = page.elements() if tree else []
    hwnd = 0 if web else bg.current(locked) if locked else win.foreground()
    index = 0 if web else monitor if monitor is not None and not locked else win.monitor_index_for(hwnd, mons)
    if not 0 <= index < len(mons):
        raise ValueError(f"monitor {index} does not exist (0..{len(mons) - 1})")
    if web:
        img = shot
    else:
        rect = win.window_rect(hwnd) if locked else mons[index]
        img = grab(rect)
    thumb = _thumb(img)
    scale = scale_for(img.width, img.height, max_size)
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)

    number = previous.get("frame", 0) + 1
    state = {"frame": number, "rect": list(rect), "scale": scale, "size": list(img.size),
             "coords": coords, "hwnd": hwnd, "monitor": index,
             "locked": locked["title"] if locked else None}

    from . import extras
    hidden = not web and not locked and extras.is_excluded(hwnd)  # an excluded app's tree is never read
    found = web_elements if web else uia.elements(hwnd, rect) if tree and hwnd and not hidden else []
    state["elements"] = {f"e{i}": e for i, e in enumerate(found, 1)}

    if grid:
        draw = ImageDraw.Draw(img)
        for gx in range(100, img.width, 100):
            draw.line([(gx, 0), (gx, img.height)], fill=(255, 0, 255), width=1)
            draw.text((gx + 2, 2), str(to_image(state, rect[0] + gx / scale, rect[1])[0]), fill=(255, 0, 255))
        for gy in range(100, img.height, 100):
            draw.line([(0, gy), (img.width, gy)], fill=(255, 0, 255), width=1)
            draw.text((2, gy + 2), str(to_image(state, rect[0], rect[1] + gy / scale)[1]), fill=(255, 0, 255))

    unchanged = False
    thumb_path = os.path.join(HOME, "last-thumb.png")
    if previous.get("rect") == list(rect) and os.path.exists(thumb_path):
        with Image.open(thumb_path) as old:
            unchanged = changed_fraction(old.convert("L"), thumb) < 0.0005
    state["image"] = _save(img, number)
    thumb.save(thumb_path)
    save_state(state)

    state["unchanged"] = unchanged
    state["title"] = title if web else win.window_title(hwnd) if hwnd else ""
    state["excluded"] = hidden
    state["monitors"] = len(mons)
    return state


def describe(frame):
    """Compact text description; every model gets the same one."""
    size = "0-1000 x 0-1000" if frame["coords"] == "norm1000" else "{}x{}".format(*frame["size"])
    lines = [f"frame {frame['frame']} | monitor {frame['monitor']} of {frame['monitors']} | "
             f"coords {size} | active window: {frame['title']!r}",
             f"image: {frame['image']}" + ("  (screen unchanged since last frame)" if frame["unchanged"] else "")]
    from . import extras
    if extras.get_mode() != "drive":
        lines.insert(1, f"MODE: {extras.get_mode()} (" + ("acting commands are refused: explain, point and draw"
                     if extras.get_mode() == "guide" else "actions are only simulated, nothing is posted") + ")")
    if frame.get("locked"):
        lines.insert(1, f"LOCKED to {frame['locked']!r}: background mode, coordinates are inside that window")
    if frame["elements"]:
        lines.append("elements (id type 'name' =value @x,y):")
        for eid, e in frame["elements"].items():
            l, t, r, b = e["rect"]
            x, y = to_image(frame, (l + r) // 2, (t + b) // 2)
            extra = "".join([f" ={e['value']!r}" if e["value"] and e["value"] != e["name"] else "",
                             " [focused]" if e["focused"] else "",
                             " [disabled]" if not e["enabled"] else "",
                             " [password]" if e["password"] else ""])
            lines.append(f"  {eid} {e['type']} {e['name']!r}{extra} @{x},{y}")
    elif frame.get("excluded"):
        lines.append("elements: hidden. This app is on the user's exclude list: its window is blacked out of the "
                     "image and it is not read. Ask the user to do this step.")
    else:
        lines.append("elements: none exposed by this window; use coordinates from the image")
    from . import extras
    note = extras.notes_for(frame.get("hwnd")) if not frame.get("locked") or frame.get("hwnd") else ""
    if note:
        lines.append(note)
    return "\n".join(lines)


def zoom(x, y, width=400, height=300):
    """Full-resolution crop around a point, for reading small text."""
    state = load_state()
    if not state:
        raise RuntimeError("run `see` first")
    sx, sy = to_screen(state, x, y)
    l, t, r, b = state["rect"]
    left = max(l, min(sx - width // 2, r - width))
    top = max(t, min(sy - height // 2, b - height))
    img = grab((left, top, min(r, left + width), min(b, top + height)))
    img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    path = os.path.join(HOME, "zoom.png")
    img.save(path)
    return path


def watch(seconds=2.0, count=4, max_size=1568):
    """A contact sheet of frames over time: the closest a still-image model gets to video."""
    state = load_state()
    mons = win.monitors()
    locked = bg.load()
    if bg.browser(locked):
        with cdp.Page(locked) as page:
            rect = page.viewport()
    else:
        rect = win.window_rect(bg.current(locked)) if locked else state.get("rect") or mons[0]
    count = max(2, min(9, count))
    shots = []
    for i in range(count):
        shots.append(grab(rect))
        if i < count - 1:
            time.sleep(seconds / (count - 1))
    cols = 2 if count <= 4 else 3
    rows = (count + cols - 1) // cols
    cw = max_size // cols
    ch = round(shots[0].height * cw / shots[0].width)
    sheet = Image.new("RGB", (cw * cols, ch * rows), "black")
    draw = ImageDraw.Draw(sheet)
    for i, shot in enumerate(shots):
        px, py = (i % cols) * cw, (i // cols) * ch
        sheet.paste(shot.resize((cw, ch), Image.LANCZOS), (px, py))
        draw.rectangle([px, py, px + 74, py + 16], fill="black")
        draw.text((px + 4, py + 2), f"t={i * seconds / (count - 1):.1f}s", fill="yellow")
    os.makedirs(HOME, exist_ok=True)
    path = os.path.join(HOME, "watch.jpg")
    sheet.save(path, quality=80)
    return path
