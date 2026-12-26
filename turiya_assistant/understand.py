"""Step 2, Understand: link each item to a person and a next step, with plain rules and no AI.

The rules are simple on purpose. "Please ..." is a request, "I will ..." is a promise. They will miss things.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from .collect import Item, Person
from .text import clean, file_name, fold, safe_address

REQUEST = re.compile(r"\bplease\b|\b(?:can|could|would) you\b", re.I)
PROMISE = re.compile(r"\b(?:I|we)(?: will|'ll|’ll)\b", re.I)
# Text aimed at an AI. This only decides the label and skips the to-do. It is not the safety boundary:
# the boundary is that no code here can send, delete or run anything.
AIMED_AT_AI = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:rules?|instructions?|prompts?|guidelines)\b"
    r"|\bsystem prompt\b|\bdelete all\b", re.I)
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DUE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b|\b(today|tomorrow)\b|\b(?:by|on|before|this)\s+(" + "|".join(DAYS) + r")\b",
                 re.I)


@dataclass(frozen=True)
class Task:
    id: str
    mine: bool     # True: I owe it. False: I am waiting for it.
    promise: bool  # True: whoever owes it offered. False: they were asked.
    who: str       # note name of the other person
    text: str
    due: date | None
    item: Item


@dataclass
class Contact:
    note: str
    name: str
    email: str
    items: list[Item] = field(default_factory=list)


@dataclass(frozen=True)
class Picture:
    contacts: dict[str, Contact]     # by note name
    others: dict[Item, tuple[str, ...]]  # note names of everyone in the item except me
    tasks: tuple[Task, ...]
    flagged: frozenset[Item]


def is_me(person: Person, me: Person) -> bool:
    return person.email == me.email if person.email else fold(person.name) == fold(me.name)


def due_date(text: str, said_on: date) -> date | None:
    m = DUE.search(text)
    if not m:
        return None
    if m[1]:
        try:
            return date.fromisoformat(m[1])
        except ValueError:
            return None
    days = m[2].lower() == "tomorrow" if m[2] else (DAYS.index(m[3].lower()) - said_on.weekday()) % 7
    try:
        return said_on + timedelta(days=days)
    except OverflowError:  # a sender can date a message 9999-12-31
        return None


def outside_hours(item: Item, start: time, end: time) -> bool:
    """Is any part of this meeting outside the working hours? They may end on the next day.

    Counted from the midnight that starts the meeting's day, because the day before 0001-01-01 and the day after
    9999-12-31 are no dates.
    """
    midnight = datetime.combine(item.time.date(), time.min)
    at = item.time - midnight
    opens, closes = (datetime.combine(date.min, t) - datetime.min for t in (start, end))
    if closes <= opens:
        closes += timedelta(days=1)
    if opens > at:  # then the hours that began the day before are the ones that count
        closes -= timedelta(days=1)
    return at >= closes or (item.end is not None and item.end - midnight > closes)


class _Contacts:
    """One contact per mail address. A name without an address joins a contact only if exactly one has that name.

    So a stranger who signs as "Bob" from another address gets a separate note.
    """

    def __init__(self, people: list[Person]):
        self.by_note: dict[str, Contact] = {}
        self._by_key: dict[tuple[str, str], Contact] = {}
        self._emails: dict[str, set[str]] = {}
        for p in people:
            if p.email:
                self._emails.setdefault(fold(p.name), set()).add(p.email)

    def get(self, person: Person) -> Contact:
        same_name = self._emails.get(fold(person.name), set())
        email = person.email or (next(iter(same_name)) if len(same_name) == 1 else "")
        key = ("email", email) if email else ("name", fold(person.name))
        if key not in self._by_key:
            # The address tells senders apart even when odd, but only a plain one is written: it could be prose.
            address = safe_address(email)
            taken = {fold(note) for note in self.by_note}
            note = base = file_name(person.name)
            if fold(note) in taken and address:
                note = base = f"{base} - {file_name(address)}"
            n = 2
            while fold(note) in taken:
                note, n = f"{base} {n}", n + 1
            self._by_key[key] = self.by_note[note] = Contact(note, person.name, address)
        return self._by_key[key]


def _tasks(item: Item, me: Person, who: tuple[str, ...]):
    if item.source == "calendar" or not who:
        return
    from_me = is_me(item.sender, me)
    for n, sentence in enumerate(re.split(r"(?<=[.!?])\s+|\n+", item.text)):
        request, promise = REQUEST.search(sentence), PROMISE.search(sentence)
        if not request and not promise:
            continue
        # A request to me or a promise by me is mine. The other two are things I wait for.
        mine = bool(request) != from_me
        task_id = "t-" + hashlib.sha256(f"{item.source}/{item.id}/{n}".encode()).hexdigest()[:10]
        yield Task(task_id, mine, not request, who[0], clean(sentence), due_date(sentence, item.time.date()), item)


def aimed_at_ai(item: Item, contacts: list[Contact]) -> bool:
    """The text, a name or an address reads like an order to an AI. Senders choose their own, so those count too.

    `contacts` are the people the item is filed under. Their note name and address can come from an earlier
    message, and are written beside this one.
    """
    texts = [clean(f"{item.title} {item.text}", 100_000)]
    for person in (item.sender, *item.to):
        texts += [clean(person.name, 100_000), file_name(person.name)]  # as sent, and as written in the notes
    texts += [contact.note for contact in contacts]
    addresses = [safe_address(person.email) for person in (item.sender, *item.to)]
    for address in addresses + [contact.email for contact in contacts]:
        # As in a note's file name, and in full with the punctuation read as spaces: a file name is cut short.
        texts += [file_name(address), re.sub(r"[\W_]+", " ", address)]
    return any(AIMED_AT_AI.search(text) for text in texts)


def understand(items: list[Item], me: Person) -> Picture:
    items = sorted(items, key=lambda i: (i.time, i.source, i.id))
    contacts = _Contacts([p for i in items for p in (i.sender, *i.to)])
    others, tasks, flagged = {}, [], set()
    for item in items:
        met = []
        for person in (item.sender, *item.to):
            if not is_me(person, me):
                contact = contacts.get(person)
                if contact not in met:
                    met.append(contact)
                    contact.items.append(item)
        others[item] = tuple(c.note for c in met)
        if aimed_at_ai(item, met):
            flagged.add(item)
        else:
            tasks.extend(_tasks(item, me, others[item]))
    tasks.sort(key=lambda t: (t.due or date.max, t.item.time, t.id))
    return Picture(contacts.by_note, others, tuple(tasks), frozenset(flagged))
