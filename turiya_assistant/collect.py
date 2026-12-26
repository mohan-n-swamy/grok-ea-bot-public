"""Step 1, Collect: read each source, read-only.

Every source is a plug-in with one contract: a name, and a function that returns a list of records or raises
SourceError. A record has an id, a time, people (`from` and `to`), a title, a text and a link; `parse` checks it and
makes an Item. If one source fails in any way, or takes longer than its time limit, the others carry on, and we fall
back to what that source gave us last time.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Thread
from time import monotonic

from .text import clean
from .vault import VaultError

SOURCES = ("calendar", "mail", "chat")
FOLDER = "folder"  # a source too, but only there when the settings name a folder of notes
WHATSAPP = "whatsapp"  # the same: only there when the settings name the file that its reader writes
TIMEOUT = 15       # seconds each source may take
TIMED_OUT = "timed out"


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
    all_day: bool = False


@dataclass(frozen=True)
class Source:
    """One plug-in. `read` returns the records, or is None when the source is switched off."""
    name: str
    read: Callable[[], list] | None
    timeout: float = TIMEOUT


@dataclass(frozen=True)
class Loaded:
    """What one source gave us. `since` is when it last worked, or None if it never has."""
    source: str
    items: tuple[Item, ...]
    records: list
    since: datetime | None
    error: str = ""
    off: bool = False
    took: int = 0  # milliseconds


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
    raw["id"].encode()  # half a character cannot be hashed into a task ID; UnicodeEncodeError is a ValueError
    return Item(raw["id"], source, _time(raw["time"]), _time(raw["end"]) if raw.get("end") else None,
                _person(raw["from"]), tuple(_person(p) for p in raw["to"]), raw["title"], raw["text"], raw["link"],
                raw.get("all_day") is True)


def parse(source: str, records) -> tuple[Item, ...]:
    """Records to Items: sorted, each ID once. One bad record fails the source, so nothing goes missing quietly."""
    if not isinstance(records, list):
        raise SourceError("the data is not in the expected form")
    try:
        items = {item.id: item for item in (_item(source, raw) for raw in records)}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise SourceError("the data is not in the expected form") from None
    return tuple(sorted(items.values(), key=lambda i: (i.time, i.id)))


def _read_json(read: Callable[[], bytes]):
    try:
        return json.loads(read().decode("utf-8"))
    except FileNotFoundError:
        raise SourceError("the file is missing") from None
    except VaultError as err:
        raise SourceError(str(err)) from None
    except OSError:
        raise SourceError("the file could not be opened") from None
    except (ValueError, RecursionError):
        raise SourceError("the file is damaged") from None


def load_setup(samples: Path, owner: Person | None, clock: datetime) -> Setup:
    """The time and the user. Sample data can fix both. What it leaves out comes from the clock and the settings."""
    raw = _read_json((samples / "demo.json").read_bytes)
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


def file_sources(read: Callable[[str], bytes], off: tuple[str, ...] = (), timeout: float = TIMEOUT) -> list[Source]:
    """The sources as local files: calendar.json, mail.json and chat.json. `read` opens one by its name."""
    def reader(name: str) -> Callable[[], list]:
        return lambda: _read_json(lambda: read(f"{name}.json"))
    return [Source(name, None if name in off else reader(name), timeout) for name in SOURCES]


def _read(source: Source) -> list:
    """Reads in a thread of its own, so a source that hangs cannot hold up the route.

    Python cannot stop such a thread. It is left behind, its answer is never used, and it ends with the program.
    """
    records, errors = [], []

    def work() -> None:
        try:
            records.append(source.read())
        except BaseException as err:  # raised again below, where the route can see it
            errors.append(err)
    worker = Thread(target=work, daemon=True)
    worker.start()
    worker.join(source.timeout)
    if worker.is_alive():
        raise SourceError(TIMED_OUT)
    if errors:
        raise errors[0]
    return records[0]


def _load(source: Source, state: dict, now: datetime) -> Loaded:
    items, records, since = _last_time(source.name, state)
    if source.read is None:  # keep the time it last worked, but not the copies of its messages
        return Loaded(source.name, (), [], since, off=True)
    start = monotonic()
    try:
        fresh = _read(source)
        parsed = parse(source.name, fresh)
        try:
            json.dumps(fresh)  # it must fit in the state file
        except (TypeError, ValueError, RecursionError):
            raise SourceError("the data is not in the expected form") from None
        return Loaded(source.name, parsed, fresh, now, took=_since(start))
    except SourceError as err:
        error = clean(str(err)) or "no reason given"
    except (Exception, SystemExit) as err:  # a fault in one plug-in; its message may hold paths or content
        error = f"it stopped with {type(err).__name__}"
    return Loaded(source.name, items, records, since, error, took=_since(start))


def _since(start: float) -> int:
    return round((monotonic() - start) * 1000)


def collect(sources: list[Source], state: dict, now: datetime) -> list[Loaded]:
    return [_load(source, state, now) for source in sources]


def to_state(loaded: list[Loaded]) -> dict:
    return {one.source: {"since": one.since.isoformat(timespec="minutes"), "records": one.records}
            for one in loaded if one.since}
