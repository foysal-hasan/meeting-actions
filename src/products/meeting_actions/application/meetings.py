"""Adding transcripts, finding their actions in the background, and following the actions up."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import date
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.meeting_actions.domain.extraction import extract
from products.meeting_actions.domain.items import Item, Minutes, SavedItem
from products.meeting_actions.domain.transcript import parse_transcript

from .ports import ItemChange, Meeting, MeetingInfo, MeetingUnits, NewMeeting, Status

READ_JOB = "meeting_actions.read"
NO_MEETING = "There is no such meeting."
GAVE_UP = "The app failed while reading this transcript."


class Meetings:
    def __init__(self, units: MeetingUnits):
        self._units = units

    async def add(self, org_id: UUID, actor: str, meeting: NewMeeting) -> Meeting:
        if not meeting.transcript.strip():
            raise InvalidInput("The transcript is empty.")
        async with self._units(org_id) as unit:
            await unit.store.lock_meetings()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.count() >= limit:
                raise LimitReached(f"Your plan keeps {limit:,} meetings. Delete one or upgrade.")
            meeting_id = await unit.store.add(meeting, actor)
            await unit.jobs.add(READ_JOB, {"meeting_id": str(meeting_id)}, org_id)
        return await self.get(org_id, meeting_id)

    async def list(self, org_id: UUID, before: UUID | None, limit: int) -> list[MeetingInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.meetings(before, limit)

    async def get(self, org_id: UUID, meeting_id: UUID) -> Meeting:
        async with self._units(org_id) as unit:
            meeting = await unit.store.meeting(meeting_id)
        if meeting is None:
            raise NotFound(NO_MEETING)
        return meeting

    async def minutes(self, org_id: UUID, meeting_id: UUID) -> Minutes:
        meeting = await self.get(org_id, meeting_id)
        if meeting.status is not Status.READY:
            raise Conflict("This meeting has no results to export.")
        return Minutes(
            meeting.id, meeting.title, meeting.meeting_date,
            [saved.item for saved in meeting.items], list(meeting.rejected),
        )

    async def delete(self, org_id: UUID, meeting_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete(meeting_id):
                raise NotFound(NO_MEETING)

    async def change_item(
        self, org_id: UUID, item_id: UUID, revision: int, change: ItemChange, actor: str
    ) -> SavedItem:
        async with self._units(org_id) as unit:
            if await unit.store.item(item_id) is None:
                raise NotFound("There is no such action or decision.")
            if not await unit.store.change_item(item_id, revision, change, actor):
                raise Conflict("Someone else changed this meanwhile. Open the meeting again to see it.")
            changed = await unit.store.item(item_id)
        if changed is None:
            raise NotFound("There is no such action or decision.")
        return changed

    async def read(self, org_id: UUID, meeting_id: UUID) -> None:
        async with self._units(org_id) as unit:
            meeting = await unit.store.meeting(meeting_id)
        if meeting is None or meeting.status is not Status.WORKING:
            return
        try:
            items, people = await asyncio.to_thread(
                _read, meeting.transcript, meeting.meeting_date, meeting.attendees
            )
        except InvalidInput as e:
            await self._fail(org_id, meeting_id, e.message)
            return
        async with self._units(org_id) as unit:
            await unit.store.finish(meeting_id, people, items)

    async def give_up(self, org_id: UUID, meeting_id: UUID) -> None:
        await self._fail(org_id, meeting_id, GAVE_UP)

    async def _fail(self, org_id: UUID, meeting_id: UUID, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail(meeting_id, error)


def _read(transcript: str, day: date, attendees: Sequence[str]) -> tuple[list[Item], list[str]]:
    turns = parse_transcript(transcript)
    if not turns:
        raise InvalidInput("There is no speech in this transcript.")
    return extract(turns, day, attendees)
