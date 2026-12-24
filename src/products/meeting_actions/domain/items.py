"""Actions and decisions, and the people they belong to."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from uuid import UUID

MAX_TEXT, MAX_QUOTE, MAX_NAME = 500, 1000, 100  # characters


class Kind(StrEnum):
    ACTION = "action"
    DECISION = "decision"


class ItemStatus(StrEnum):
    OPEN = "open"
    CONFIRMED = "confirmed"  # the owner agreed
    DECLINED = "declined"
    DONE = "done"
    DISMISSED = "dismissed"  # a person said this is not an action or decision


@dataclass
class Item:
    """What was found in the transcript. `quote` is always the speaker's own words."""

    kind: Kind
    text: str
    quote: str
    line: int
    owner: str | None = None
    due: date | None = None
    due_phrase: str = ""
    status: ItemStatus = ItemStatus.OPEN
    notes: list[str] = field(default_factory=list)
    source: str = "rules"  # rules, ai or ai+rules

    def __post_init__(self) -> None:
        self.text, self.quote = self.text[:MAX_TEXT], self.quote[:MAX_QUOTE]


@dataclass(frozen=True)
class SavedItem:
    id: UUID
    item: Item
    revision: int  # 0 until a person changes it
    edited_by: str | None


@dataclass(frozen=True)
class Minutes:
    """A meeting's results, as they are exported."""

    meeting_id: UUID
    title: str
    meeting_date: date
    items: list[Item]
    rejected: list[str]


class People:
    """Finds participants by first or full name, and never guesses between two."""

    def __init__(self, names: Iterable[str]):
        self.names = sorted({" ".join(n.split())[:MAX_NAME] for n in names if n.strip()})

    def match(self, name: str) -> tuple[str | None, list[str]]:
        """The participant, or notes that say why there is none."""
        want = name.strip().lower()
        found = [n for n in self.names if n.lower() == want] or [n for n in self.names if n.lower().split()[0] == want]
        if len(found) == 1:
            return found[0], []
        return None, [f"“{name}” matches {len(found)} participants"] if found else []

    @property
    def pattern(self) -> str:
        options = {re.escape(n) for n in self.names} | {re.escape(n.split()[0]) for n in self.names}
        return "|".join(sorted(options, key=lambda o: (-len(o), o))) or r"(?!x)x"


def plain(text: str) -> str:
    for curly, straight in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"')):
        text = text.replace(curly, straight)
    return " ".join(text.split()).casefold()


def same_finding(a: Item, b: Item) -> bool:
    first, second = plain(a.quote), plain(b.quote)
    return a.line == b.line and a.kind == b.kind and (first in second or second in first)
