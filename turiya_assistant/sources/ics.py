"""A calendar in the iCalendar format (RFC 5545), from a file or a private web address.

It reads what a daily note needs, and no more. A repeating event counts only on its first date: RRULE is not read.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone, tzinfo

from ..clock import named_zone
from ..collect import Person, SourceError

MAX_BYTES = 10_000_000
MAX_TEXT = 4_000
MAX_EVENTS = 2_000  # the ones nearest to now
MAX_PEOPLE = 50     # invited to each event
MAX_TITLE = 300     # also of a name or an address
MAX_LINK = 2_000    # a longer one is left out, because a cut link leads somewhere else
FOLDED = re.compile(rb"\r?\n[ \t]")
WHEN = re.compile(r"(\d{8})(?:T(\d{6})(Z?))?")
WANTED = {"UID", "SUMMARY", "DESCRIPTION", "DTSTART", "DTEND", "ORGANIZER", "ATTENDEE", "RECURRENCE-ID", "STATUS", "URL"}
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


def _when(params: dict[str, str], value: str, zone: tzinfo) -> tuple[datetime, bool, bool]:
    """Local time without a zone, whether it is a whole day, and whether its time zone is known."""
    m = WHEN.fullmatch(value.strip())
    if not m:
        raise ValueError("not a time")
    if not m[2]:
        return datetime.strptime(m[1], "%Y%m%d"), True, True
    when = datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S")
    name = params.get("TZID", "")
    its_own = timezone.utc if m[3] else named_zone(name) if name else zone
    if its_own is None:
        return when, False, False
    return when if its_own is zone else when.replace(tzinfo=its_own).astimezone(zone).replace(tzinfo=None), False, True


def _person(params: dict[str, str], value: str) -> dict[str, str]:
    email = value.strip()[7:].strip() if value.strip().lower().startswith("mailto:") else ""
    email = email[:MAX_TITLE]
    return {"name": params.get("CN", "").strip()[:MAX_TITLE] or email or "Unknown", "email": email}


def records(data: bytes, zone: tzinfo, owner: Person, now: datetime, days: int) -> list[dict]:
    """The events that start within `days` of today, before or after."""
    first, last = (now.date() + timedelta(days=n) for n in (-days, days))
    out = []
    for event in _events(data):
        def text(name: str) -> str:
            return _plain(event[name][0][1]).strip() if name in event else ""
        if text("STATUS").upper() == "CANCELLED":
            continue
        if "DTSTART" not in event:
            raise SourceError("an event has no start")
        try:
            start, all_day, known = _when(*event["DTSTART"][0], zone)
            end, _, end_known = _when(*event["DTEND"][0], zone) if "DTEND" in event else (None, False, True)
        except (ValueError, OverflowError):
            raise SourceError("an event has a time that cannot be read") from None
        if not first <= start.date() <= last:
            continue
        # Without a UID, what it says stands in for one. One moved date of a series has the UID of the whole series.
        key = [text("UID") or f"{event['DTSTART'][0][1]} {text('SUMMARY')}", text("RECURRENCE-ID")]
        me = {"name": owner.name, "email": owner.email}
        link = text("URL")
        out.append({
            "id": "c-" + hashlib.sha256("\0".join(key).encode("utf-8", "replace")).hexdigest()[:20],
            "time": start.isoformat(), "end": None if all_day or end is None else end.isoformat(), "all_day": all_day,
            "from": _person(*event["ORGANIZER"][0]) if "ORGANIZER" in event else me,
            "to": [_person(*one) for one in event.get("ATTENDEE", [])[:MAX_PEOPLE]],
            "title": (text("SUMMARY")[:MAX_TITLE] or "(no title)") +
                     ("" if known and end_known else " (its time zone is not known here, so check the time)"),
            "text": text("DESCRIPTION")[:MAX_TEXT], "link": link if len(link) <= MAX_LINK else ""})
    if len(out) > MAX_EVENTS:  # a calendar file is in no useful order, so keep today's and drop the far ones
        out = sorted(out, key=lambda r: abs(datetime.fromisoformat(r["time"]) - now))[:MAX_EVENTS]
    return out
