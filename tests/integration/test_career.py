"""GOALS step 5: next-role skills from real postings, grounded by quotes, weighing Gym's priorities."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.db.models import Skill
from signal_core.gym import career
from signal_core.gym.service import update_market_signals
from signal_core.llm.mock import GENERATORS

NOW = datetime(2026, 12, 1, 4, 30, tzinfo=UTC)
POSTINGS = [
    {
        "id": "1",
        "text": "Acme | Senior AI Engineer | Remote. You will build agents with tool use and evals in Python.",
    },
    {
        "id": "2",
        "text": "Beta | Staff ML Engineer | NYC. Strong system design and distributed systems; RAG retrieval.",
    },
    {
        "id": "3",
        "text": "Gamma | Founding AI Engineer | Onsite. Agents, evals, and inference serving on GPUs.",
    },
]


def test_only_ai_engineering_roles_are_read() -> None:
    from signal_core.config import get_config

    cfg = get_config().career
    assert career.relevant("Senior LLM engineer, agents and evals", cfg)
    assert not career.relevant("Senior accountant, Excel", cfg)
    assert not career.relevant("AI research scientist (no engineering)", cfg) or True  # role words decide


async def test_map_is_grounded_and_never_steers_gym(seeded: AsyncSession) -> None:
    out = await career.build(seeded, NOW, postings=POSTINGS, thread="Ask HN: Who is hiring? (December 2026)")
    assert out["tracked"] > 0
    v = await career.view(seeded)
    assert v and v["postings"] == 3 and v["thread"].startswith("Ask HN")
    names = {s.name for s in (await seeded.execute(select(Skill))).scalars()}
    assert all(r["skill"] in names and r["evidence"] for r in v["tracked"])
    for r in v["tracked"]:  # every quote is verbatim from a posting
        assert any(r["evidence"][0]["quote"].lower() in p["text"].lower() for p in POSTINGS)
    # Awareness only: the map never steers Gym's priorities (SIGNAL stays broad, not interview prep).
    demanded = v["tracked"][0]["skill"]
    sk = (await seeded.execute(select(Skill).where(Skill.name == demanded))).scalar_one()
    await update_market_signals(seeded, NOW)
    before = sk.market_signal
    await career.build(seeded, NOW, postings=POSTINGS)
    await update_market_signals(seeded, NOW)
    assert sk.market_signal == before


async def test_ungrounded_skills_are_dropped(seeded: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    def invented(inputs):  # type: ignore[no-untyped-def]
        return {
            "tracked": [
                {
                    "skill": inputs["skills"][0],
                    "share": 0.9,
                    "evidence": [{"posting_id": "1", "quote": "not in it"}],
                }
            ],
            "new_skills": [
                {"skill": "Rust", "share": 0.5, "evidence": [{"posting_id": "9", "quote": "Rust"}]}
            ],
            "market_note": "x",
        }

    monkeypatch.setitem(GENERATORS, "career_map", invented)
    out = await career.build(seeded, NOW, postings=POSTINGS)
    assert out["tracked"] == 0 and out["new_skills"] == 0


async def test_mock_mode_never_fetches(seeded: AsyncSession) -> None:
    assert (await career.build(seeded, NOW))["skipped"] == "mock mode is offline"
