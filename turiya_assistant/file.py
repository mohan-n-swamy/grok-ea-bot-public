"""Step 3, File: turn the picture into the four outputs, as Markdown blocks, and find what goes to the archive.

Text from outside passes through md() or quote() here, with no exceptions.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime

from .act import Proposal
from .collect import FOLDER, Item, Loaded
from .text import md, quote, safe_link
from .understand import Picture, Task
from .vault import ARCHIVE

TODO = "To-do.md"
HISTORY = "Mail, meetings and chats"
DUE, WAITING = "Due today or late", "Waiting for others"  # in the brief
TASK_ROW = re.compile(r"^- \[(.)\] .*\^(t-[0-9a-f]{10})\s*$", re.M)
ROW = re.compile(r"\s*[-*+] +(?:\[(.)\](?: +|$))?(.*)")
ROW_ID = re.compile(r"\s*\^([ti]-[0-9a-f]{10})\s*$")
FLAG = " **Contains instructions aimed at an AI. Shown as text only. Nothing was done.**"


def day(d: date) -> str:
    return f"{d:%A}, {d.day} {d:%B %Y}"


def short(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def source_link(item: Item) -> str:
    link = safe_link(item.link)
    return f" ([{item.source}]({link}))" if link else f" ({item.source})"


def person_link(note: str, up: str = "../") -> str:
    return f"[{note}](<{up}People/{note}.md>)"


def section(title: str, lines: list[str], empty: str) -> str:
    return "\n".join([f"## {title}", *(lines or [empty])])


def not_loaded(one: Loaded, now: datetime) -> str:
    """The health line of a source that failed."""
    if one.since is None:
        return f"not loaded since {now:%H:%M} (first try: {md(one.error)})"
    on = "" if one.since.date() == now.date() else f" on {short(one.since.date())}"
    return f"not loaded since {one.since:%H:%M}{on} ({md(one.error)})"


def _health(one: Loaded, now: datetime) -> str:
    return "switched off" if one.off else not_loaded(one, now) if one.error else f"loaded at {one.since:%H:%M}"


def _ticks(text: str) -> dict[str, bool]:
    """Each task in this text and if it is ticked. The last row about a task counts."""
    return {task: box in "xX" for box, task in TASK_ROW.findall(text)}


def ticked(todo: bytes, archive: dict[str, str]) -> set[str]:
    """IDs of the tasks the person has ticked. The to-do list wins over the archive, where a task may come back from."""
    ticks = {**_ticks("\n".join(archive.values())), **_ticks(todo.decode("utf-8", "replace"))}
    return {task for task, done in ticks.items() if done}


def _rows(block: str) -> list[tuple[str, str]]:
    """Every list row, with the heading above it."""
    heading, rows = "", []
    for line in block.split("\n"):
        line = line.rstrip()  # first: "- " must not pass as a row and then lose the space that makes it one
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
        elif ROW.match(line):
            rows.append((heading, line))
    return rows


def leaving(rel: str, old: str, new: str) -> dict[str, tuple[str, str, str]]:
    """The rows that `old` has and `new` does not, by ID: the tick box, whose row or which list, and the text.

    `old` and `new` are the to-do list, or a person's note, where only the history counts: the tasks there are in the
    to-do list too. A row without an ID is from an older version, or the person wrote it here. It gets one from its text.
    """
    person = rel != TODO
    now = [row for _, row in _rows(new)]
    ids, texts = {m[1] for m in map(ROW_ID.search, now) if m}, {ROW_ID.sub("", row) for row in now}
    out = {}
    for heading, row in _rows(old):
        found = ROW_ID.search(row)
        if (person and heading != HISTORY) or (found[1] in ids if found else row in texts):
            continue
        box, text = ROW.match(row).groups()
        text = ROW_ID.sub("", text)  # after the split: a row that is only an ID has nothing left before it
        if text:
            key = found[1] if found else "i-" + hashlib.sha256(row.encode("utf-8", "surrogateescape")).hexdigest()[:10]
            place = person_link(rel[len("People/"):-len(".md")]) if person else heading
            out[key] = (f"[{box}] " if box else "", place, text.replace("](<People/", "](<../People/"))
    return out


def archive_rows(leavers: list[dict[str, tuple[str, str, str]]], archive: dict[str, str]) -> list[str]:
    """New rows for the archive. One that is there already is left out, unless its tick has changed since.

    A meeting with three people leaves three notes and becomes one row with three names.
    """
    kept = "\n".join(archive.values())
    there, ticks = {m[1] for m in map(ROW_ID.search, kept.split("\n")) if m}, _ticks(kept)
    rows: dict[str, tuple[str, list[str], str]] = {}
    for leaver in leavers:
        for key, (box, place, text) in leaver.items():
            if key not in there or (key in ticks and ticks[key] != (box in ("[x] ", "[X] "))):
                rows.setdefault(key, (box, [], text))[1].append(place)
    return [f"- {box}{' · '.join(filter(None, (', '.join(places), text)))} ^{key}" for key, (box, places, text) in rows.items()]


def archive_path(today: date) -> str:
    return f"{ARCHIVE}/{today:%Y-%m}.md"


def archive_note(rows: list[str], inside: str, today: date) -> tuple[str, str, str]:
    """The note for this month, its first lines if it is new, and the rows under the day they were archived.

    `inside` is what that note has between its archive markers now. Headings outside them are the person's own.
    """
    rel, title = archive_path(today), f"## Archived on {day(today)}"
    titles = [line.rstrip() for line in inside.split("\n") if line.startswith("## ")]
    head = (f"# Archive: {today:%B %Y}\n\nWhat is no longer in your sources, and so has left the to-do list and the "
            "person notes. An empty box was never ticked. Rows are only added here, never changed.")
    return rel, head, "\n".join(rows if titles[-1:] == [title] else ["", title, *rows])


def _task(t: Task, up: str, today: date, name: bool = True) -> str:
    due = "" if not t.due else f" · due {short(t.due)}" + (" (late)" if t.due < today else "")
    who = person_link(t.who, up) + ": " if name else ""
    return f"{who}{quote(t.text)}{due}{source_link(t.item)}"


def _said(item: Item, others: tuple[str, ...]) -> str:
    """Title and text. A one-to-one chat is titled with the person's name, which would only repeat it."""
    parts = [quote(t) for t in (item.title, item.text) if t and t not in others]
    return ": ".join(parts) or "(no text)"


