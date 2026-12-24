import asyncio
from typing import Any

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.domain.plans import PLANS
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from tests.conftest import World

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/meeting-actions"
TEXT = "Maya: Tom, can you fix the login bug by Friday?\nTom: Sure, will do.\nMaya: Leave the printer with me."
BODY = {"title": "Sync", "meeting_date": "2026-06-09", "transcript": TEXT}
FOUND = {"items": [
    {"kind": "action", "text": "Sort out the printer", "owner": "Maya", "due_phrase": None, "line": 3,
     "quote": "Leave the printer with me"},
    {"kind": "action", "text": "Fix the login bug", "owner": "Tom", "due_phrase": "Friday", "line": 1,
     "quote": "fix the login bug by Friday"},
    {"kind": "action", "text": "Buy a car", "owner": None, "due_phrase": None, "line": 3, "quote": "buy a new car"},
]}


async def add(world: World, client: httpx.AsyncClient, **changes: Any) -> dict[str, Any]:
    response = await client.post(f"{BASE}/meetings", json=BODY | changes)
    assert response.status_code == 202 and response.json()["status"] == "working", response.text
    await world.work()
    return (await client.get(f"{BASE}/meetings/{response.json()['id']}")).json()


def change(item: dict[str, Any], **values: Any) -> dict[str, Any]:
    return {k: item[k] for k in ("text", "owner", "due", "status", "revision")} | values


