"""Minutes as Markdown, CSV and a calendar file. Items that a person dismissed are left out."""

from __future__ import annotations

import hashlib
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from foundation.domain.files import Cell, write_table

from .items import Item, ItemStatus, Kind, Minutes

FOLD_AT = 75  # bytes in one line of a calendar file


def to_markdown(minutes: Minutes) -> str:
    items = _kept(minutes)
    actions = [i for i in items if i.kind is Kind.ACTION]
    live = [a for a in actions if a.status is not ItemStatus.DECLINED]
    groups = (
        ("Actions", [a for a in live if a.owner]),
        ("Needs an owner", [a for a in live if not a.owner]),
        ("Declined", [a for a in actions if a.status is ItemStatus.DECLINED]),
    )
    out = [f"# {minutes.title}", "", f"Meeting on {_day(minutes.meeting_date)}", ""]
    for title, group in groups:
        if group:
            out += [f"## {title} ({len(group)})", "", *(line for a in group for line in _action_lines(a)), ""]
    if decisions := [i for i in items if i.kind is Kind.DECISION]:
        out += [f"## Decisions ({len(decisions)})", ""]
        out += [line for d in decisions for line in (f"- {d.text}", f"  - Line {d.line}: “{d.quote}”")] + [""]
    if not items:
        out += ["No actions or decisions found.", ""]
    if minutes.rejected:
        out += ["## AI findings that failed the quote check (not included)", ""]
        out += [f"- {reason}" for reason in minutes.rejected] + [""]
    return "\n".join(out)


def _action_lines(a: Item) -> list[str]:
    box, who = "x" if a.status is ItemStatus.DONE else " ", f"**{a.owner}**: " if a.owner else ""
    said = f" (“{a.due_phrase}”)" if a.due_phrase else ""
    due = _day(a.due) if a.due else "unclear" if a.due_phrase else "no date"
    return [
        f"- [{box}] {who}{a.text}", f"  - Due: {due}{said}. Status: {a.status}. Found by: {a.source}.",
        f"  - Line {a.line}: “{a.quote}”", *(f"  - Check: {note}" for note in a.notes),
    ]


def to_csv(minutes: Minutes) -> str:
    header = ["kind", "owner", "text", "due", "status", "line", "quote", "notes"]
    rows: list[list[Cell]] = [
        [i.kind, i.owner, i.text, i.due.isoformat() if i.due else None, i.status, i.line, i.quote, "; ".join(i.notes)]
        for i in _kept(minutes)
    ]
    return write_table([header, *rows])


def to_calendar(minutes: Minutes, now: datetime) -> str:
    """All-day events, because many calendar apps ignore to-do entries. Only actions that are still to be
    done and have a date are included."""
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//meeting-actions//EN", "CALSCALE:GREGORIAN"]
    seen: Counter[tuple[int, str]] = Counter()
    for item in minutes.items:
        same = seen[item.line, item.quote]  # One sentence can hold several actions.
        seen[item.line, item.quote] += 1
        if item.kind is Kind.ACTION and item.due and item.status in (ItemStatus.OPEN, ItemStatus.CONFIRMED):
            lines += _event(minutes, item, item.due, stamp, same)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def _event(minutes: Minutes, item: Item, due: date, stamp: str, same: int) -> list[str]:
    # The same action keeps its id, so importing the file again updates the event instead of adding another.
    source = f"{minutes.meeting_id}|{item.line}|{item.quote}" + (f"|{same}" if same else "")
    key = hashlib.sha256(source.encode()).hexdigest()[:24]
    about = f"{minutes.title}, {_day(minutes.meeting_date)}, line {item.line}:\n“{item.quote}”"
    return [
        "BEGIN:VEVENT", f"UID:{key}@meeting-actions", f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{due:%Y%m%d}", f"DTEND;VALUE=DATE:{due + timedelta(days=1):%Y%m%d}",
        "SUMMARY:" + _escape(f"{item.owner or 'Unassigned'}: {item.text}"), "DESCRIPTION:" + _escape(about),
        "TRANSP:TRANSPARENT", "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Action due tomorrow", "TRIGGER:-PT15H",
        "END:VALARM", "END:VEVENT",
    ]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, current, size = [], "", 0
    for character in line:
        width = len(character.encode())
        if size + width > FOLD_AT:
            out.append(current)
            current, size = "", 1  # The next line starts with a space.
        current += character
        size += width
    return "\r\n ".join([*out, current])


def _kept(minutes: Minutes) -> list[Item]:
    return [i for i in minutes.items if i.status is not ItemStatus.DISMISSED]


def _day(day: date) -> str:
    return f"{day:%a} {day.day} {day:%b %Y}"

