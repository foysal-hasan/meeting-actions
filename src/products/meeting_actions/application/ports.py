"""Storage the meetings need. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.meeting_actions.domain.items import Item, ItemStatus, SavedItem


class Status(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


class AIStatus(StrEnum):
    NONE = "none"
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class NewMeeting:
    title: str
    meeting_date: date
    transcript: str
    attendees: Sequence[str]  # people who did not speak


@dataclass(frozen=True)
class MeetingInfo:
    id: UUID
    title: str
    meeting_date: date
    status: Status
    open_actions: int
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Meeting(MeetingInfo):
    transcript: str
    attendees: Sequence[str]
    participants: Sequence[str]
    error: str | None
    ai_status: AIStatus
    ai_run: int
    ai_error: str | None
    rejected: Sequence[str]  # AI findings that failed the checks
    items: Sequence[SavedItem]


@dataclass(frozen=True)
class ItemChange:
    text: str
    owner: str | None
    due: date | None
    status: ItemStatus


class MeetingStore(Protocol):
    async def plan(self) -> str: ...
    async def lock_meetings(self) -> None: ...
    async def count(self) -> int: ...
    async def add(self, meeting: NewMeeting, actor: str) -> UUID: ...
    async def meetings(self, before: UUID | None, limit: int) -> list[MeetingInfo]: ...
    async def meeting(self, meeting_id: UUID) -> Meeting | None: ...
    async def delete(self, meeting_id: UUID) -> bool: ...
    async def finish(self, meeting_id: UUID, participants: Sequence[str], items: Sequence[Item]) -> bool:
        """Only while the meeting is being read."""

    async def fail(self, meeting_id: UUID, error: str) -> bool:
        """Only while the meeting is being read."""

    async def item(self, item_id: UUID) -> SavedItem | None: ...
    async def change_item(self, item_id: UUID, revision: int, change: ItemChange, actor: str) -> bool:
        """Only if nobody changed the item since this revision."""

    async def start_ai(self, meeting_id: UUID) -> int | None:
        """Return the new run number, or None if the meeting is not ready or the AI is reading it already."""

    async def finish_ai(self, meeting_id: UUID, run: int, items: Sequence[Item], rejected: Sequence[str]) -> bool:
        """Only if this run is still the current one. Items that a person changed stay as they are."""

    async def fail_ai(self, meeting_id: UUID, run: int, error: str) -> bool:
        """Only if this run is still the current one. All items stay."""


class MeetingUnit(Protocol):
    @property
    def store(self) -> MeetingStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class MeetingUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[MeetingUnit]: ...
