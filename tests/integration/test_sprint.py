"""GOALS step 4: POC sprints - proposed, one click to start, brief in the background, ship = repo link + post."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_api.main import create_app
from signal_core.db.models import BuildBrief, Draft, Idea
from signal_core.lab import sprint

EMAIL, PW = "owner@test.local", "correct horse battery"


def _idea(title: str, score: float, days: object = 7, kind: str = "poc") -> Idea:
    return Idea(
        type=kind,
        title=title,
        one_liner=f"{title} in one line",
        problem="Agents misuse tools.",
        solution="A gateway that checks each call.",
        mvp_scope=["Token issuer", "Policy check", "Audit log"],
        effort={"days": days},
        lab_score=score,
        status="spark",
    )


@pytest.fixture
async def client(seeded: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    from signal_api.routers.auth import _attempts

    _attempts.clear()
    app = create_app()
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c,
    ):
        r = await c.post("/auth/login", json={"email": EMAIL, "password": PW})
        c.headers["x-csrf-token"] = r.json()["csrf"]
        yield c


async def test_a_sprint_from_proposal_to_ship(client: httpx.AsyncClient, seeded: AsyncSession) -> None:
    big = _idea("Huge platform", 9.0, days=40)  # too big for two weeks: never proposed
    best, other = (
        _idea("Intent-Gate", 7.1, days="5 to 7"),
        _idea("Scope-Guard", 7.0, days=3, kind="weekend_build"),
    )
    seeded.add_all([big, best, other])
    await seeded.commit()

    s = (await client.get("/lab/sprint")).json()
    assert s["state"] == "proposed" and s["idea"]["title"] == "Intent-Gate"
    s = (await client.post("/lab/sprint/skip", json={"idea_id": s["idea"]["id"]})).json()
    assert s["idea"]["title"] == "Scope-Guard"  # passed over -> the next one
    s = (await client.post("/lab/sprint/start", json={"idea_id": str(best.id)})).json()
    assert s["state"] == "active" and s["day"] == 1 and s["days"] == 14 and s["next_step"] == "Token issuer"
    assert (await seeded.execute(select(BuildBrief).where(BuildBrief.idea_id == best.id))).scalars().first()
    assert (
        await client.post("/lab/sprint/start", json={"idea_id": str(other.id)})
    ).status_code == 422  # one at a time
    s = (await client.post("/lab/sprint/log", json={"text": "Token issuer works with sub-agents"})).json()
    assert s["next_step"] == "Policy check" and s["last_log"].startswith("Token issuer")
    assert (await client.post("/lab/sprint/ship", json={"text": "not a link"})).status_code == 422
    s = (await client.post("/lab/sprint/ship", json={"text": "https://github.com/me/intent-gate"})).json()
    assert s["state"] == "proposed"  # shipped; the next idea is offered
    await seeded.refresh(best)
    assert best.status == "shipped" and best.repo_url == "https://github.com/me/intent-gate"
    drafts = (await seeded.execute(select(Draft))).scalars().all()
    assert any(
        (d.ready_override or {}).get("_shipped") == str(best.id) for d in drafts
    )  # the ship post waits


async def test_overdue_sprint_can_extend_or_drop(seeded: AsyncSession) -> None:
    i = _idea("Blind-Eval", 7.0)
    seeded.add(i)
    await seeded.flush()
    t0 = datetime.now(UTC) - timedelta(days=15)
    await sprint.start(seeded, i.id, t0)
    st = await sprint.state(seeded, datetime.now(UTC))
    assert st["state"] == "overdue"
    await sprint.extend(seeded, datetime.now(UTC))
    assert (await sprint.state(seeded, datetime.now(UTC)))["state"] == "active"
    with pytest.raises(ValueError):
        await sprint.drop(seeded, " ", datetime.now(UTC))
    await sprint.drop(seeded, "the eval set was too small to mean anything", datetime.now(UTC))
    assert i.status == "killed" and i.kill_reason
