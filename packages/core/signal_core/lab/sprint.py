"""POC sprints (GOALS step 4): one idea at a time, two weeks, ending in a repo and a post.

No hassle: when nothing is running, SIGNAL proposes the best idea (no AI spent to propose); one click starts it and
the build brief (BRIEF.md + CLAUDE.md) is prepared in the background. During the sprint Today shows the day and the
next scope item, with an optional one-line log. Shipping = pasting the repo link; SIGNAL then drafts the
"what I built" post from the build log. Past day 14: ship what you have, +1 week, or drop with a reason.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.db.models import BuildBrief, BuildLog, Idea
from signal_core.db.session import session_scope
from signal_core.jobs import job
from signal_core.lab.service import add_log, generate_brief

SPRINT_DAYS = 14
EXTEND_DAYS = 7
SKIP_DAYS = 30  # an idea you passed over isn't proposed again for this long
SPRINTABLE = ("poc", "experiment", "weekend_build", "product", "oss_contribution", "teardown", "vanco")
MAX_EFFORT_DAYS = 12  # bigger ideas don't fit a two-week sprint


def _effort_days(idea: Idea) -> float:
    d = (idea.effort or {}).get("days")
    if isinstance(d, (int, float)):
        return float(d)
    if isinstance(d, str):
        nums = [
            float(x) for x in d.replace("-", " ").replace("to", " ").split() if x.replace(".", "").isdigit()
        ]
        return max(nums) if nums else 7.0
    return 7.0


def _skipped(idea: Idea, now: datetime) -> bool:
    at = (idea.scores or {}).get("_sprint_skipped_at")
    return isinstance(at, str) and datetime.fromisoformat(at) > now - timedelta(days=SKIP_DAYS)


async def active(session: AsyncSession) -> Idea | None:
    q = select(Idea).where(Idea.status == "building", Idea.sprint_started_at.is_not(None))
    return (await session.execute(q.order_by(desc(Idea.sprint_started_at)).limit(1))).scalar_one_or_none()


async def proposal(session: AsyncSession, now: datetime) -> Idea | None:
    rows = (
        await session.execute(
            select(Idea)
            .where(Idea.status.in_(["spark", "shortlisted", "validating"]), Idea.type.in_(SPRINTABLE))
            .order_by(desc(Idea.lab_score))
        )
    ).scalars()
    return next((i for i in rows if not _skipped(i, now) and _effort_days(i) <= MAX_EFFORT_DAYS), None)


def _idea_out(i: Idea) -> dict[str, Any]:
    return {
        "id": str(i.id),
        "title": i.title,
        "one_liner": i.one_liner,
        "type": i.type,
        "effort": i.effort,
        "mvp_scope": i.mvp_scope or [],
        "learning_skills": i.learning_skills or [],
        "repo_url": i.repo_url,
    }


async def state(session: AsyncSession, now: datetime) -> dict[str, Any]:
    """What Today shows: an active sprint (day N of M, next step), or the proposed next one, or nothing."""
    cur = await active(session)
    if cur is not None and cur.sprint_started_at and cur.sprint_ends_at:
        logs = list(
            (
                await session.execute(
                    select(BuildLog).where(BuildLog.idea_id == cur.id).order_by(desc(BuildLog.logged_at))
                )
            ).scalars()
        )
        brief = (
            await session.execute(
                select(BuildBrief)
                .where(BuildBrief.idea_id == cur.id)
                .order_by(desc(BuildBrief.version))
                .limit(1)
            )
        ).scalar_one_or_none()
        scope = [str(s) for s in (cur.mvp_scope or [])]
        done = len([lg for lg in logs if not lg.text.startswith("Sprint started")])
        total = max(1, (cur.sprint_ends_at - cur.sprint_started_at).days)
        day = min(total + 99, (now - cur.sprint_started_at).days + 1)
        return {
            "state": "overdue" if now > cur.sprint_ends_at else "active",
            "idea": _idea_out(cur),
            "day": day,
            "days": total,
            "next_step": scope[min(done, len(scope) - 1)] if scope else None,
            "last_log": logs[0].text if logs else None,
            "brief_ready": brief is not None,
        }
    nxt = await proposal(session, now)
    return {"state": "proposed", "idea": _idea_out(nxt)} if nxt else {"state": "none"}


async def _get(session: AsyncSession, idea_id: uuid.UUID) -> Idea:
    i = await session.get(Idea, idea_id)
    if i is None:
        raise LookupError("idea not found")
    return i


async def start(session: AsyncSession, idea_id: uuid.UUID, now: datetime) -> Idea:
    if (cur := await active(session)) is not None and cur.id != idea_id:
        raise ValueError(f"'{cur.title}' is still running: ship or drop it first (one sprint at a time)")
    i = await _get(session, idea_id)
    i.status, i.sprint_started_at, i.sprint_ends_at = "building", now, now + timedelta(days=SPRINT_DAYS)
    await add_log(session, i, "Sprint started", at=now)
    await session.flush()
    return i


async def skip(session: AsyncSession, idea_id: uuid.UUID, now: datetime) -> None:
    i = await _get(session, idea_id)
    i.scores = {**(i.scores or {}), "_sprint_skipped_at": now.isoformat()}
    await session.flush()


async def log(session: AsyncSession, text: str, now: datetime) -> None:
    cur = await active(session)
    if cur is None:
        raise LookupError("no sprint is running")
    if text.strip():
        await add_log(session, cur, text, at=now)


async def extend(session: AsyncSession, now: datetime) -> Idea:
    cur = await active(session)
    if cur is None or cur.sprint_ends_at is None:
        raise LookupError("no sprint is running")
    cur.sprint_ends_at = max(cur.sprint_ends_at, now) + timedelta(days=EXTEND_DAYS)
    await add_log(session, cur, f"Extended by {EXTEND_DAYS} days", at=now)
    return cur


async def ship(session: AsyncSession, repo_url: str, now: datetime) -> Idea:
    cur = await active(session)
    if cur is None:
        raise LookupError("no sprint is running")
    if not repo_url.startswith(("http://", "https://")):
        raise ValueError("paste the repo (or demo) link, starting with https://")
    cur.status, cur.shipped_at, cur.repo_url = "shipped", now, repo_url.strip()
    await add_log(session, cur, f"Shipped: {repo_url.strip()}", at=now)
    return cur


async def drop(session: AsyncSession, reason: str, now: datetime) -> Idea:
    cur = await active(session)
    if cur is None:
        raise LookupError("no sprint is running")
    if not reason.strip():
        raise ValueError("say in one line why you're dropping it (that's a learning too)")
    cur.status, cur.kill_reason = "killed", reason.strip()
    await add_log(session, cur, f"Dropped: {reason.strip()}", at=now)
    return cur


@job("sprint_brief")
async def sprint_brief_job(idea_id: str) -> dict[str, Any]:
    """Background: the build brief for a sprint that just started (one Sonnet call, ~1 min)."""
    async with session_scope() as s:
        bb = await generate_brief(s, await _get(s, uuid.UUID(idea_id)))
        return {"brief_id": str(bb.id), "files": sorted(bb.files)}


@job("ship_post")
async def ship_post_job(idea_id: str) -> dict[str, Any]:
    """Background: the "what I built" post from the build log, shown as Your next post (never auto-posted)."""
    from signal_core.notify.dispatcher import dispatch
    from signal_core.studio.service import create_angles, start_drafts

    async with session_scope() as s:
        ideas = await create_angles(s, "build_log", uuid.UUID(idea_id))
        if not ideas:
            return {"skipped": "no fresh angle"}
        idea = sorted(ideas, key=lambda i: len(i.needs_input or []))[0]
        [draft] = await start_drafts(s, idea.id, ["linkedin"])
        now = datetime.now(UTC)
        draft.ready_override = {
            **(draft.ready_override or {}),
            "_proposal": now.isoformat(),
            "_shipped": idea_id,
        }
        await dispatch(
            s,
            "app",
            "post_ready",
            {"title": "Your ship post is ready", "body": idea.thesis, "url": f"/studio/drafts/{draft.id}"},
            now,
        )
        return {"draft_id": str(draft.id)}
