"""WhatsApp chats, from the file that the optional reader in readers/whatsapp writes. No network, and no Node.

The file has one JSON object on each line, and its newest lines are at the end. It holds other people's words, so it
must be the person's own, mode 0600, and never a link. No text, name or number from it goes into an error.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from ..collect import Person, SourceError
from ..text import clean, fold
from ..vault import Vault, open_own

WHAT = "WhatsApp chat"
MAX_BYTES = 20_000_000  # of the end of the file. What is before that is not read
MAX_LINE = 100_000      # the reader writes less than this
MAX_MESSAGES = 500      # the newest ones
MAX_TEXT, MAX_NAME = 4_000, 100
ANSI = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]")  # colours of a terminal: their letters are not a name
HEALTH = "health.json"  # written by the reader each minute while it is connected, next to the chats
# What stands in the notes for a message without words.
KINDS = {"text": "", "image": "(image)", "video": "(video)", "document": "(document)", "audio": "(audio)", "sticker": "(sticker)"}
OTHER = "(a message of another kind)"


@dataclass(frozen=True)
class _Message:
    id: str
    ts: int
    chat: str
    group: bool
    from_me: bool
    sender: str
    chat_name: str
    sender_name: str
    text: str


def _message(line: bytes) -> _Message:
    """One line, checked. Any fault is a ValueError."""
    raw = json.loads(line.decode("utf-8"))
    if not isinstance(raw, dict):
        raise ValueError
    for key in ("chat", "id"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise ValueError
    for key in ("sender", "chat_name", "sender_name", "text"):
        if not isinstance(raw.get(key), (str, type(None))):
            raise ValueError
    if type(raw.get("ts")) is not int or type(raw.get("from_me")) is not bool or type(raw.get("group")) is not bool:
        raise ValueError
    sender = raw.get("sender") or ("" if raw["group"] or raw["from_me"] else raw["chat"])
    text = raw.get("text") or KINDS.get(str(raw.get("type")), OTHER)
    # The sender chooses the ID, and could copy one to hide a message. So who sent it, and where, is a part of it.
    key = json.dumps([raw["chat"], raw["from_me"], sender, raw["id"]]).encode()
    return _Message("w-" + hashlib.sha256(key).hexdigest()[:20], raw["ts"], raw["chat"], raw["group"], raw["from_me"], sender,
                    raw.get("chat_name") or "", raw.get("sender_name") or "", text[:MAX_TEXT])


def _lines(path: Path, private: tuple[str, ...]) -> Iterator[bytes]:
    """The lines at the end of the file."""
    with open_own(path, private, WHAT) as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - MAX_BYTES))
        if size > MAX_BYTES:
            first = f.readline(MAX_BYTES)  # most likely only the end of a line
            if not first.endswith(b"\n") or f.tell() >= size:  # nothing whole is left, and that is not an empty chat
                raise SourceError("no line of the WhatsApp chat file could be read")
        while f.tell() < size:
            line = f.readline(MAX_BYTES)
            if line.strip():
                yield line


def _read(path: Path, private: tuple[str, ...], zone: tzinfo) -> tuple[list[tuple[_Message, datetime]], list[datetime | None]]:
    """The messages with their local time, and for each line that made no sense the time of the message before it."""
    good, bad = [], []
    for line in _lines(path, private):
        try:
            if len(line) > MAX_LINE:
                raise ValueError
            message = _message(line)
            good.append((message, datetime.fromtimestamp(message.ts, zone).replace(tzinfo=None)))
        except (ValueError, OverflowError, OSError, RecursionError):  # the last three: a time or nesting without end
            if line.endswith(b"\n") or not good:  # else the reader is still writing this last one
                bad.append(good[-1][1] if good else None)
    if bad and not good:
        raise SourceError("no line of the WhatsApp chat file could be read")
    return good, bad


def check(path: Path, private: tuple[str, ...], zone: tzinfo) -> tuple[int, int]:
    """How many lines are messages, and how many make no sense. Raises if the file may not or cannot be used."""
    good, bad = _read(path, private, zone)
    return len(good), len(bad)


def health(path: Path, private: tuple[str, ...]) -> tuple[int, bool] | None:
    """When the reader last said that it is connected, and if messages come in. None if it never said so."""
    vault = Vault(path.parent, private, WHAT)
    vault._path(HEALTH)  # refuses a private folder first
    if not os.path.lexists(vault.root / HEALTH):
        return None
    with open_own(path.with_name(HEALTH), private, "WhatsApp health") as f:
        try:
            raw = json.loads(f.read(10_000))
            if type(raw["ts"]) is int and raw["state"] in ("open", "quiet"):
                return raw["ts"], raw["state"] == "open"
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
    raise SourceError("the WhatsApp health file is damaged")


def _name(given: str, key: str, owner: Person) -> str:
    """What to call somebody. A number is not a name, and nobody else may pass for the owner."""
    name = ANSI.sub("", given)
    name = clean(name, len(name))[:MAX_NAME].strip()  # hidden characters go first, so that they get nothing past what follows
    if not any(map(str.isalpha, name)):
        return f"WhatsApp contact {hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:6]}"
    return f"{name} (WhatsApp)" if fold(name) == fold(clean(owner.name)) else name


def records(path: Path, private: tuple[str, ...], zone: tzinfo, owner: Person, now: datetime, days: int) -> list[dict]:
    good, bad = _read(path, private, zone)
    first, last = now.date() - timedelta(days=days), now.date() + timedelta(days=1)
    names: dict[str, str] = {}  # the newest name of each person and chat, so that one person gets one note
    for m, _ in good:
        if m.group and m.chat_name:
            names[m.chat] = m.chat_name
        elif not m.group and (m.chat_name or m.sender_name and not m.from_me):
            names[m.chat] = m.chat_name or m.sender_name
        if m.group and m.sender and m.sender_name:
            names[m.sender] = m.sender_name

    me = {"name": owner.name, "email": owner.email}
    found: dict[str, dict] = {}
    for m, when in good:
        if not first <= when.date() <= last or m.id in found:  # the same message can come twice, and the first one stays
            continue
        other = _name(names.get(m.sender if m.group else m.chat, ""), m.sender if m.group else m.chat, owner)
        title = (names.get(m.chat, "").strip()[:MAX_NAME] or "A WhatsApp group") if m.group else other
        found[m.id] = {"id": m.id, "time": when.isoformat(), "from": me if m.from_me else {"name": other},
                       "to": ([] if m.group else [{"name": other}]) if m.from_me else [me], "title": title, "text": m.text,
                       "link": ""}  # a link that somebody put into the file is not taken over
    out = sorted(found.values(), key=lambda one: one["time"])[-MAX_MESSAGES:]
    lost = [when or good[0][1] for when in bad]
    lost = [when for when in lost if first <= when.date() <= last]
    if lost:  # said in the daily note, so that nothing goes missing quietly
        out.append({"id": "w-unreadable", "time": max(lost).isoformat(), "from": me, "to": [], "title": "WhatsApp",
                    "text": f"Lines of the chat file that could not be read: {len(lost)}", "link": ""})
    return out
