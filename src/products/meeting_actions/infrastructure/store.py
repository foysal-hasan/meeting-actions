"""Meetings in Postgres. Every query names `org_id`, and row-level security enforces it again."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.meeting_actions.application.ports import AIStatus, ItemChange, Meeting, MeetingInfo, NewMeeting, Status
from products.meeting_actions.domain.items import Item, ItemStatus, Kind, SavedItem, same_finding

INFO = """id, title, meeting_date, status, created_by, created_at,
    (SELECT count(*) FROM meeting_actions_items i WHERE i.org_id = %(org)s AND i.meeting_id = m.id
       AND i.kind = 'action' AND i.status IN ('open', 'confirmed')) AS open_actions"""
DETAILS = "transcript, attendees, participants, error, ai_status, ai_run, ai_error, rejected"
ITEM = "id, kind, text, quote, line, owner, due, due_phrase, status, notes, source, revision, edited_by"


class PostgresMeetings(OrganizationStore):
    # Meetings

    async def lock_meetings(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('meeting_actions:' || %(org)s::text, 0))")

    async def count(self) -> int:
        row = await self._one("SELECT count(*) AS n FROM meeting_actions_meetings WHERE org_id = %(org)s")
        return row["n"] if row else 0

    async def add(self, meeting: NewMeeting, actor: str) -> UUID:
        row = await self._one(
            """INSERT INTO meeting_actions_meetings (org_id, title, meeting_date, transcript, attendees, created_by)
               VALUES (%(org)s, %(title)s, %(day)s, %(transcript)s, %(attendees)s, %(actor)s) RETURNING id""",
            title=meeting.title, day=meeting.meeting_date, transcript=meeting.transcript,
            attendees=list(meeting.attendees), actor=actor,
        )
        assert row is not None  # noqa: S101
        return row["id"]

    async def meetings(self, before: UUID | None, limit: int) -> list[MeetingInfo]:
        rows = await self._all(
            f"""SELECT {INFO} FROM meeting_actions_meetings m WHERE org_id = %(org)s
                AND (%(before)s::uuid IS NULL OR id < %(before)s) ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [MeetingInfo(**_with_status(r)) for r in rows]

    async def meeting(self, meeting_id: UUID) -> Meeting | None:
        row = await self._one(
            f"SELECT {INFO}, {DETAILS} FROM meeting_actions_meetings m WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=meeting_id,
        )
        if row is None:
            return None
        items = await self._items(meeting_id)
        values: Row = _with_status(row) | {"ai_status": AIStatus(row["ai_status"]), "items": items}
        return Meeting(**values)

    async def delete(self, meeting_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM meeting_actions_meetings WHERE org_id = %(org)s AND id = %(id)s", id=meeting_id
        )

    async def finish(self, meeting_id: UUID, participants: Sequence[str], items: Sequence[Item]) -> bool:
        if not await self._changed(
            """UPDATE meeting_actions_meetings SET status = 'ready', participants = %(people)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=meeting_id, people=list(participants),
        ):
            return False
        await self._add_items(meeting_id, items)
        return True

    async def fail(self, meeting_id: UUID, error: str) -> bool:
        return await self._changed(
            """UPDATE meeting_actions_meetings SET status = 'failed', error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=meeting_id, error=error,
        )

    # Items

    async def _items(self, meeting_id: UUID, *, lock: bool = False) -> list[SavedItem]:
        rows = await self._all(
            f"""SELECT {ITEM} FROM meeting_actions_items WHERE org_id = %(org)s AND meeting_id = %(meeting)s
                ORDER BY line, id{" FOR UPDATE" if lock else ""}""",  # noqa: S608
            meeting=meeting_id,
        )
        return [_saved(r) for r in rows]

    async def _add_items(self, meeting_id: UUID, items: Sequence[Item]) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                """INSERT INTO meeting_actions_items
                     (org_id, meeting_id, kind, text, quote, line, owner, due, due_phrase, status, notes, source)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [
                    (
                        self._org, meeting_id, i.kind.value, i.text, i.quote, i.line, i.owner, i.due, i.due_phrase,
                        i.status.value, i.notes, i.source,
                    )
                    for i in items
                ],
            )

    async def item(self, item_id: UUID) -> SavedItem | None:
        row = await self._one(
            f"SELECT {ITEM} FROM meeting_actions_items WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=item_id,
        )
        return _saved(row) if row else None

    async def change_item(self, item_id: UUID, revision: int, change: ItemChange, actor: str) -> bool:
        # Someone who corrects an item has read its notes. The spoken deadline no longer fits another date.
        return await self._changed(
            """UPDATE meeting_actions_items SET text = %(text)s, owner = %(owner)s, due = %(due)s,
                   notes = CASE WHEN (text, owner, due) IS DISTINCT FROM (%(text)s, %(owner)s, %(due)s::date)
                                THEN '{}' ELSE notes END,
                   due_phrase = CASE WHEN due IS DISTINCT FROM %(due)s::date THEN '' ELSE due_phrase END,
                   status = %(status)s, revision = revision + 1, edited_by = %(actor)s
               WHERE org_id = %(org)s AND id = %(id)s AND revision = %(revision)s""",
            id=item_id, revision=revision, text=change.text, owner=change.owner, due=change.due,
            status=change.status.value, actor=actor,
        )

    # AI

    async def start_ai(self, meeting_id: UUID) -> int | None:
        row = await self._one(
            """UPDATE meeting_actions_meetings SET ai_status = 'working', ai_run = ai_run + 1, ai_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'ready' AND ai_status <> 'working'
               RETURNING ai_run""",
            id=meeting_id,
        )
        return row["ai_run"] if row else None

    async def finish_ai(self, meeting_id: UUID, run: int, items: Sequence[Item], rejected: Sequence[str]) -> bool:
        if not await self._changed(
            """UPDATE meeting_actions_meetings SET ai_status = 'ready', rejected = %(rejected)s
               WHERE org_id = %(org)s AND id = %(id)s AND ai_run = %(run)s AND ai_status = 'working'""",
            id=meeting_id, run=run, rejected=list(rejected),
        ):
            return False
        edited = [saved.item for saved in await self._items(meeting_id, lock=True) if saved.revision]
        await self._changed(
            """DELETE FROM meeting_actions_items
               WHERE org_id = %(org)s AND meeting_id = %(meeting)s AND revision = 0""",
            meeting=meeting_id,
        )
        await self._add_items(meeting_id, [i for i in items if not any(same_finding(i, e) for e in edited)])
        return True

    async def fail_ai(self, meeting_id: UUID, run: int, error: str) -> bool:
        return await self._changed(
            """UPDATE meeting_actions_meetings SET ai_status = 'failed', ai_error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND ai_run = %(run)s AND ai_status = 'working'""",
            id=meeting_id, run=run, error=error,
        )


def _with_status(row: Row) -> Row:
    return row | {"status": Status(row["status"])}


def _saved(row: Row) -> SavedItem:
    item = Item(
        Kind(row["kind"]), row["text"], row["quote"], row["line"], row["owner"], row["due"], row["due_phrase"],
        ItemStatus(row["status"]), row["notes"], row["source"],
    )
    return SavedItem(row["id"], item, row["revision"], row["edited_by"])


@dataclass(frozen=True)
class MeetingSession:
    store: PostgresMeetings
    jobs: PostgresJobs


class PostgresMeetingUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[MeetingSession]:
        async with self._database.transaction(org_id) as connection:
            yield MeetingSession(PostgresMeetings(connection, org_id), PostgresJobs(connection))
