"""Finds date phrases and works them out from a reference date.

Anything ambiguous, such as 3/4, has no date and a note. It is never guessed.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

FIRST, LAST = date(2000, 1, 1), date(2100, 12, 31)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = (
    {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
    | {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name}
    | {"sept": 9}
)
NUMBERS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}
SHORT_UNITS = {"eod": "day", "cob": "day", "eow": "week"}
INVALID = "not a valid calendar date"
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_DAY = "|".join(DAYS)
_NUMBER = r"\d{1,3}|" + "|".join(NUMBERS)

PATTERN = re.compile(
    rf"""\b(?:
    (?P<iso>\d{{4}}-\d{{2}}-\d{{2}})
    |(?P<m1>{_MONTH})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y1>\d{{4}}))?(?![\d:])
    |(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>{_MONTH})\b(?:,?\s+(?P<y2>\d{{4}}))?
    |(?P<slash>(?!24/7\b(?!/))\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?)
    |(?P<endof>end\s+of\s+(?:the\s+|this\s+)?(?P<unit>day|week|month|quarter|year|next\s+week|next\s+month))
    |(?P<short>eod|eow|cob)
    |(?P<near>today|tonight|tomorrow)
    |(?P<within>(?:in|within)\s+(?P<n>{_NUMBER})\s+(?P<nunit>business\s+days?|working\s+days?|days?|weeks?))
    |(?P<nextweek>next\s+week)
    |(?:(?P<mod>next|this|last)\s+)?(?P<dow>{_DAY})
    )\b""",
    re.I | re.X,
)

type Found = tuple[date | None, str]  # the date, and a note about how it was read


@dataclass(frozen=True)
class DateHit:
    phrase: str
    date: date | None
    start: int
    note: str = ""


def find_dates(text: str, ref: date) -> list[DateHit]:
    hits: list[DateHit] = []
    days: list[DateHit] = []
    for match in PATTERN.finditer(text):
        if (match["mod"] or "").lower() == "last":
            continue
        found, note = _resolve(match, ref)
        if found and not FIRST <= found <= LAST:
            found, note = None, INVALID
        hits.append(DateHit(match[0], found, match.start(), note))
        if (match["unit"] or SHORT_UNITS.get((match["short"] or "").lower(), "")).lower() != "day":
            days.append(hits[-1])
    return days or hits  # In "Friday EOD" the end of the day is a time, not a second date.


def _resolve(m: re.Match[str], ref: date) -> Found:
    if m["iso"]:
        return _checked(*map(int, m["iso"].split("-")))
    if name := m["m1"] or m["m2"]:
        month, day, year = MONTHS[name.lower()], int(m["d1"] or m["d2"]), m["y1"] or m["y2"]
        return _checked(int(year), month, day) if year else _next(ref, month, day)
    if m["slash"]:
        return _slash([int(part) for part in m["slash"].split("/")], ref)
    if m["endof"] or m["short"]:
        unit = SHORT_UNITS[m["short"].lower()] if m["short"] else " ".join(m["unit"].lower().split())
        return _end_of(unit, ref)
    if m["near"]:
        return ref + timedelta(days=m["near"].lower() == "tomorrow"), ""
    if m["within"]:
        number = m["n"].lower()
        return _within(int(number) if number.isdigit() else NUMBERS[number], m["nunit"].lower(), ref)
    if m["nextweek"]:
        return _friday(ref, 1), "taken as Friday of next week"
    target = DAYS.index(m["dow"].lower())
    if (m["mod"] or "").lower() == "next":
        monday = ref - timedelta(days=ref.weekday()) + timedelta(days=7)
        return monday + timedelta(days=target), "taken as the following calendar week"
    return ref + timedelta(days=(target - ref.weekday()) % 7 or 7), ""


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _checked(year: int, month: int, day: int) -> Found:
    found = _date(year, month, day)
    return found, "" if found else INVALID


def _next(ref: date, month: int, day: int) -> Found:
    """Without a year: this year, or next year when the day is long past."""
    for year in (ref.year, ref.year + 1):
        found = _date(year, month, day)
        if found and found >= ref - timedelta(days=60):
            return found, ""
    return None, INVALID


def _slash(parts: list[int], ref: date) -> Found:
    first, second = parts[:2]
    if first <= 12 and second <= 12 and first != second:
        return None, "could be day/month or month/day"
    month, day = (first, second) if first <= 12 else (second, first)
    if len(parts) == 3:
        return _checked(parts[2] + (2000 if parts[2] < 100 else 0), month, day)
    return _next(ref, month, day)


def _end_of(unit: str, ref: date) -> Found:
    match unit:
        case "day":
            return ref, ""
        case "week":
            return _friday(ref), "taken as Friday"
        case "next week":
            return _friday(ref, 1), "taken as Friday"
        case "month":
            return _month_end(ref.year, ref.month), ""
        case "next month":
            following = _month_end(ref.year, ref.month) + timedelta(days=1)
            return _month_end(following.year, following.month), ""
        case "quarter":
            return _month_end(ref.year, (ref.month - 1) // 3 * 3 + 3), "calendar quarter"
        case _:
            return date(ref.year, 12, 31), "calendar year"


def _within(number: int, unit: str, ref: date) -> Found:
    if unit.startswith("week"):
        return ref + timedelta(weeks=number), ""
    if unit.startswith("day"):
        return ref + timedelta(days=number), ""
    day = ref
    while number:
        day += timedelta(days=1)
        number -= day.weekday() < 5
    return day, "public holidays not considered"


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _friday(ref: date, weeks: int = 0) -> date:
    monday = ref - timedelta(days=ref.weekday())
    if ref.weekday() > 4:  # At the weekend, "this week" means the coming one.
        monday += timedelta(days=7)
    return monday + timedelta(days=4 + 7 * weeks)
