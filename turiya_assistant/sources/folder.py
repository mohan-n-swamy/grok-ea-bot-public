"""A folder of notes, as a source: the .md and .txt files that changed in the last days.

Files are opened by Vault, so private folders, hidden folders and links are left out, as they are in your own notes.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from ..collect import Person
from ..vault import Vault

MAX_FILES = 200       # the newest ones
MAX_BYTES = 1_000_000  # of each file; the rest is not read
MAX_TEXT = 4_000
OURS = re.compile(r"<!-- x:[a-z]+ -->")  # a note this assistant writes: reading it back would feed it to itself
FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)


def _text(data: bytes) -> str | None:
    """None if this is not UTF-8 text."""
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as err:
        cut = len(data) == MAX_BYTES and err.start >= MAX_BYTES - 3 and err.reason == "unexpected end of data"
        if cut:  # our own limit went through a letter
            return data[:err.start].decode("utf-8-sig")
        return None


def records(folders: tuple[Path, ...], private: tuple[str, ...], zone: tzinfo, owner: Person, now: datetime,
            days: int) -> list[dict]:
    first = now.date() - timedelta(days=days)
    recent = {}
    for root in folders:
        vault = Vault(root, private, "folder")
        for rel in vault.notes((".md", ".txt")):
            try:
                stamp = vault.changed(rel)
                when = datetime.fromtimestamp(stamp, zone).replace(tzinfo=None, microsecond=0)
            except (OSError, OverflowError, ValueError):  # gone since we looked, or dated outside the calendar
                continue
            if when.date() >= first:
                recent[str(vault.root / rel)] = (stamp, when, vault, rel)

    out = []
    for path, (stamp, when, vault, rel) in sorted(recent.items(), key=lambda i: (i[1][0], i[0]), reverse=True):
        if len(out) == MAX_FILES:  # counted here, so the notes skipped below take no places
            break
        try:
            data = vault.load(rel, MAX_BYTES)
        except OSError:
            data, text = b"", "This file could not be opened."
        else:
            text = _text(data)
            if text is None:
                text = "This file is not UTF-8 text."
            elif OURS.search(text):
                continue
        key = b"\0".join((path.encode("utf-8", "surrogateescape"), str(stamp).encode(), data))
        out.append({"id": "f-" + hashlib.sha256(key).hexdigest()[:20], "time": when.isoformat(),
                    "from": {"name": owner.name, "email": owner.email}, "to": [], "title": Path(rel).stem,
                    "text": FRONT.sub("", text.replace("\r\n", "\n"))[:MAX_TEXT].strip(), "link": ""})
    return out
