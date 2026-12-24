"""Request and response shapes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from foundation.api.text import Text, no_null_bytes
from products.meeting_actions.application.ports import AIStatus, ItemChange, Meeting, NewMeeting, Status
from products.meeting_actions.domain.dates import FIRST, LAST
from products.meeting_actions.domain.items import MAX_NAME, MAX_TEXT, ItemStatus, Kind, SavedItem

MAX_TRANSCRIPT = 500_000


def _one_line(text: str) -> str:
    text = " ".join(no_null_bytes(text).split())
    if not text:
        raise ValueError("Write some text")
    return text


Line = Annotated[str, AfterValidator(_one_line)]
Name = Annotated[Line, Field(min_length=1, max_length=MAX_NAME)]
Day = Annotated[date, Field(ge=FIRST, le=LAST)]


class MeetingIn(BaseModel):
    title: Line = Field(default="Untitled meeting", min_length=1, max_length=200)
    meeting_date: Day = Field(description="Words such as “by Friday” are worked out from this day")
    transcript: Text = Field(
        min_length=1, max_length=MAX_TRANSCRIPT, description="Plain text, WebVTT or SRT",
        examples=["Maya: Tom, can you fix the login bug by Friday?\nTom: Sure, will do."],
    )
    attendees: list[Name] = Field(default=[], max_length=200, description="People who did not speak")

    def meeting(self) -> NewMeeting:
        return NewMeeting(self.title, self.meeting_date, self.transcript, self.attendees)


class ItemOut(BaseModel):
    id: UUID
    kind: Kind
    text: str
    quote: str = Field(description="The speaker's own words")
    line: int
    owner: str | None
    due: date | None
    due_phrase: str
    status: ItemStatus
    notes: list[str] = Field(description="What a person should check")
    source: str = Field(description="rules, ai or ai+rules")
    revision: int = Field(description="Send this back with a change")
    edited_by: str | None

    @classmethod
    def of(cls, saved: SavedItem) -> ItemOut:
        return cls(**{**vars(saved.item), **vars(saved)})


class MeetingInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    meeting_date: date
    status: Status
    open_actions: int
    created_by: str
    created_at: datetime


class MeetingOut(MeetingInfoOut):
    transcript: str
    participants: list[str]
    error: str | None = Field(description="Why the transcript could not be read")
    ai_status: AIStatus
    ai_error: str | None
    rejected: list[str] = Field(description="AI findings that failed the checks")
    items: list[ItemOut]

    @classmethod
    def of(cls, meeting: Meeting) -> MeetingOut:
        return cls(**{**vars(meeting), "items": [ItemOut.of(i) for i in meeting.items]})


class ItemChangeIn(BaseModel):
    text: Line = Field(min_length=1, max_length=MAX_TEXT)
    owner: Name | None
    due: Day | None
    status: ItemStatus
    revision: int = Field(ge=0, le=2**31 - 1, description="The revision you saw. A newer one gives a conflict")

    def change(self) -> ItemChange:
        return ItemChange(self.text, self.owner, self.due, self.status)
