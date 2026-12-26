"""A calendar in the iCalendar format (RFC 5545), from a file or a private web address.

It reads what a daily note needs, and no more. `repeat.py` finds the dates of a repeating event. EXDATE takes dates away,
RDATE adds some, and an event with a RECURRENCE-ID stands in for one date of its series.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone, tzinfo

from ..clock import named_zone
from ..collect import Person, SourceError
from . import repeat

MAX_BYTES = 10_000_000
MAX_TEXT = 4_000
MAX_EVENTS = 2_000  # the ones nearest to now
MAX_REPEATS = 200   # dates of one repeating event, the ones nearest to now
MAX_PEOPLE = 50     # invited to each event
MAX_TITLE = 300     # also of a name or an address
MAX_LINK = 2_000    # a longer one is left out, because a cut link leads somewhere else
FOLDED = re.compile(rb"\r?\n[ \t]")
WHEN = re.compile(r"(\d{8})(?:T(\d{6})(Z?))?", re.ASCII | re.I)
LENGTH = re.compile(r"\+?P(?:(\d{1,4})W|(?=\d|T\d)(?:(\d{1,5})D)?(?:T(?=\d)(?:(\d{1,6})H)?(?:(\d{1,8})M)?(?:(\d{1,9})S)?)?)", re.ASCII)
WANTED = {"UID", "SUMMARY", "DESCRIPTION", "DTSTART", "DTEND", "DURATION", "ORGANIZER", "ATTENDEE", "RECURRENCE-ID", "RRULE",
          "RDATE", "EXDATE", "STATUS", "URL"}
DAMAGED = "the calendar is damaged or was cut short"


def _split(line: str) -> tuple[str, dict[str, str], str]:
    """NAME;PARAM="a:b";PARAM=c:VALUE. A colon or semicolon inside quotes does not count."""
    parts, start, quoted = [], 0, False
    for n, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch in ";:" and not quoted:
            parts.append(line[start:n])
            start = n + 1
            if ch == ":":
                break
    else:
        raise SourceError(DAMAGED)
    params = {}
    for part in parts[1:]:
        name, _, value = part.partition("=")
        params[name.strip().upper()] = value.strip().strip('"')
    return parts[0].strip().upper(), params, line[start:]


def _plain(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], value, flags=re.S)


def _events(data: bytes) -> list[dict[str, list]]:
    if len(data) > MAX_BYTES:
        raise SourceError(f"the calendar is larger than {MAX_BYTES // 1_000_000} MB")
    # Unfolded before it is decoded, because a long line can be folded in the middle of a letter.
    lines = FOLDED.sub(b"", data).decode("utf-8-sig", "replace").replace("\r\n", "\n").split("\n")
    lines = [line for line in lines if line.strip()]
    if not lines or lines[0].strip().upper() != "BEGIN:VCALENDAR":
        raise SourceError("this is not a calendar")
    inside, found, event = [], [], {}
    for line in lines:
        mark, _, part = line.strip().upper().partition(":")
        if mark == "BEGIN":
            inside.append(part)
            if part == "VEVENT":
                event = {}
        elif mark == "END":
            if not inside or inside.pop() != part:
                raise SourceError(DAMAGED)
            if part == "VEVENT":
                found.append(event)
        elif inside[-1:] == ["VEVENT"]:  # an alarm inside an event has a DESCRIPTION of its own
            if re.split("[;:]", line, maxsplit=1)[0].strip().upper() in WANTED:
                name, params, value = _split(line)
                event.setdefault(name, []).append((params, value))
    if inside:
        raise SourceError(DAMAGED)
    return found


@dataclass(frozen=True)
class Time:
    wall: datetime    # as written, without a zone
    zone: tzinfo      # the zone it is written in, or ours if it names none
    whole_day: bool = False
    known: bool = True   # is its time zone known here?
    fixed: bool = False  # does it name a zone that is known?

    def instant(self) -> datetime:
        return self.wall.replace(tzinfo=self.zone).astimezone(timezone.utc)

    def shown(self, zone: tzinfo) -> datetime:
        """Local time without a zone. A whole day is the same day everywhere."""
        return self.wall if self.whole_day else self.instant().astimezone(zone).replace(tzinfo=None)

    def key(self) -> date | datetime:
        """Equal for the same moment written in two zones. A whole day never equals a time."""
        return self.wall.date() if self.whole_day else self.instant()

    def name(self) -> str:
        """For an ID: the same on every run, also when our own zone changes."""
        if self.whole_day:
            return f"{self.wall:%Y%m%d}"
        return f"{self.instant():%Y%m%dT%H%M%SZ}" if self.fixed else f"{self.wall:%Y%m%dT%H%M%S}"


def _time(params: dict[str, str], value: str, zone: tzinfo) -> Time:
    m = WHEN.fullmatch(value.strip())
    if not m:
        raise ValueError("not a time")
    if not m[2]:
        return Time(datetime.strptime(m[1], "%Y%m%d"), zone, True)
    when = datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S")
    name = params.get("TZID", "")
    its_own = timezone.utc if m[3] else named_zone(name) if name else None
    return Time(when, its_own or zone, False, bool(its_own or not name), bool(its_own))


def _person(params: dict[str, str], value: str) -> dict[str, str]:
    email = value.strip()[7:].strip() if value.strip().lower().startswith("mailto:") else ""
    email = email[:MAX_TITLE]
    return {"name": params.get("CN", "").strip()[:MAX_TITLE] or email or "Unknown", "email": email}


def _listed(event: dict[str, list], name: str, start: Time, low: date, high: date, budget: repeat.Budget) -> Iterator[Time]:
    """The times in EXDATE or RDATE from `low` to `high`. One that cannot be read is left out, and so is a PERIOD.

    One without a zone is in the zone of the event.
    """
    first, last = f"{low:%Y%m%d}", f"{high:%Y%m%d}"
    for params, values in event.get(name, []):
        for value in values.split(","):
            if first <= value.strip()[:8] <= last:  # before the slow part, because there can be very many
                budget.spend(10)
                try:
                    one = _time(params, value, start.zone)
                except ValueError:
                    continue
                bare = not (one.whole_day or one.fixed or params.get("TZID"))
                yield replace(one, known=start.known, fixed=start.fixed) if bare else one


def _until(value: str, start: Time) -> tuple[date, Callable[[date], bool]]:
    """UNTIL as the last date of the event it can allow, and a check of whether a date is already too late.

    Times are compared as moments, because a local time can happen twice or not at all. A date alone includes that day.
    """
    until = _time({}, value, start.zone)
    if not (until.whole_day or start.whole_day):
        try:
            end = until.instant()
            last = end.astimezone(start.zone).date() + timedelta(days=1)
            return last, lambda day: replace(start, wall=datetime.combine(day, start.wall.time())).instant() > end
        except OverflowError:  # 99991231T235959Z is a way to say "forever"
            pass
    return until.wall.date(), lambda day: False


def _excluded(event: dict[str, list], start: Time) -> bool:
    """Does EXDATE take the first date away? It has a budget of its own, so a used-up one cannot bring that date back."""
    day, one_day = start.wall.date(), timedelta(days=1)  # written in another zone, it can be the day before or after
    try:
        near = _listed(event, "EXDATE", start, day - one_day, day + one_day, repeat.Budget())
        return any(one.key() == start.key() for one in near)
    except repeat.Unread:
        return True


def _repeats(event: dict[str, list], start: Time, low: date, high: date, now: datetime, zone: tzinfo,
             budget: repeat.Budget) -> tuple[list[Time], bool]:
    """Every date of this event from `low` to `high`, and whether all of its rules were read."""
    found, gone, whole = {}, set(), True
    if low <= start.wall.date() <= high and not _excluded(event, start):
        found[start.key()] = start
    try:
        gone.update(one.key() for one in _listed(event, "EXDATE", start, low, high, budget))
        for one in _listed(event, "RDATE", start, low, high, budget):
            found.setdefault(one.key(), one)
        for _, rule in event.get("RRULE", []):
            try:
                days = repeat.dates(rule, start.wall, lambda value: _until(value, start), low, high, budget)
            except (ValueError, OverflowError):  # its first date still counts, and so do the other rules
                whole = False
                continue
            budget.spend(5 * len(days))
            for day in days:
                one = replace(start, wall=datetime.combine(day, start.wall.time()))
                found.setdefault(one.key(), one)
    except repeat.Unread:  # too many dates in a list
        whole = False
    times = [one for key, one in found.items() if key not in gone]
    if len(times) > MAX_REPEATS:
        times = sorted(times, key=lambda one: abs(one.shown(zone) - now))[:MAX_REPEATS]
    return times, whole


def _end(event: dict[str, list], first: Time, last: Time | None, start: Time, zone: tzinfo) -> str | None:
    """When the event that begins at `start` ends, in our local time. DTEND gives an exact length, and so do the hours of DURATION.
    Its days are days on the calendar, also when summer time starts or ends."""
    try:
        if last:
            ends = start.instant() + (last.instant() - first.instant())
        else:
            m = LENGTH.fullmatch(event["DURATION"][0][1].strip().upper()) if "DURATION" in event else None
            if not m:
                return None
            weeks, days, hours, minutes, seconds = (int(n or 0) for n in m.groups())
            until = replace(start, wall=start.wall + timedelta(weeks=weeks, days=days))
            ends = until.instant() + timedelta(hours=hours, minutes=minutes, seconds=seconds)
        return ends.astimezone(zone).replace(tzinfo=None).isoformat()
    except OverflowError:  # past the first or the last date there is
        return None


def _nearest(found: list[dict], now: datetime) -> list[dict]:
    return sorted(found, key=lambda r: abs(datetime.fromisoformat(r["time"]) - now))[:MAX_EVENTS]


def _replaces(event: dict[str, list], zone: tzinfo) -> Time | None:
    """The date of the series that this event stands in for, if that can be read."""
    try:
        time = _time(*event["RECURRENCE-ID"][0], zone)
        time.key()
        return time
    except (KeyError, ValueError, OverflowError):
        return None


def records(data: bytes, zone: tzinfo, owner: Person, now: datetime, days: int) -> list[dict]:
    """The events that start within `days` of today, before or after. A repeating one is there once for each date."""
    first, last = (now.date() + timedelta(days=n) for n in (-days, days))
    low, high = first - timedelta(days=2), last + timedelta(days=2)  # a date can be another one in another zone
    events, budget, out = _events(data), repeat.Budget(), []

    def text(event: dict[str, list], name: str) -> str:
        return _plain(event[name][0][1]).strip() if name in event else ""
    replaced: dict[str, set] = {}  # also by a cancelled one: that is how one date of a series is called off
    for event in events:
        time = _replaces(event, zone)
        if time and text(event, "UID"):
            replaced.setdefault(text(event, "UID"), set()).add(time.key())
    for event in events:
        if text(event, "STATUS").upper() == "CANCELLED":
            continue
        if "DTSTART" not in event:
            raise SourceError("an event has no start")
        try:
            start = _time(*event["DTSTART"][0], zone)
            end = _time(*event["DTEND"][0], zone) if "DTEND" in event else None
        except ValueError:
            raise SourceError("an event has a time that cannot be read") from None
        uid, alone, whole = text(event, "UID"), "RECURRENCE-ID" in event, True
        series = not alone and ("RRULE" in event or "RDATE" in event)
        if series:
            times, whole = _repeats(event, start, low, high, now, zone, budget)
            times = [one for one in times if one.key() not in replaced.get(uid, ())]
        else:
            times = [start] if low <= start.wall.date() <= high else []
            if times and not alone and _excluded(event, start):
                times = []
        times = [one for one in times if first <= one.shown(zone).date() <= last]
        if not times:
            continue
        # Without a UID, what it says stands in for one. Each date of a series has the UID of the whole series, so its
        # ID also holds the date it has by the rule. An event that was moved keeps the ID of the date it stands in for.
        uid = uid or f"{event['DTSTART'][0][1]} {text(event, 'SUMMARY')}"
        instead = _replaces(event, zone) if alone else None
        which = instead.name() if instead else text(event, "RECURRENCE-ID")
        link = text(event, "URL")
        shared = {
            "from": _person(*event["ORGANIZER"][0]) if "ORGANIZER" in event else {"name": owner.name, "email": owner.email},
            "to": [_person(*one) for one in event.get("ATTENDEE", [])[:MAX_PEOPLE]],
            "text": text(event, "DESCRIPTION")[:MAX_TEXT], "link": link if len(link) <= MAX_LINK else ""}
        title = text(event, "SUMMARY")[:MAX_TITLE] or "(no title)"
        if not whole:
            title += " (not all of its repeats can be read here, so check the other dates)"
        for one in times:
            key = "\0".join((uid, one.name() if series else which))
            ends = None if one.whole_day else _end(event, start, end, one, zone)
            unknown = not one.known or end is not None and not end.known
            out.append({
                "id": "c-" + hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:20],
                "time": one.shown(zone).isoformat(),
                "end": ends, "all_day": one.whole_day,
                "title": title + (" (its time zone is not known here, so check the time)" if unknown else ""), **shared})
        if len(out) > 10 * MAX_EVENTS:  # now and then, so that a calendar full of repeats does not fill the memory
            out = _nearest(out, now)
    # A calendar file is in no useful order, so keep today's and drop the far ones.
    return _nearest(out, now) if len(out) > MAX_EVENTS else out
