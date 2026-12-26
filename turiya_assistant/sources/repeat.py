"""The dates of a repeating event: the part of RRULE (RFC 5545) that calendars use most.

It works on plain dates in the time zone of the event, so 9:00 stays 9:00 when summer time starts or ends. A rule only
picks days that exist: a series on the 31st has no date in April, and one on 29 February has one every leap year.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

MAX_RULE = 1_000      # characters
MAX_INTERVAL = 9_999
MAX_DAYS = 40_000     # days looked at for one rule. Only COUNT needs a look at every day since the first
MAX_ALL_DAYS = 500_000  # the same for a whole calendar
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
FREQUENCIES = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
PARTS = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH", "WKST"}
WHOLE = re.compile(r"[+-]?[0-9]{1,9}")
WEEKDAY = re.compile(r"([+-]?[0-9]{1,2})?(" + "|".join(WEEKDAYS) + ")")


class Unread(ValueError):
    """This rule is damaged, uses a part that is not supported, or takes too much work."""


class Budget:
    """The work that is left for a whole calendar, so that many hostile events cannot take longer than one."""

    def __init__(self, left: int = MAX_ALL_DAYS):
        self.left = left

    def spend(self, amount: int) -> None:
        self.left -= amount
        if self.left < 0:
            raise Unread


@dataclass(frozen=True)
class Rule:
    freq: str
    interval: int
    count: int                          # 0: no limit
    until: tuple[date, Callable[[date], bool]] | None  # the last date, and is a date already too late?
    days: frozenset[tuple[int, int]]    # which one (0: every one, -1: the last) and which weekday
    month_days: frozenset[int]          # -1 is the last day of the month
    months: frozenset[int]
    week_start: int


def _numbers(text: str, low: int, high: int, negative: bool = False) -> frozenset[int]:
    found = set()
    for one in text.split(","):
        if not WHOLE.fullmatch(one) or one[0] == "+" and not negative:
            raise Unread
        number = int(one)
        if not low <= (abs(number) if negative else number) <= high:
            raise Unread
        found.add(number)
    return frozenset(found)


def _parse(text: str, start: datetime, until: Callable[[str], tuple]) -> Rule:
    if len(text) > MAX_RULE:
        raise Unread
    parts = {}
    for part in filter(None, text.strip().upper().split(";")):
        name, _, value = part.partition("=")
        if name not in PARTS or name in parts:  # to leave a part out would give wrong dates
            raise Unread
        parts[name] = value
    freq = parts.get("FREQ")
    if freq not in FREQUENCIES or parts.get("WKST", "MO") not in WEEKDAYS or {"COUNT", "UNTIL"} <= parts.keys():
        raise Unread

    def one(name: str, high: int, default: int) -> int:
        if name not in parts:
            return default
        if "," in parts[name]:
            raise Unread
        return min(_numbers(parts[name], 1, high))
    days = set()
    for day in parts["BYDAY"].split(",") if "BYDAY" in parts else ():
        m = WEEKDAY.fullmatch(day)
        if not m or m[1] and (freq in ("DAILY", "WEEKLY") or not 1 <= abs(int(m[1])) <= 53):
            raise Unread
        days.add((int(m[1] or 0), WEEKDAYS.index(m[2])))
    month_days = _numbers(parts["BYMONTHDAY"], 1, 31, True) if "BYMONTHDAY" in parts else frozenset()
    months = _numbers(parts["BYMONTH"], 1, 12) if "BYMONTH" in parts else frozenset()
    if freq == "WEEKLY" and month_days:
        raise Unread
    # What the rule leaves open comes from the first date.
    if freq == "WEEKLY" and not days:
        days = {(0, start.weekday())}
    elif freq in ("MONTHLY", "YEARLY") and not days and not month_days:
        month_days = frozenset({start.day})
        if freq == "YEARLY" and not months:
            months = frozenset({start.month})
    return Rule(freq, one("INTERVAL", MAX_INTERVAL, 1), one("COUNT", 999_999_999, 0),
                until(parts["UNTIL"]) if "UNTIL" in parts else None, frozenset(days), month_days, months,
                WEEKDAYS.index(parts.get("WKST", "MO")))


def _week(rule: Rule, first: date) -> int:
    """The day the week of `first` starts, as an ordinal. It can be the day before the first date there is."""
    return first.toordinal() - (first.weekday() - rule.week_start) % 7


def _period_at(rule: Rule, first: date, day: date) -> int:
    """The number of the last period that starts on or before `day`. The first date is in period 0."""
    if rule.freq == "DAILY":
        passed = (day - first).days
    elif rule.freq == "WEEKLY":
        passed = (day.toordinal() - _week(rule, first)) // 7
    elif rule.freq == "MONTHLY":
        passed = (day.year - first.year) * 12 + day.month - first.month
    else:
        passed = day.year - first.year
    return max(0, passed // rule.interval)


def _month(year: int, month: int) -> tuple[date, date]:
    last = date(year, 12, 31) if month == 12 else date(year, month + 1, 1) - timedelta(days=1)
    return date(year, month, 1), last


def _period(rule: Rule, first: date, n: int) -> tuple[date, list[tuple[date, date]]]:
    """Where period `n` starts, and the stretches of days in it to look at. BYDAY=2TU counts within one stretch."""
    n *= rule.interval
    if rule.freq == "DAILY":
        day = first + timedelta(days=n)
        return day, [(day, day)]
    if rule.freq == "WEEKLY":
        begins = _week(rule, first) + 7 * n
        day = date.fromordinal(max(begins, 1))
        return day, [(day, date.fromordinal(min(begins + 6, date.max.toordinal())))]
    if rule.freq == "MONTHLY":
        year, month = divmod(first.year * 12 + first.month - 1 + n, 12)
        stretch = _month(year, month + 1)
        return stretch[0], [stretch] if not rule.months or month + 1 in rule.months else []
    year = first.year + n
    whole = date(year, 1, 1), date(year, 12, 31)
    return whole[0], [_month(year, month) for month in sorted(rule.months)] or [whole]


def _fits(rule: Rule, day: date, first: date, last: date) -> bool:
    if rule.months and day.month not in rule.months:
        return False
    if rule.month_days and day.day not in rule.month_days and (
            day.day - _month(day.year, day.month)[1].day - 1 not in rule.month_days):
        return False
    weekday = day.weekday()
    return not rule.days or (0, weekday) in rule.days or (
        ((day - first).days // 7 + 1, weekday) in rule.days or (-((last - day).days // 7) - 1, weekday) in rule.days)


def dates(text: str, start: datetime, until: Callable[[str], tuple], low: date, high: date, budget: Budget) -> list[date]:
    """The dates of this rule after the first one, from `low` to `high`. The first date itself counts for COUNT.

    `start` is the local time of the first date. `until` reads UNTIL as the last date it can allow and a check of
    whether a date is already too late. Raises ValueError or OverflowError if the rule cannot be read.
    """
    rule, first = _parse(text, start, until), start.date()
    if rule.until:
        high = min(high, rule.until[0])
    # Straight to the dates we need, however long ago it began. COUNT has to be counted from the first date.
    n = 0 if rule.count else _period_at(rule, first, low)
    found, seen, looked = [], 1, 0
    while not rule.count or seen < rule.count:
        try:
            begins, stretches = _period(rule, first, n)
        except (ValueError, OverflowError):
            if not n:
                raise
            break  # a later period is past the last date there is
        if begins > high:
            break
        n += 1
        work = max(1, sum((b - a).days + 1 for a, b in stretches))
        looked += work
        if looked > MAX_DAYS:
            raise Unread
        budget.spend(work)
        for a, b in stretches:
            for day in (a + timedelta(days=i) for i in range((b - a).days + 1)):
                if day <= first or not _fits(rule, day, a, b):
                    continue
                if day > high or rule.until and rule.until[1](day):
                    return found
                seen += 1
                if day >= low:
                    found.append(day)
                if seen == rule.count:
                    return found
    return found
