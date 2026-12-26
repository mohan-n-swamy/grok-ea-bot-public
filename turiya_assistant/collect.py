"""Step 1, Collect: read each source, read-only.

Every source is a plug-in with one contract: a function that returns Items or raises SourceError. If one source
fails, the others carry on, and we fall back to what that source gave us last time.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SOURCES = ("calendar", "mail", "chat")


class SourceError(Exception):
    """The source could not be loaded. The message is written into the notes, so it holds no paths or content."""


@dataclass(frozen=True)
class Person:
    name: str
    email: str = ""


@dataclass(frozen=True)
class Item:
    id: str
    source: str
    time: datetime
    end: datetime | None
    sender: Person
    to: tuple[Person, ...]
    title: str
    text: str
    link: str


@dataclass(frozen=True)
class Loaded:
    """What one source gave us. `since` is when it last worked, or None if it never has."""
    source: str
    items: tuple[Item, ...]
    records: list
    since: datetime | None
    error: str = ""


@dataclass(frozen=True)
class Setup:
    now: datetime
    me: Person


def _time(value) -> datetime:
    when = datetime.fromisoformat(value)
    if when.tzinfo is not None:
        raise ValueError("sample times are local times, without a zone")
    return when


def _person(raw) -> Person:
    name, email = raw["name"], raw.get("email", "")
    if not isinstance(name, str) or not isinstance(email, str) or not name.strip():
        raise ValueError("a person needs a name")
    return Person(name.strip(), email.strip().lower())


def _item(source: str, raw) -> Item:
    for key in ("id", "title", "text", "link"):
        if not isinstance(raw[key], str):
            raise ValueError(f"{key} must be text")
    return Item(raw["id"], source, _time(raw["time"]), _time(raw["end"]) if raw.get("end") else None,
                _person(raw["from"]), tuple(_person(p) for p in raw["to"]), raw["title"], raw["text"], raw["link"])


def parse(source: str, records) -> tuple[Item, ...]:
    """Records to Items: sorted, each ID once. One bad record fails the source, so nothing goes missing quietly."""
    if not isinstance(records, list):
        raise SourceError("the data is not in the expected form")
    try:
        items = {item.id: item for item in (_item(source, raw) for raw in records)}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise SourceError("the data is not in the expected form") from None
    return tuple(sorted(items.values(), key=lambda i: (i.time, i.id)))


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SourceError("the file is missing") from None
    except OSError:
        raise SourceError("the file could not be opened") from None
    except (ValueError, RecursionError):
        raise SourceError("the file is damaged") from None


def load_setup(samples: Path, owner: Person | None, clock: datetime) -> Setup:
    """The time and the user. Sample data can fix both. What it leaves out comes from the clock and the settings."""
    raw = _read_json(samples / "demo.json")
    try:
        now = _time(raw["now"]) if "now" in raw else clock
        me = _person(raw["me"]) if "me" in raw else owner
    except (KeyError, TypeError, ValueError, AttributeError):
        raise SourceError("the data is not in the expected form") from None
    if not isinstance(raw, dict):
        raise SourceError("the data is not in the expected form")
    if me is None:
        raise SourceError('it has no "me", and the settings have no owner name')
    return Setup(now, me)


def _last_time(source: str, state: dict):
    """The records and time of the last good load. A damaged state file counts as no earlier load."""
    try:
        records, since = state[source]["records"], _time(state[source]["since"])
        return parse(source, records), records, since
    except (KeyError, TypeError, ValueError, SourceError):
        return (), [], None


def collect(samples: Path, state: dict, now: datetime) -> list[Loaded]:
    out = []
    for source in SOURCES:
        try:
            records = _read_json(samples / f"{source}.json")
            out.append(Loaded(source, parse(source, records), records, now))
        except SourceError as err:
            out.append(Loaded(source, *_last_time(source, state), error=str(err)))
    return out


def to_state(loaded: list[Loaded]) -> dict:
    return {one.source: {"since": one.since.isoformat(timespec="minutes"), "records": one.records}
            for one in loaded if one.since}
