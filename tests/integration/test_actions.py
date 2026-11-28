"""Action buttons: fetch a source group or build the brief on demand; no 30-minute polling."""

from collections.abc import AsyncIterator

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_api.main import create_app
from signal_core.db.models import Routine, Run
from signal_core.demo import seed_fixture_sources
from signal_core.radar.ingest import source_group

EMAIL, PW = "owner@test.local", "correct horse battery"


@pytest.fixture
async def client(seeded: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    from signal_api.routers.auth import _attempts

    _attempts.clear()
    await seed_fixture_sources(seeded, include_broken=False)
    await seeded.commit()
    app = create_app()
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c,
    ):
        r = await c.post("/auth/login", json={"email": EMAIL, "password": PW})
        c.headers["x-csrf-token"] = r.json()["csrf"]
        yield c


def test_source_groups() -> None:
    assert source_group("email_in") == "newsletters" and source_group("social_inbox") == "x"
    assert source_group("rss") == source_group("hn") == source_group("arxiv") == "feeds"


async def test_polling_is_off_and_actions_are_never_scheduled(seeded: AsyncSession) -> None:
    rows = {r.name: r for r in (await seeded.execute(select(Routine))).scalars()}
    assert rows["continuous_ingest"].enabled is False
    assert all(not r.enabled for n, r in rows.items() if n.startswith("action_"))
    assert rows["daily_brief"].steps[0] == "ingest_group"  # the morning brief fetches before it scores


async def test_refresh_feeds_runs_and_records(client: httpx.AsyncClient, seeded: AsyncSession) -> None:
    listed = {a["action"]: a for a in (await client.get("/actions")).json()}
    assert set(listed) == {"feeds", "newsletters", "x", "brief", "all", "post"} and listed["feeds"]["last"] is None
    r = await client.post("/actions/feeds")
    assert r.status_code == 202 and r.json()["queued"]
    last = {a["action"]: a for a in (await client.get("/actions")).json()}["feeds"]["last"]
    assert last["status"] == "ok" and last["outputs"]["ingest_group"]["new_items"] > 0
    assert (await client.post("/actions/teleport")).status_code == 404


async def test_a_running_action_is_not_started_twice(client: httpx.AsyncClient, seeded: AsyncSession) -> None:
    from datetime import UTC, datetime

    r = (await seeded.execute(select(Routine).where(Routine.name == "action_brief"))).scalar_one()
    seeded.add(Run(routine_id=r.id, name=r.name, status="running", started_at=datetime.now(UTC)))
    await seeded.commit()
    out = (await client.post("/actions/brief")).json()
    assert out["queued"] is False and out["running"] is True
