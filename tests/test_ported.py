"""Run: python tests\test_ported.py   (pure logic; touches no windows)"""
import os
import sys
import tempfile

os.environ["WCU_HOME"] = tempfile.mkdtemp()
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "windows-computer-use", "scripts"))
from wcu import extras, instant, links, proxy  # noqa: E402

now = time.time()


def plan(text, **kw):
    i = instant.match(text, now=now, **kw)
    return i and instant.plan(i, 900, (10, 20))


# instant phrases that must match
assert plan("next tab") == ["key ctrl+tab"]
assert plan("scroll down a page") == ["scroll down 8 10 20"]
assert plan("open example.com") == ["open https://example.com"]
assert plan("find", app="chrome.exe") == ["key ctrl+f"]
assert plan("again", last_scroll=(now, 3)) == ["scroll down 3 10 20"]
# ...and look-alikes that must go to the model
assert plan("type a reply to Anna") is None
assert plan("open settings and turn on dark mode") is None
assert plan("find", app="notepad.exe") is None  # ctrl+f is not "find on page" outside a browser
assert plan("again") is None                    # nothing to repeat

# open: only http, https, mailto links; drive paths and plain names pass through
for bad in ("javascript:alert(1)", "file:///c:/x", "ms-settings:display", "mailto:a@b.com?cc=c@d.com",
            "https://user@host/", "https://a b.com"):
    assert links.error(bad), bad
for good in ("notepad", "C:\\Windows\\notepad.exe", "https://example.com/x?y=1", "mailto:a@b.com?subject=Hi"):
    assert links.error(good) is None, good
assert links.to_link("budget.csv") is None and links.to_link("example.com") == "https://example.com"

# redaction
for secret in ("Authorization: Bearer abcdefghijkl1234", "sk-abcdefghijklmnopqrstuv", "x?api_key=ZZZZZZZZZZ",
               "https://u:hunter2pw@host/"):
    assert "[redacted]" in extras.redact(secret) and "hunter2pw" not in extras.redact(secret), secret
assert extras.redact("click the Save button") == "click the Save button"

# `again` after a scroll aimed at coordinates remembers 3 notches, not x=300
proxy.ModeRunner._remember_scroll("down 300 200")
import json  # noqa: E402
assert json.load(open(proxy.SCROLL_FILE))[1] == 3
from wcu import draw  # noqa: E402
st = {"rect": [0, 0, 1920, 1080], "scale": 1.0, "size": [1920, 1080], "coords": "pixel", "elements": {}}
assert draw.parse('label 40 40 "3"', st)[0]["label"] == "3"
assert draw.parse('circle 500 500 "Click here"', st)[0]["label"] == "Click here"
assert draw.parse('box 10 10 300 100 "panel" keep', st)[0]["keep"]
print("ok")
