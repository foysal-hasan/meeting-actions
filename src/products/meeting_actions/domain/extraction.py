"""Finds actions and decisions with word rules. A reply can confirm, decline or move the request before it."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date

from foundation.domain.errors import InvalidInput

from .dates import find_dates
from .items import Item, ItemStatus, Kind, People
from .transcript import Turn, sentences

MAX_PEOPLE, MAX_ITEMS = 200, 1000
REPLY_WITHIN = 2  # turns
NOT_ACTIONS = re.compile(
    r"^(?:be|have to (?:say|admit)|say|admit|just say|never|not|see|assume|bet|guess|think it|miss|try to be brief|"
    r"hear|remember|imagine|understand|agree|wait|need to (?:drop|leave|go)|drop off|let you)\b", re.I
)
COMMIT = re.compile(
    r"\b(?:I['’]ll|I will|I['’]m going to|I am going to|I can (?=take|do|send|write|draft|"
    r"set|ask|check|call|book|fix|handle|own|update|share|prepare|review|follow))\s*(?P<task>.+)", re.I
)
TEAM = re.compile(
    r"\b(?:we (?:need|have) to|we should|(?:someone|somebody) (?:needs to|should|has to))\s+(?P<task>.+)", re.I
)
ASK = re.compile(r"\b(?:can|could|would|will) you\s+(?:please\s+)?(?P<task>.+)|\bplease\s+(?P<task2>.+)", re.I)
DECISION = re.compile(
    r"\b(?:we(?:['’]ve| have)? (?:decided|agreed)|(?:it['’]s|that['’]s) (?:decided|agreed|settled)|"
    r"let['’]s go with|we(?:['’]re| are) going with|final decision|we['’]ll go with)\b", re.I
)
EXPLICIT = re.compile(
    r"^\s*(?:[-*•]\s*)?(?P<label>action(?: item)?s?|todo|decision|decided|agreed)\s*:\s*(?P<body>.+)", re.I
)
NOT_ASKED = re.compile(r"^(?:all |everyone |everybody )?(?:hear|see (?:me|my|this|that|it|the screen))\b", re.I)
REFUSED = re.compile(r"^(?:not|never)\b", re.I)
WILL = r"will(?!\s+be\s+(?!\w+ing\b))"  # "Tom will be late" asks nothing of Tom.
YES = re.compile(
    r"^(?:yes|yep|yeah|sure|ok|okay|will do|no problem|absolutely|of course|on it|happy to|can do)\b", re.I
)
NO = re.compile(r"^(?:no\b(?! problem)|sorry\b|i can['’]?t|i cannot|i won['’]t|not me|unfortunately)", re.I)
VAGUE = re.compile(r"^(?:do|have|get|take|handle|send|finish)?\s*(?:it|that|this|them)\b", re.I)
CONDITIONAL = re.compile(r"(?:if|once|unless)\b", re.I)


def extract(turns: Sequence[Turn], ref: date, attendees: Sequence[str] = ()) -> tuple[list[Item], list[str]]:
    """The items in the order of the transcript, and the participants. `attendees` are people who did not speak."""
    people = People([*(t.speaker for t in turns if t.speaker), *attendees])
    if len(people.names) > MAX_PEOPLE:
        raise InvalidInput(f"This transcript has more than {MAX_PEOPLE} speakers. Check its format.")
    reader = _Reader(people, ref)
    for index, turn in enumerate(turns):
        for position, sentence in enumerate(sentences(turn.text)):
            reader.read(index, turn, sentence, first=position == 0)
        if len(reader.items) > MAX_ITEMS:
            raise InvalidInput(f"This transcript has more than {MAX_ITEMS:,} actions. Split it into parts.")
    return reader.items, people.names


def set_due(item: Item, text: str, ref: date) -> None:
    hits = find_dates(text, ref)
    if not hits:
        return
    hit = hits[-1]
    item.due, item.due_phrase = hit.date, hit.phrase
    if hit.note:
        item.notes.append(f"date “{hit.phrase}”: {hit.note}")
    if re.search(r"\bbefore\s+$", text[: hit.start], re.I):
        item.notes.append(f"said “before {hit.phrase}”, so finish earlier than the date shown")
    if hit.date and hit.date < ref:
        item.notes.append("this date is before the meeting")
    if len({h.date for h in hits}) > 1:
        item.notes.append("several dates mentioned; the last one was used")


class _Reader:
    def __init__(self, people: People, ref: date):
        self.items: list[Item] = []
        self._people, self._ref = people, ref
        self._asked: tuple[Item, int] | None = None  # a request that waits for its owner's reply
        names = people.pattern
        self._address = re.compile(rf"(?:^|[,.]\s*|\b(?:and|so|ok|okay)\s+)(?P<n>{names}),\s*(?P<rest>.+)", re.I)
        self._trailing = re.compile(rf",\s*(?P<n>{names})\s*\?*$", re.I)
        self._third = re.compile(rf"\b(?P<n>{names})\s+(?:{WILL}|is going to|needs to|to)\s+(?P<task>.+)", re.I)
        self._labelled = re.compile(rf"(?P<n>{names})\s*(?:to|will|:|-)\s+(?P<task>.+)", re.I)

    def read(self, index: int, turn: Turn, sentence: str, *, first: bool) -> None:
        if self._is_reply(index, turn, sentence, first=first):
            return
        if explicit := EXPLICIT.match(sentence):
            self.items.append(self._explicit(explicit, turn, sentence))
        elif DECISION.search(sentence) and not sentence.endswith("?"):
            self.items.append(Item(Kind.DECISION, _clean(sentence), sentence, turn.line))
        else:
            self._action(index, turn, sentence)

    def _is_reply(self, index: int, turn: Turn, sentence: str, *, first: bool) -> bool:
        """A direct reply settles the request instead of adding a new action."""
        if not self._asked or index - self._asked[1] > REPLY_WITHIN or turn.speaker != self._asked[0].owner:
            return False
        asked = self._asked[0]
        commit = COMMIT.search(sentence)
        vague = bool(commit and VAGUE.match(commit["task"]))
        if first and NO.match(sentence):
            asked.status = ItemStatus.DECLINED
            asked.notes.append(f"declined on line {turn.line}")
            self._asked = None
            return True
        if not vague and not (first and YES.match(sentence)):
            return False
        asked.status = ItemStatus.CONFIRMED
        dates = find_dates(sentence, self._ref)
        if dates and dates[-1].date != asked.due:
            new, before = dates[-1], asked.due_phrase or "no date"
            asked.due, asked.due_phrase = new.date, new.phrase
            asked.notes.append(f"owner answered “{new.phrase}” (was {before})")
            if new.note:
                asked.notes.append(f"date “{new.phrase}”: {new.note}")
        return vague or not commit

    def _explicit(self, match: re.Match[str], turn: Turn, sentence: str) -> Item:
        if not match["label"].lower().startswith(("action", "todo")):
            return Item(Kind.DECISION, _clean(match["body"]), sentence, turn.line)
        body, owner = match["body"], None
        notes: list[str] = []
        if named := self._labelled.match(body):
            owner, notes = self._people.match(named["n"])
            body = named["task"]
        item = Item(Kind.ACTION, _clean(body), sentence, turn.line, owner, notes=notes)
        set_due(item, sentence, self._ref)
        return item

    def _action(self, index: int, turn: Turn, sentence: str) -> None:
        named = self._address.search(sentence)
        ask, commit = ASK.search(named["rest"] if named else sentence), COMMIT.search(sentence)
        question = sentence.endswith("?")
        task, owner = None, None
        notes: list[str] = []
        if ask:
            task, owner, notes = self._request(ask, named, sentence)
        elif commit and not NOT_ACTIONS.match(commit["task"]):
            task, owner = commit["task"], turn.speaker
        elif (third := self._third.search(sentence)) and not question:
            task = third["task"]
            owner, notes = self._people.match(third["n"])
        elif (team := TEAM.search(sentence)) and not question:
            task, notes = team["task"], ["nobody took this"]
        if not task or len(task.split()) < 2 or (NOT_ASKED if ask else REFUSED).match(task):
            return
        if CONDITIONAL.match(sentence):
            notes.append("conditional: read the quote")
        item = Item(Kind.ACTION, _clean(task), sentence, turn.line, owner, notes=notes)
        set_due(item, sentence, self._ref)
        if commit and not ask:
            item.status = ItemStatus.CONFIRMED
        self.items.append(item)
        if ask and owner:
            self._asked = item, index

    def _request(
        self, ask: re.Match[str], named: re.Match[str] | None, sentence: str
    ) -> tuple[str | None, str | None, list[str]]:
        task = ask["task"] or ask["task2"]
        tail = self._trailing.search(sentence)
        if called := named or tail:
            owner, notes = self._people.match(called["n"])
            return task if named else self._trailing.sub("", task), owner, notes
        if sentence.endswith("?") or ask["task"]:
            return task, None, ["asked, but it is not clear who was meant"]
        return None, None, []  # "please" without a request to anyone


def _clean(task: str) -> str:
    task = task.strip().rstrip(".?!,; ")
    return task[:1].upper() + task[1:]
