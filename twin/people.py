"""Resolve a person from an email address or a name to a people note (F09, C-31). No fabrication."""
import re
from . import config

_cache = None

def _fm(text):
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    return m.group(1) if m else ""

def index():
    global _cache
    if _cache is not None:
        return _cache
    by_email, by_first, by_stem = {}, {}, {}
    for p in sorted(config.PEOPLE_DIR.rglob("*.md")):
        stem = p.stem
        try:
            fm = _fm(p.read_text(encoding="utf-8", errors="replace")[:3000])
        except OSError:
            continue
        for e in re.findall(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", fm):
            by_email.setdefault(e.lower(), stem)
        by_stem[stem.lower()] = stem
        first = re.sub(r"[^a-z0-9]", "", stem.split()[0].lower()) if stem.split() else ""
        if first:
            by_first.setdefault(first, []).append(stem)
    _cache = (by_email, by_first, by_stem)
    return _cache

def by_email(addr):
    m = re.search(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", addr or "")
    return index()[0].get(m.group(0).lower()) if m else None

def by_name(name):
    if not name:
        return None
    be, bf, bs = index()
    n = name.strip().strip("[]").lower()
    if n in bs:
        return bs[n]
    first = re.sub(r"[^a-z0-9]", "", n.split()[0]) if n.split() else ""
    c = bf.get(first, [])
    return c[0] if len(c) == 1 else None      # ambiguous first name: unresolved, goes to Clarify

def note_path(stem):
    for p in config.PEOPLE_DIR.rglob(f"{stem}.md"):
        return p
    return None

def tag(stem):
    return "person/" + re.sub(r"[^a-z0-9]", "", stem.split()[0].lower())
