"""URL rules for `open` (ported from Freefall's open_links, MIT). No DNS or network calls."""
import re
from urllib.parse import unquote, urlsplit

from .tlds import TLDS

SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.I | re.ASCII)
REFUSED = "open_scheme_refused: only http, https and mailto links can be opened"
INVALID = "open_invalid_url: check the address and encode spaces as %20"
LOCAL_SUFFIX = (".app", ".exe", ".txt", ".md", ".pdf", ".docx", ".xlsx", ".csv", ".lnk", ".bat", ".cmd", ".ps1")


def to_link(name):
    """A bare domain with a real top-level domain becomes https://...; an explicit scheme is kept;
    anything else ('Notepad', 'budget.csv', a folder path) is None and stays an app or file name."""
    host = re.split(r"[/#?]", name, maxsplit=1)[0]
    domain, _, port = host.partition(":")
    local = domain.lower().endswith(LOCAL_SUFFIX)
    real = domain.rpartition(".")[2].lower() in TLDS
    if not local and real and _DOMAIN.fullmatch(domain) and (not port or port.isdecimal()):
        return "https://" + name
    return name if SCHEME.match(name) and not re.match(r"^[a-zA-Z]:[\\/]", name) else None


def error(name):
    """None when `name` is a plain name or a safe link, else why it is refused."""
    name = name.strip()
    if not SCHEME.match(name) or re.match(r"^[a-zA-Z]:[\\/]", name):
        return None
    if name.partition(":")[0].lower() not in {"http", "https", "mailto"}:
        return REFUSED
    if re.search(r'[\s\\"<>]|%(?![0-9a-fA-F]{2})', name) or not unquote(name).isprintable():
        return INVALID
    try:
        url = urlsplit(name)
        if url.scheme == "mailto":
            # only ordinary draft fields, never arbitrary mail-client options
            if name[7:].startswith("//") or "#" in name or not re.fullmatch(r"[^@/:,;?&%]+@[\w.-]+", url.path):
                return INVALID
            if url.query and any(f.partition("=")[0].lower() not in {"subject", "body"} or "=" not in f
                                 for f in url.query.split("&")):
                return INVALID
        elif not url.hostname or "@" in url.netloc or "%" in url.netloc or url.port == 0 or url.netloc.endswith(":"):
            return INVALID
    except ValueError:
        return INVALID
    return None
