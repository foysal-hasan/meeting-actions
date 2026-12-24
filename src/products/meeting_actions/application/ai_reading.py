"""The background job that asks the AI for actions the word rules miss, and checks each one."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound, Unavailable
from products.meeting_actions.domain.ai_check import (
    INSTRUCTIONS,
    MAX_TRANSCRIPT,
    AIItems,
    build_prompt,
    check_and_merge,
)
from products.meeting_actions.domain.extraction import extract
from products.meeting_actions.domain.items import Item
from products.meeting_actions.domain.transcript import parse_transcript

from .meetings import NO_MEETING
from .ports import AIStatus, Meeting, MeetingUnits

PRODUCT = "meeting-actions"
AI_JOB = "meeting_actions.ai"
GAVE_UP = "The app failed while the AI was reading this meeting."


class AIReading:
    def __init__(self, units: MeetingUnits, model: LanguageModel):
        self._units, self._model = units, model

    async def start(self, org_id: UUID, meeting_id: UUID) -> Meeting:
        async with self._units(org_id) as unit:
            meeting = await unit.store.meeting(meeting_id)
            if meeting is None:
                raise NotFound(NO_MEETING)
            if len(meeting.transcript) > MAX_TRANSCRIPT:
                raise InvalidInput(f"The AI reads transcripts of up to {MAX_TRANSCRIPT:,} characters. Split this one.")
            run = await unit.store.start_ai(meeting_id)
            if run is None:
                raise Conflict("This meeting is not ready, or the AI is reading it already.")
            await unit.jobs.add(AI_JOB, {"meeting_id": str(meeting_id), "run": run}, org_id)
            started = await unit.store.meeting(meeting_id)
        if started is None:
            raise NotFound(NO_MEETING)
        return started

    async def read(self, org_id: UUID, meeting_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            meeting, plan = await unit.store.meeting(meeting_id), await unit.store.plan()
        if meeting is None or meeting.ai_status is not AIStatus.WORKING or meeting.ai_run != run:
            return
        turns = await asyncio.to_thread(parse_transcript, meeting.transcript)
        try:
            answer = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                prompt=build_prompt(turns, meeting.participants), schema=AIItems,
            )
        except (LimitReached, Unavailable) as e:
            await self._fail(org_id, meeting_id, run, e.message)
            return

        def merge() -> tuple[list[Item], list[str]]:
            rules, people = extract(turns, meeting.meeting_date, meeting.attendees)
            return check_and_merge(answer, turns, rules, people, meeting.meeting_date)

        items, rejected = await asyncio.to_thread(merge)
        async with self._units(org_id) as unit:
            await unit.store.finish_ai(meeting_id, run, items, rejected)

    async def give_up(self, org_id: UUID, meeting_id: UUID, run: int) -> None:
        await self._fail(org_id, meeting_id, run, GAVE_UP)

    async def _fail(self, org_id: UUID, meeting_id: UUID, run: int, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail_ai(meeting_id, run, error)
