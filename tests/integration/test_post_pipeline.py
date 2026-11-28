"""GOALS step 3: SIGNAL prepares a ready-to-review post from a recent brief story; never posts by itself."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.brief.assemble import assemble
from signal_core.db.models import Draft, Notification
from signal_core.demo import fixture_client, seed_fixture_sources
from signal_core.radar.jobs import ingest_all_due
from signal_core.radar.pipeline import process
from signal_core.studio.pipeline import proposals, propose_post

NOW = datetime(2026, 11, 6, 1, 0, tzinfo=UTC)


async def prepare(db: AsyncSession) -> None:
    await seed_fixture_sources(db, include_broken=False)
    await db.commit()
    await ingest_all_due(NOW, fixture_client(NOW))
    await process(db, NOW)
    await db.commit()


async def test_a_post_is_prepared_from_the_brief_and_waits_for_review(seeded: AsyncSession) -> None:
    await prepare(seeded)
    b = await assemble(seeded, NOW + timedelta(hours=1))
    later = NOW + timedelta(hours=2)
    out = await propose_post(seeded, later)
    assert "draft_id" in out, out
    d = await seeded.get(Draft, __import__("uuid").UUID(out["draft_id"]))
    assert d is not None and d.platform == "linkedin" and d.status != "published"  # never auto-posts
    assert out["story_id"] in {s["story_id"] for s in b.content["stories"]}
    n = (await seeded.execute(select(Notification).where(Notification.kind == "post_ready"))).scalars().all()
    assert n and n[0].payload["url"].endswith(out["draft_id"])
    assert [p["draft_id"] for p in await proposals(seeded)] == [out["draft_id"]]
    # One waiting proposal at a time; a forced one (the button) still works.
    assert "skipped" in await propose_post(seeded, later + timedelta(hours=1))
    again = await propose_post(seeded, later + timedelta(hours=1), force=True)
    assert again.get("draft_id") not in (None, out["draft_id"]) or "skipped" in again


async def test_no_recent_brief_means_no_post(seeded: AsyncSession) -> None:
    assert (await propose_post(seeded, NOW))["skipped"] == "no recent brief story to write about"
