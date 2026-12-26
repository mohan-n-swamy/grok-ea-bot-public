import datetime as _dt, difflib, hashlib, os, re, tempfile
from pathlib import Path
from turiya_assistant.clock import zone_or_system
from . import config

TZ = zone_or_system(config.TZ_NAME)

def now():
    return _dt.datetime.now(TZ)

def today():
    return now().date()

def iso(ts=None):
    return (ts or now()).isoformat(timespec="seconds")

def norm_text(s):
    s = re.sub(r"\[[a-z_]+::[^\]]*\]", " ", s)
    s = re.sub(r"#[\w/&\-]+", " ", s)
    s = re.sub(r"\^[a-z0-9]{6,}\s*$", " ", s)
    return " ".join(s.lower().split())

PHONE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\d[\s-]?){9,12}\d")

def clean_title(t, cap=60):
    """Meeting title safe for a filename and a wikilink alias: one line, no | [ ] # ^, no phone numbers, capped."""
    t = PHONE.sub(" ", str(t or ""))
    t = re.sub(r"[\r\n\t]+", " ", t)
    t = re.sub(r"[|\[\]#^]", "-", t)
    t = re.sub(r"[\\/:*?\"<>]", "-", t)
    t = re.sub(r"\s*-(\s*-)+\s*", " - ", t)
    t = " ".join(t.split()).strip(" -")
    if len(t) > cap:
        t = t[:cap].rsplit(" ", 1)[0].rstrip(" -")
    return t or "(no title)"

def make_aid(text, counterparty, source):
    h = hashlib.sha1(f"{norm_text(text)}|{(counterparty or '').lower()}|{source}".encode()).hexdigest()
    return "a" + h[:9]

def rel(path):
    return str(Path(path).relative_to(config.VAULT))

LEGACY_MARKERS = {"people-actions": "gtd-people", "weekly-review": "gtd-weekly-review", "weekly-plan-candidates": "gtd-weekly-plan"}

def migrate_markers(text):
    """Rename pre-2026-10-25 block markers to gtd-* so vault linters can skip every rendered block."""
    for o, n in LEGACY_MARKERS.items():
        text = text.replace(f"<!-- {o}:start -->", f"<!-- {n}:start -->").replace(f"<!-- {o}:end -->", f"<!-- {n}:end -->")
    return text

def excluded(relpath):
    """Never read or write: fenced areas, hidden folders, wiki/, raw/, 4.reference/, -1.atlas/ except All open."""
    parts = relpath.split("/")
    if any(x.startswith(".") for x in parts[:-1]) or any(x in ("wiki", "raw") for x in parts[:-1]):
        return True
    if relpath.startswith("4.reference/") or (relpath.startswith("-1.atlas/") and relpath != "-1.atlas/All open.md"):
        return True
    return relpath.startswith(config.EXCLUDED_PREFIXES) or "executive-watch" in relpath

SKIPPED = []   # notes whose render was skipped because the owner edited them during the sync (retried next run)

def write_note(path, text, log=print, expect=None):
    """Atomic vault write. In dry-run, print a short diff and write nothing.
    expect: the exact text the sync read (and applied ticks from). If the file now differs, the owner edited it
    mid-sync: write nothing, so their tick survives and is applied on the next run (same guard as the daily note)."""
    path = Path(path)
    if journal(path):
        log(f"{rel(path)} is owned by the owner's EA; not written (see handoff/)")
        return False
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if expect is not None and old != expect:
        SKIPPED.append(rel(path)); log(f"{rel(path)} changed during sync; not overwritten, retried next run")
        return False
    if old == text or (old and re.sub('%% Rendered by gtd-twin [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}', "", old) == re.sub('%% Rendered by gtd-twin [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}', "", text)):
        return False
    r = rel(path)
    if excluded(r):
        raise RuntimeError(f"refusing to write excluded path {r}")
    if config.DRY:
        diff = list(difflib.unified_diff(old.splitlines(), text.splitlines(), r, r, n=0, lineterm=""))
        log(f"[dry-run] would write {r} ({len(diff)} diff lines)")
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gtd-twin-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True

def journal(path):
    """True for a daily or weekly note while the EA owns them (config.JOURNAL_WRITES off)."""
    if config.JOURNAL_WRITES:
        return False
    p = Path(path).resolve()
    return any(p.is_relative_to(Path(d).resolve()) for d in (config.DAILY_DIR, config.WEEKLY_DIR))

def write_handoff(name, blocks, note, log=print):
    """Write rendered blocks for the EA: one file per day/week under config.HANDOFF. blocks: [(marker, body)]."""
    out = [f"%% gtd-twin handoff for [[{note}]], {now():%Y-%m-%d %H:%M %Z}. Paste each block between its markers in that note. %%"]
    for m, body in blocks:
        s, e = (x.format(name=m) for x in MARK)
        out += ["", s, body.rstrip("\n"), e]
    text = "\n".join(out) + "\n"
    p = config.HANDOFF / name
    if config.DRY:
        log(f"[dry-run] would write handoff {p}"); return p
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".h-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)
    return p

def apply_journal_blocks(path, blocks, log=print, expect=None):
    """Replace only the named gtd-* marker bodies in an existing daily or weekly note.
    Does not create the note and leaves every other byte alone. Mid-sync edits (expect) are skipped.
    This is the one journal write allowed while JOURNAL_WRITES is off: the EA never writes inside
    these markers, and the desk is meant to appear in the note."""
    path = Path(path)
    if not path.exists():
        return False
    old = path.read_text(encoding="utf-8")
    if expect is not None and old != expect:
        SKIPPED.append(rel(path)); log(f"{rel(path)} changed during sync; gtd blocks not overwritten, retried next run")
        return False
    new = old
    for name, body in blocks:
        if body is None:
            continue
        nxt = replace_block(new, name, body)
        if nxt is None:
            log(f"{rel(path)} has no <!-- {name} --> markers; left as-is")
            continue
        new = nxt
    if new == old:
        return False
    if config.DRY:
        log(f"[dry-run] would apply gtd blocks in {rel(path)}")
        return True
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gtd-twin-", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
    os.replace(tmp, path)
    return True


MARK = "<!-- {name}:start -->", "<!-- {name}:end -->"

def replace_block(text, name, body):
    """Replace content between <!-- name:start --> and <!-- name:end -->. Returns None if markers absent."""
    s, e = (m.format(name=name) for m in MARK)
    i, j = text.find(s), text.find(e)
    if i < 0 or j < i:
        return None
    return text[: i + len(s)] + "\n" + body.rstrip("\n") + "\n" + text[j:]

def get_block(text, name):
    s, e = (m.format(name=name) for m in MARK)
    i, j = text.find(s), text.find(e)
    if i < 0 or j < i:
        return None
    return text[i + len(s): j]
