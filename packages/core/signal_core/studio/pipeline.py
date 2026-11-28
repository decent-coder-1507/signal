"""Publishing pipeline (GOALS step 3): twice a week SIGNAL prepares a ready-to-review post on its own.

The manual Studio path is ~8 steps (story → angles → pick → platforms → questions → write → edit → publish) and
produced 0 posts. Here the worker does everything up to the edit: it picks a recent brief story worth writing about,
generates angles, picks the one that needs nothing from you (or the least), and writes the LinkedIn draft with the
usual fact-check, safety and grader passes. You get a notification and spend ~3 minutes: read, edit, approve, post.
Never auto-posts (rule 7). Never invents personal experience: angles use only your raw-material bank, and an angle
that needs a personal detail keeps its one question for you.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.db.models import ContentIdea, Draft, Story
from signal_core.llm.provider import BudgetExceeded, LLMError
from signal_core.logging import get_logger
from signal_core.studio.service import create_angles, start_drafts

log = get_logger("studio.pipeline")

RECENT_DAYS = 4  # stories shown in a brief this recently are post candidates
COOLDOWN_DAYS = 3  # one waiting proposal at a time; a new one only after this or once it's published
CANDIDATES = 3  # stories tried before giving up (each costs one angles call)
PLATFORM = "linkedin"
RISK = {"low": 0, "medium": 1, "high": 2}


def _potential(s: Story) -> float:
    judge = (s.scores or {}).get("judge") or {}
    return float(s.final_score) * (0.5 + float(judge.get("content_potential", 0.4)))


async def waiting_proposal(session: AsyncSession, now: datetime) -> Draft | None:
    rows = (
        await session.execute(
            select(Draft)
            .where(Draft.status != "published", Draft.created_at >= now - timedelta(days=COOLDOWN_DAYS))
            .order_by(desc(Draft.created_at))
        )
    ).scalars()
    return next((d for d in rows if (d.ready_override or {}).get("_proposal")), None)


async def candidates(session: AsyncSession, now: datetime) -> list[Story]:
    used = set(
        (
            await session.execute(
                select(ContentIdea.seed_id).where(
                    ContentIdea.seed_type == "story", ContentIdea.seed_id.is_not(None)
                )
            )
        ).scalars()
    )
    rows = (
        await session.execute(
            select(Story).where(
                Story.status == "active",
                Story.last_shown_at.is_not(None),
                Story.last_shown_at >= now - timedelta(days=RECENT_DAYS),
                Story.ring != "wide",
            )
        )
    ).scalars()
    return sorted((s for s in rows if s.id not in used), key=_potential, reverse=True)[:CANDIDATES]


async def propose_post(session: AsyncSession, now: datetime, force: bool = False) -> dict[str, Any]:
    """Prepare one post for review. Returns what it did (or why it didn't)."""
    from signal_core.notify.dispatcher import dispatch

    if not force and (w := await waiting_proposal(session, now)) is not None:
        return {"skipped": "a proposed post is already waiting", "draft_id": str(w.id)}
    pool = await candidates(session, now)
    if not pool:
        return {"skipped": "no recent brief story to write about"}
    for story in pool:
        try:
            ideas = await create_angles(session, "story", story.id)
        except (LLMError, BudgetExceeded) as e:
            return {"skipped": f"angles unavailable: {e}"[:200]}
        if not ideas:
            continue  # every angle repeated something said recently; try the next story
        idea = sorted(ideas, key=lambda i: (len(i.needs_input or []), RISK.get(i.risk or "low", 1)))[0]
        try:
            [draft] = await start_drafts(session, idea.id, [PLATFORM])
        except (LLMError, BudgetExceeded) as e:
            return {"skipped": f"writing unavailable: {e}"[:200]}
        draft.ready_override = {**(draft.ready_override or {}), "_proposal": now.isoformat()}
        await session.flush()
        question = bool(draft.pending_questions)
        await dispatch(
            session,
            "app",
            "post_ready",
            {
                "title": "Your post needs one answer" if question else "Your post is ready to review",
                "body": idea.thesis,
                "url": f"/studio/drafts/{draft.id}",
            },
            now,
        )
        log.info("post_proposed", draft=str(draft.id), story=str(story.id), question=question)
        return {
            "draft_id": str(draft.id),
            "story_id": str(story.id),
            "thesis": idea.thesis,
            "needs_answer": question,
        }
    return {"skipped": "no fresh angle on recent stories"}


async def proposals(session: AsyncSession, limit: int = 3) -> list[dict[str, Any]]:
    """Recent proposed posts that aren't published yet, newest first (for Today)."""
    rows = (
        await session.execute(
            select(Draft).where(Draft.status != "published").order_by(desc(Draft.created_at))
        )
    ).scalars()
    out = []
    for d in rows:
        if not (d.ready_override or {}).get("_proposal"):
            continue
        idea = await session.get(ContentIdea, d.content_idea_id) if d.content_idea_id else None
        out.append(
            {
                "draft_id": str(d.id),
                "platform": d.platform,
                "status": d.status,
                "thesis": idea.thesis if idea else "",
                "needs_answer": bool(d.pending_questions),
                "proposed_at": (d.ready_override or {}).get("_proposal"),
            }
        )
        if len(out) == limit:
            break
    return out
