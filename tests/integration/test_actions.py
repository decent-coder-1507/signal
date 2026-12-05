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
    assert (
        set(listed) == {"feeds", "newsletters", "x", "brief", "all", "post"}
        and listed["feeds"]["last"] is None
    )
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


async def test_running_state_lives_on_the_server(client: httpx.AsyncClient, seeded: AsyncSession) -> None:
    # A page reload must still see a Refresh in progress: the marker is committed before the job is queued.
    from signal_core.routines.engine import running_since, set_running

    r = (await seeded.execute(select(Routine).where(Routine.name == "action_all"))).scalar_one()
    await set_running(str(r.id), True)
    a = {x["action"]: x for x in (await client.get("/actions")).json()}["all"]
    assert a["running"] and a["running_since"]
    assert (await client.post("/actions/all", json={"wait_for_x": False})).json()[
        "running"
    ] is True  # no 2nd run
    await set_running(str(r.id), False)
    from datetime import UTC, datetime

    assert await running_since(seeded, str(r.id), datetime.now(UTC)) is None


async def test_the_server_waits_for_the_x_pass_the_page_launched(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from datetime import UTC, datetime, timedelta

    from signal_core.radar import jobs
    from signal_core.settings import get_settings

    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    monkeypatch.setattr(jobs, "X_START_WAIT_S", 0.3)
    monkeypatch.setattr(jobs, "X_POLL_S", 0.05)
    d = tmp_path / "inbox" / "social"  # type: ignore[operator]
    d.mkdir(parents=True)
    now = datetime.now(UTC)
    assert (await jobs.wait_for_x(now)).startswith(
        "not started"
    )  # nothing launched (cooldown / prompt refused)
    old = {"started": (now - timedelta(hours=1)).isoformat(), "done": 9, "of": 9, "finished": True}
    (d / "progress.json").write_text(json.dumps(old))
    assert (await jobs.wait_for_x(now)).startswith("not started")  # an older pass is not this Refresh's
    (d / "progress.json").write_text(
        json.dumps({"started": now.isoformat(), "done": 9, "of": 9, "finished": True})
    )
    assert await jobs.wait_for_x(now) == "read 9/9"


async def test_a_refresh_during_a_scheduled_brief_joins_it(
    client: httpx.AsyncClient, seeded: AsyncSession
) -> None:
    """ADR-039: one fetch-and-brief run at a time; a click while the scheduled brief runs waits for it."""
    from signal_core.routines.engine import set_running

    daily = (await seeded.execute(select(Routine).where(Routine.name == "daily_brief"))).scalar_one()
    await set_running(str(daily.id), True)
    try:
        r = (await client.post("/actions/all")).json()
        assert r["running"] and not r["queued"] and r["joined"] == "daily_brief"
        listed = {a["action"]: a for a in (await client.get("/actions")).json()}
        assert listed["all"]["running"] and listed["all"]["joined"] == "daily_brief"
    finally:
        await set_running(str(daily.id), False)
    listed = {a["action"]: a for a in (await client.get("/actions")).json()}
    assert not listed["all"]["running"] and listed["all"]["joined"] is None