async def test_from_transcript_to_finished_action(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    meeting = await add(world, client)
    [item] = meeting["items"]
    assert (meeting["status"], meeting["participants"], meeting["open_actions"]) == ("ready", ["Maya", "Tom"], 1)
    assert (item["owner"], item["due"], item["status"]) == ("Tom", "2026-06-12", "confirmed")
    url = f"{BASE}/items/{item['id']}"
    moved = (await client.put(url, json=change(item, due="2026-06-15"))).json()
    assert (moved["revision"], moved["edited_by"], moved["due_phrase"]) == (1, "sam@example.com", "")
    assert (await client.put(url, json=change(moved, status="done"))).status_code == 200
    listed = (await client.get(f"{BASE}/meetings")).json()
    assert listed[0]["title"] == "Sync" and listed[0]["open_actions"] == 0
    one = f"{BASE}/meetings/{meeting['id']}"
    assert (await client.delete(one)).status_code == 204
    assert (await client.get(one)).status_code == (await client.delete(one)).status_code == 404


async def test_the_sample_and_its_exports(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    made = await client.post(f"{BASE}/meetings/sample")
    url = f"{BASE}/meetings/{made.json()['id']}"
    assert (await client.get(f"{url}/report.md")).status_code == 409
    await world.work()
    calendar = await client.get(f"{url}/calendar.ics")
    assert calendar.headers["content-type"].startswith("text/calendar") and calendar.text.count("BEGIN:VEVENT") == 4
    assert "attachment" in calendar.headers["content-disposition"]
    assert "Tom Alvarez" in (await client.get(f"{url}/report.md")).text
    assert len((await client.get(f"{url}/actions.csv")).text.splitlines()) == 9


async def test_ai_adds_checked_findings_and_keeps_what_people_changed(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    meeting = await add(world, client)
    item, url = meeting["items"][0], f"{BASE}/meetings/{meeting['id']}"
    world.model.answers = [FOUND, FOUND]
    assert (await client.post(f"{url}/ai")).json()["ai_status"] == "working"
    assert (await client.post(f"{url}/ai")).status_code == 409
    await world.work()
    after = (await client.get(url)).json()
    assert [(i["text"], i["source"]) for i in after["items"]] == [
        ("Fix the login bug", "ai+rules"), ("Sort out the printer", "ai")]
    assert after["ai_status"] == "ready" and "Buy a car" in after["rejected"][0]
    assert (await client.put(f"{BASE}/items/{item['id']}", json=change(item))).status_code == 404
    item = after["items"][0]
    await client.put(f"{BASE}/items/{item['id']}", json=change(item, text="Fix the bug", owner="Jo"))
    await client.post(f"{url}/ai")
    await world.work()
    again = (await client.get(url)).json()
    assert [(i["text"], i["owner"]) for i in again["items"]] == [
        ("Fix the bug", "Jo"), ("Sort out the printer", "Maya")]


async def test_without_ai_the_rules_still_work(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    meeting = await add(world, client)
    url = f"{BASE}/meetings/{meeting['id']}"
    for answers, reason in (([], "not switched on"), ([Unavailable("The AI service is busy.")], "busy")):
        world.model.answers = list(answers)
        await client.post(f"{url}/ai")
        await world.work()
        after = (await client.get(url)).json()
        assert after["ai_status"] == "failed" and reason in after["ai_error"]
        assert after["items"] == meeting["items"]


async def test_only_one_change_wins(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    [item] = (await add(world, client))["items"]
    url = f"{BASE}/items/{item['id']}"
    answers = await asyncio.gather(*(client.put(url, json=change(item, owner=f"P{i}")) for i in range(4)))
    assert sorted(r.status_code for r in answers) == [200, 409, 409, 409]


async def test_bad_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    for bad in (
        {"meeting_date": "soon"}, {"meeting_date": "1999-01-01"}, {"transcript": " \n "}, {"transcript": "a\x00"},
        {"transcript": "x" * 500_001}, {"title": " "}, {"attendees": ["x"] * 201}, {"attendees": ["x" * 101]},
    ):
        assert (await client.post(f"{BASE}/meetings", json=BODY | bad)).status_code == 422, str(bad)[:60]
    empty = await add(world, client, transcript="WEBVTT\n\n00:01.000 --> 00:02.000\n")
    assert empty["status"] == "failed" and "no speech" in empty["error"]
    assert (await client.post(f"{BASE}/meetings/{empty['id']}/ai")).status_code == 409
    long = await add(world, client, transcript="Ana: Hello there.\n" * 12_000)
    assert (await client.post(f"{BASE}/meetings/{long['id']}/ai")).status_code == 422
    [item] = (await add(world, client))["items"]
    for wrong in ({"text": " "}, {"due": "9999-12-31"}, {"status": "nope"}, {"owner": ""}):
        assert (await client.put(f"{BASE}/items/{item['id']}", json=change(item, **wrong))).status_code == 422
    assert world.model.prompts == []


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com", "A"), await world.sign_up("bob@example.com", "B")
    meeting = await add(world, ann)
    url, item = f"{BASE}/meetings/{meeting['id']}", meeting["items"][0]
    attempts = [
        bob.get(url), bob.delete(url), bob.post(f"{url}/ai"), bob.get(f"{url}/calendar.ics"),
        bob.get(f"{url}/report.md"), bob.get(f"{url}/actions.csv"),
        bob.put(f"{BASE}/items/{item['id']}", json=change(item)),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(f"{BASE}/meetings")).json() == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    await add(world, await world.sign_up("sam@example.com"))
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    for org_id, expected in ((None, 0), (org, 1)):
        async with world.services.database.transaction(org_id) as db:
            for table in ("meetings", "items"):
                row = await (await db.execute(f"SELECT count(*) AS n FROM meeting_actions_{table}")).fetchone()
                assert row["n"] == expected, table


async def test_paging_and_plan_limit(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    monkeypatch.setitem(PLANS, "free", PLANS["free"].__class__(**{**vars(PLANS["free"]), "storage_items": 3}))
    answers = await asyncio.gather(*(client.post(f"{BASE}/meetings", json=BODY) for _ in range(5)))
    assert sorted(r.status_code for r in answers) == [202, 202, 202, 402, 402]
    first = (await client.get(f"{BASE}/meetings?limit=2")).json()
    rest = (await client.get(f"{BASE}/meetings?limit=2&before={first[-1]['id']}")).json()
    assert len({m["id"] for m in first + rest}) == 3 and len(rest) == 1


async def test_a_failing_job_is_reported_and_a_stale_one_changes_nothing(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    meeting = await add(world, client)
    url = f"{BASE}/meetings/{meeting['id']}"
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    await client.post(f"{url}/ai")
    for _ in range(MAX_ATTEMPTS):
        assert await world.worker.run_one()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    after = (await client.get(url)).json()
    assert after["ai_status"] == "failed" and "app failed" in after["ai_error"]
    world.model.answers = [FOUND]
    async with world.services.database.transaction() as db:
        await db.execute("UPDATE jobs SET failed_at = NULL, run_at = now(), attempts = 0")
    await world.work()
    assert (await client.get(url)).json() == after and len(world.model.prompts) == MAX_ATTEMPTS
