"""Clarify hygiene (Mohan 2026-10-25 22:54 IST, "Do all of it"). Runs in every sync before render.

Retire = status 'superseded' with a 'retired:*' or 'merged:*' resolution: kept in the store, recoverable with
`store.transition(..., status='provisional')`, never deleted. Only untouched suggestions (provisional, rev 1) are touched.
"""
import datetime as dt, re
from . import config, store
from .util import now

NOISE_SUBJ = re.compile(r"^(ticket (updated|created|assigned|closed|resolved|reopened)\b|#\d{6,} - \[)", re.I)
NOISE_TEXT = re.compile(r"^view ticket\b", re.I)
STALE_DAYS = 7

def _mid(a):
    ref = a["source_ref"] or ""
    return ref.split(":", 2)[2] if ref.startswith("gmail:") and ref.count(":") >= 2 else None

def source_epoch(a):
    """When the source happened. Gmail message ids are hex with the send time in ms in the high bits."""
    mid = _mid(a)
    if mid and re.fullmatch(r"[0-9a-f]{16}", mid):
        return (int(mid, 16) >> 20) / 1000
    return dt.datetime.fromisoformat(a["created"]).timestamp()

def _untouched(con):
    return [dict(r) for r in con.execute("SELECT * FROM actions WHERE status='provisional' AND rev=1 ORDER BY created, aid")]

def _retire(con, a, why):
    return store.transition(con, a["aid"], 1, kind="retired", status="superseded", resolution=why) == "ok"

def retire_noise(con):
    subj = {r[0]: r[1] or "" for r in con.execute("SELECT native_id, subject FROM source_items")}
    n = 0
    for a in _untouched(con):
        if NOISE_TEXT.search(a["text"]) or NOISE_SUBJ.search(subj.get(_mid(a) or "", "")):
            n += _retire(con, a, "retired:noise-ticket")
    return n

def retire_junk(con):
    from .llm import junk_text
    return sum(_retire(con, a, "retired:junk-text") for a in _untouched(con)
               if a["source"].startswith("gmail") and junk_text(a["text"]))

def _key(t):
    return " ".join(re.sub(r"[^\w\s]", " ", t.lower()).split())

def merge_duplicates(con):
    """Same suggestion text -> keep the oldest; the rest become merged:<kept aid> and keep their own source_ref,
    so every source email stays linked (see sources_of)."""
    groups, n = {}, 0
    for a in _untouched(con):
        groups.setdefault((_key(a["text"]), a["direction"]), []).append(a)
    for rows in groups.values():
        rows.sort(key=source_epoch)                       # keep the earliest email's suggestion
        keep = rows[0]
        for a in rows[1:]:
            if store.transition(con, a["aid"], 1, kind="merged", status="superseded", resolution=f"merged:{keep['aid']}") == "ok":
                n += 1
    return n

def sources_of(con, aid):
    return [r[0] for r in con.execute("SELECT source_ref FROM actions WHERE aid=? OR resolution=? ORDER BY created", (aid, f"merged:{aid}"))]

def retire_stale(con, days=STALE_DAYS):
    cut = now().timestamp() - days * 86400
    n = 0
    for a in _untouched(con):
        if source_epoch(a) < cut:
            n += _retire(con, a, f"retired:unconfirmed-{days}d")
    return n

def run(con):
    st = {"noise": retire_noise(con), "junk": retire_junk(con)}
    st["stale"] = retire_stale(con)               # expire first, so a fresh copy is never merged into a stale one
    st["merged"] = merge_duplicates(con)
    con.commit()
    return st
