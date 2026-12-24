"""Splits plain-text, WebVTT and SRT transcripts into speaker turns."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

# A capital letter, or a letter of a script that has no capitals.
_LOWER = "".join(c for c in map(chr, range(0x250, 0x10000)) if c.islower())
_CAPITAL = rf"(?![a-zß-öø-ÿ{_LOWER}])[^\W\d_]"
_LINKS = "de|del|della|da|do|dos|das|di|du|la|le|van|von|der|den|ter|ten|bin|bint|ibn|al|el|af|av|y|e"
_UNNAMED = r"(?i:(?:unknown )?(?:speaker|participant|person|guest|user|caller|host)) \d{1,3}"
NAME = (
    rf"(?:{_UNNAMED}|{_CAPITAL}[\w.'’-]*"
    rf"(?:\s+(?:(?:(?:{_LINKS})\s+){{0,2}}{_CAPITAL}[\w.'’-]*|\([^()]{{1,40}}\))){{0,4}})"
)
STAMP = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?"
LABELS = {
    "action", "actions", "action item", "action items", "todo", "decision", "decided", "agreed", "note", "notes",
    "date", "agenda", "attendees", "present", "subject", "next steps",
}
TURN = re.compile(
    rf"^(?:[\[(]?(?:{STAMP})[\])]?\s*[-–]?\s*)?(?P<name>{NAME})\s*(?:[\[(](?:{STAMP})[\])])?\s*:\s+(?P<text>.+)$"
)
HEADER = re.compile(rf"^(?P<open>\[)?(?P<name>{NAME})(?(open)\])\s+{STAMP}$")
CUE = re.compile(rf"^{STAMP}\s*-->\s*{STAMP}")
VOICE = re.compile(r"<v(?:\.[^ >]*)?\s+([^<>]+)>")
TAG = re.compile(r"<[^<>]+>")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'“\d])")


@dataclass(frozen=True)
class Turn:
    line: int
    speaker: str | None
    text: str


@dataclass
class _Draft:
    line: int
    speaker: str | None
    parts: list[str] = field(default_factory=list)


def parse_transcript(raw: str) -> list[Turn]:
    """Consecutive cues by one speaker are joined, so sentences stay whole."""
    raw = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    turns: list[_Draft] = []
    is_cues = "-->" in raw
    pending, gap = None, True

    def add(line: int, speaker: str | None, text: str, join: bool) -> None:
        if join and turns and turns[-1].speaker == speaker:
            turns[-1].parts.append(text)
        else:
            turns.append(_Draft(line, speaker, [text]))

    lines = raw.split("\n")
    for number, line in enumerate(lines, 1):
        text = " ".join(line.split())
        if not text:
            gap = True
            continue
        if is_cues:
            if gap and number < len(lines) and CUE.match(lines[number].strip()):
                continue  # the name of the next cue
            if CUE.match(text) or text.startswith(("WEBVTT", "NOTE", "Kind:", "Language:")) or text.isdigit():
                continue
            voice = VOICE.match(text)
            text = html.unescape(TAG.sub("", text)).strip()
            if voice:
                add(number, voice[1].strip(), text, join=True)
                continue
        elif header := HEADER.match(text):
            pending, gap = header["name"], False
            continue
        turn = TURN.match(text)
        if turn and turn["name"].lower() not in LABELS:
            pending = None
            add(number, turn["name"], turn["text"], join=is_cues)
        elif turn:  # An explicit "ACTION: ..." line has no speaker.
            add(number, None, text, join=False)
        elif pending:
            add(number, pending, text, join=True)
        elif turns and (is_cues or not gap) and turns[-1].speaker:
            turns[-1].parts.append(text)
        else:
            add(number, None, text, join=False)
        gap = False
    return [Turn(t.line, t.speaker, text) for t in turns if (text := " ".join(t.parts).strip())]


def sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE_END.split(text) if part.strip()]
