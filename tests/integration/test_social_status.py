"""ADR-032: the web button reads the collector's last pass and the social sources to fetch."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy.ext.asyncio import AsyncSession

from signal_api.main import create_app
from signal_core.settings import get_settings

EMAIL, PW = "owner@test.local", "correct horse battery"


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


async def test_social_status_lists_sources_and_last_pass(
    client: httpx.AsyncClient, seeded: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    r = (await client.get("/social/status")).json()
    names = sorted(s["name"] for s in r["sources"])
    assert r["last"] is None and names == [
        "Instagram (your saved posts & creators)",
        "X (your timeline & bookmarks)",
    ]
    d = tmp_path / "inbox" / "social"
    d.mkdir(parents=True)
    (d / "status.json").write_text(json.dumps({"at": "2026-11-28T01:00:00+00:00", "results": []}))
    assert (await client.get("/social/status")).json()["last"]["at"] == "2026-11-28T01:00:00+00:00"
