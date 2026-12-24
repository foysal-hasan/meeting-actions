"""Connects the meeting product's parts and hands them to the service."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.ai_reading import AI_JOB, PRODUCT, AIReading
from .application.meetings import READ_JOB, Meetings
from .infrastructure.store import PostgresMeetingUnits

DATA = Path(__file__).parent / "data"


def create(services: Services) -> ProductModule:
    units = PostgresMeetingUnits(services.database)
    meetings, ai = Meetings(units), AIReading(units, services.model)

    async def read(job: Job) -> None:
        await meetings.read(*_target(job))

    async def read_failed(job: Job) -> None:
        await meetings.give_up(*_target(job))

    async def read_with_ai(job: Job) -> None:
        await ai.read(*_target(job), job.payload["run"])

    async def ai_failed(job: Job) -> None:
        await ai.give_up(*_target(job), job.payload["run"])

    return ProductModule(
        slug=PRODUCT,
        name="Meeting actions",
        summary="Turn a meeting transcript into actions with an owner, a date and the exact quote.",
        router=build_router(meetings, ai, (DATA / "launch-sync.txt").read_text(encoding="utf-8")),
        jobs={READ_JOB: read, AI_JOB: read_with_ai},
        failed_jobs={READ_JOB: read_failed, AI_JOB: ai_failed},
    )


def _target(job: Job) -> tuple[UUID, UUID]:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id, UUID(job.payload["meeting_id"])
