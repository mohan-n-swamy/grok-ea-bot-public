"""Step 3, File: turn the picture into the four outputs, as Markdown blocks.

Text from outside passes through md() or quote() here, with no exceptions.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from .act import Proposal
from .collect import FOLDER, Item, Loaded
from .text import md, quote, safe_link
from .understand import Picture, Task

TODO = "To-do.md"
TICKED = re.compile(r"^- \[[xX]\] .*\^(t-[0-9a-f]{10})\s*$", re.M)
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


def ticked(todo: bytes) -> set[str]:
    """IDs of the tasks the person has ticked in the to-do list."""
    return set(TICKED.findall(todo.decode("utf-8", "replace")))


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


def person_notes(picture: Picture, done: set[str], today: date) -> dict[str, dict[str, str]]:
    out = {}
    for note, contact in picture.contacts.items():
        head = f"# {note}\n" + (f"\n- Email: {md(contact.email)}\n" if contact.email else "")
        open_ = [t for t in picture.tasks if t.who == note and t.id not in done]
        seen = [f"- {short(i.time.date())} {i.time:%H:%M} · {_said(i, picture.others[i])}{source_link(i)}" +
                (FLAG if i in picture.flagged else "") for i in reversed(contact.items)]
        out[f"People/{note}.md"] = {"person": "\n\n".join([
            head.rstrip("\n"),
            section("You owe them", ["- " + _task(t, "../", today, name=False) for t in open_ if t.mine], "Nothing open."),
            section("They owe you", ["- " + _task(t, "../", today, name=False) for t in open_ if not t.mine], "Nothing open."),
            section("Mail, meetings and chats", seen, "Nothing yet.")])}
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
             section("Due today or late", due, "Nothing due."),
             section("Waiting for others", waiting, "Nothing."),
             section("Suggested actions", ["Nothing has been sent or changed. These are only ideas.", "", *ideas]
                     if ideas else [], "None.")]
    broken = [f"- {one.source.capitalize()}: {not_loaded(one, now)}" for one in loaded if one.error]
    if broken:
        parts.append(section("Missing today", broken, ""))
    return {"brief": "\n\n".join(parts)}
