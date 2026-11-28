"""GOALS step 2: cards from what you read - grounded, one per story, reviews move skill levels."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.brief.assemble import assemble
from signal_core.db.models import Card, Skill
from signal_core.demo import fixture_client, seed_fixture_sources
from signal_core.gym import service as gym
from signal_core.llm.mock import GENERATORS
from signal_core.radar.jobs import ingest_all_due
from signal_core.radar.pipeline import process

NOW = datetime(2026, 11, 6, 1, 0, tzinfo=UTC)


async def prepare(db: AsyncSession) -> None:
    await seed_fixture_sources(db, include_broken=False)
    await db.commit()
    await ingest_all_due(NOW, fixture_client(NOW))
    await process(db, NOW)
    await db.commit()


async def test_brief_stories_become_grounded_cards_once(seeded: AsyncSession) -> None:
    await prepare(seeded)
    b = await assemble(seeded, NOW + timedelta(hours=1))
    cards = await gym.brief_cards(seeded, b)
    story_ids = {s["story_id"] for s in b.content["stories"]}
    assert cards and all(c.source_type == "story" and str(c.source_id) in story_ids for c in cards)
    assert len({c.source_id for c in cards}) == len(cards)  # at most one card per story
    assert await gym.brief_cards(seeded, b) == []  # rebuilding never duplicates


async def test_an_ungrounded_card_is_dropped(seeded: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    await prepare(seeded)
    b = await assemble(seeded, NOW + timedelta(hours=1))
    sid = b.content["stories"][0]["story_id"]

    def invented(inputs):  # type: ignore[no-untyped-def]
        return {
            "cards": [{"story_id": sid, "front": "Q?", "back": "A", "quote_span": "words that are not there"}]
        }

    monkeypatch.setitem(GENERATORS, "story_cards", invented)
    assert await gym.brief_cards(seeded, b) == []


async def test_repeat_recall_moves_the_skill(seeded: AsyncSession) -> None:
    sk = (await seeded.execute(select(Skill).limit(1))).scalar_one()
    before = sk.current_level
    c = Card(skill_id=sk.id, front="f", back="b", fsrs_state={}, due_at=datetime.now(UTC))
    seeded.add(c)
    await seeded.flush()
    now = datetime.now(UTC)
    await gym.review_card(seeded, c, 3, now)  # first sighting: no change
    assert sk.current_level == before
    await gym.review_card(seeded, c, 3, now + timedelta(days=3))  # remembered again: +0.05
    assert sk.current_level == round(min(5.0, before + gym.RECALL_STEP), 2)
    await gym.review_card(seeded, c, 1, now + timedelta(days=9))  # forgotten: -0.05
    assert sk.current_level == round(min(5.0, before + gym.RECALL_STEP) - gym.RECALL_STEP, 2)