def _message(item: Item, picture: Picture) -> str:
    people = ", ".join(person_link(n) for n in picture.others[item]) or "no one else"
    flag = FLAG if item in picture.flagged else ""
    return f"- {item.time:%H:%M} {people} · {_said(item, picture.others[item])}{source_link(item)}{flag}"


def _note(item: Item, picture: Picture) -> str:
    return f"- {item.time:%H:%M} {_said(item, ())}{source_link(item)}{FLAG if item in picture.flagged else ''}"


def _meeting(item: Item, picture: Picture, outside: frozenset[Item]) -> str:
    people = ", ".join(person_link(n) for n in picture.others[item]) or "only you"
    end = f"–{item.end:%H:%M}" if item.end else ""
    late = " · outside your working hours" if item in outside else ""
    flag = FLAG if item in picture.flagged else ""
    when = "All day" if item.all_day else f"{item.time:%H:%M}{end}"
    return f"- {when} {quote(item.title)} with {people}{late}{source_link(item)}{flag}"


def daily_note(loaded: list[Loaded], picture: Picture, now: datetime, outside: frozenset[Item]) -> dict[str, str]:
    """`outside` holds the meetings that are outside the working hours."""
    health = [f"- {one.source.capitalize()}: {_health(one, now)}" for one in loaded]
    blocks = {"day": f"# {day(now.date())}\n\n" + section("Sources", health, "")}
    for one in loaded:
        today = [i for i in one.items if i.time.date() == now.date()]
        lines = [_meeting(i, picture, outside) if one.source == "calendar" else
                 _note(i, picture) if one.source == FOLDER else _message(i, picture) for i in today]
        empty = ("Nothing to show, because this is switched off." if one.off else
                 "Nothing to show, because this did not load." if one.error else "Nothing today.")
        blocks[one.source] = section(one.source.capitalize(), lines, empty)
    return blocks


def _item_id(item: Item) -> str:
    return " ^i-" + hashlib.sha256(f"{item.source}/{item.id}".encode()).hexdigest()[:10]


def person_notes(picture: Picture, done: set[str], today: date) -> dict[str, dict[str, str]]:
    out = {}
    for note, contact in picture.contacts.items():
        head = f"# {note}\n" + (f"\n- Email: {md(contact.email)}\n" if contact.email else "")
        open_ = [t for t in picture.tasks if t.who == note and t.id not in done]
        seen = [f"- {short(i.time.date())} {i.time:%H:%M} · {_said(i, picture.others[i])}{source_link(i)}" +
                (FLAG if i in picture.flagged else "") + _item_id(i) for i in reversed(contact.items)]
        out[f"People/{note}.md"] = {"person": "\n\n".join([
            head.rstrip("\n"),
            section("You owe them", ["- " + _task(t, "../", today, name=False) for t in open_ if t.mine], "Nothing open."),
            section("They owe you", ["- " + _task(t, "../", today, name=False) for t in open_ if not t.mine], "Nothing open."),
            section(HISTORY, seen, "Nothing yet.")])}
    return out


def todo_list(picture: Picture, done: set[str], today: date) -> dict[str, str]:
    def rows(mine: bool) -> list[str]:
        return [f"- [{'x' if t.id in done else ' '}] {_task(t, '', today)} ^{t.id}"
                for t in picture.tasks if t.mine == mine]
    return {"todo": "\n\n".join(["# To-do\n\nTick a box when it is done. Your ticks are kept.",
                                 section("You owe", rows(True), "Nothing open."),
                                 section("Waiting for others", rows(False), "Nothing open.")])}


def morning_brief(loaded: list[Loaded], picture: Picture, open_: list[Task], proposals: list[Proposal],
                  now: datetime, outside: frozenset[Item]) -> dict[str, str]:
    today = now.date()
    meetings = [_meeting(i, picture, outside) for one in loaded if one.source == "calendar"
                for i in one.items if i.time.date() == today]
    due = ["- " + _task(t, "../", today) for t in open_ if t.mine and t.due and t.due <= today]
    waiting = ["- " + _task(t, "../", today) for t in open_ if not t.mine]
    ideas = [f"- {p.kind} {person_link(p.task.who)} about {quote(p.task.text)}" for p in proposals]
    parts = [f"# Morning brief: {day(today)}", section("Meetings today", meetings, "No meetings."),
             section(DUE, due, "Nothing due."),
             section(WAITING, waiting, "Nothing."),
             section("Suggested actions", ["Nothing has been sent or changed. These are only ideas.", "", *ideas]
                     if ideas else [], "None.")]
    broken = [f"- {one.source.capitalize()}: {not_loaded(one, now)}" for one in loaded if one.error]
    if broken:
        parts.append(section("Missing today", broken, ""))
    return {"brief": "\n\n".join(parts)}
