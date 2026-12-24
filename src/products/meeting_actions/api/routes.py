"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from foundation.api.dependencies import PrincipalDep
from products.meeting_actions.application.ai_reading import AIReading
from products.meeting_actions.application.meetings import Meetings
from products.meeting_actions.application.ports import NewMeeting
from products.meeting_actions.domain.export import to_calendar, to_csv, to_markdown

from .schemas import ItemChangeIn, ItemOut, MeetingIn, MeetingInfoOut, MeetingOut

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return meetings older than this id")]
SAMPLE_DAY = date(2026, 6, 9)


def build_router(meetings: Meetings, ai: AIReading, sample: str) -> APIRouter:
    router = APIRouter(tags=["Meeting actions"])

    @router.post("/meetings", status_code=202)
    async def add_meeting(body: MeetingIn, who: PrincipalDep) -> MeetingOut:
        """The transcript is read in the background. Read the meeting until its status is no longer `working`."""
        return MeetingOut.of(await meetings.add(who.org_id, who.actor, body.meeting()))

    @router.post("/meetings/sample", status_code=202)
    async def add_sample(who: PrincipalDep) -> MeetingOut:
        """An invented meeting, to try the product with."""
        example = NewMeeting("Example launch meeting", SAMPLE_DAY, sample, [])
        return MeetingOut.of(await meetings.add(who.org_id, who.actor, example))

    @router.get("/meetings")
    async def list_meetings(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[MeetingInfoOut]:
        """The newest meetings of the organization first, without their transcripts."""
        return [MeetingInfoOut.model_validate(m) for m in await meetings.list(who.org_id, before, limit)]

    @router.get("/meetings/{meeting_id}")
    async def get_meeting(meeting_id: UUID, who: PrincipalDep) -> MeetingOut:
        """One meeting with its transcript, actions and decisions."""
        return MeetingOut.of(await meetings.get(who.org_id, meeting_id))

    @router.delete("/meetings/{meeting_id}", status_code=204)
    async def delete_meeting(meeting_id: UUID, who: PrincipalDep) -> None:
        """Deletes the transcript, the actions and the decisions for everyone."""
        await meetings.delete(who.org_id, meeting_id)

    @router.post("/meetings/{meeting_id}/ai", status_code=202)
    async def read_with_ai(meeting_id: UUID, who: PrincipalDep) -> MeetingOut:
        """Sends the transcript to the AI. Read the meeting until `ai_status` is no longer `working`.
        Actions and decisions that a person changed stay as they are."""
        return MeetingOut.of(await ai.start(who.org_id, meeting_id))

    @router.put("/items/{item_id}")
    async def change_item(item_id: UUID, body: ItemChangeIn, who: PrincipalDep) -> ItemOut:
        """Corrects an action or decision, or sets its status. A new text, owner or date removes its notes."""
        return ItemOut.of(
            await meetings.change_item(who.org_id, item_id, body.revision, body.change(), who.actor)
        )

    @router.get("/meetings/{meeting_id}/calendar.ics", response_class=Response)
    async def calendar(meeting_id: UUID, who: PrincipalDep) -> Response:
        """Dated actions that are still to be done, as all-day events."""
        text = to_calendar(await meetings.minutes(who.org_id, meeting_id), datetime.now(UTC))
        return _file(text, "text/calendar", f"actions-{meeting_id}.ics")

    @router.get("/meetings/{meeting_id}/report.md", response_class=Response)
    async def report(meeting_id: UUID, who: PrincipalDep) -> Response:
        """Actions and decisions as Markdown, with quotes and what to check."""
        text = to_markdown(await meetings.minutes(who.org_id, meeting_id))
        return _file(text, "text/markdown", f"actions-{meeting_id}.md")

    @router.get("/meetings/{meeting_id}/actions.csv", response_class=Response)
    async def table(meeting_id: UUID, who: PrincipalDep) -> Response:
        """Actions and decisions as a table."""
        return _file(to_csv(await meetings.minutes(who.org_id, meeting_id)), "text/csv", f"actions-{meeting_id}.csv")

    return router


def _file(text: str, kind: str, name: str) -> Response:
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    return Response(text.encode(), media_type=f"{kind}; charset=utf-8", headers=headers)
