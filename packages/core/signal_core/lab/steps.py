"""LAB routine steps: lab_spark (daily) and idea_pipeline_review (monthly: flag stale ideas to kill explicitly)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select

from signal_core.db.models import Idea
from signal_core.lab.brainstorm import brainstorm, close_waiting, finish, waiting_run
from signal_core.lab.problems import read_problems
from signal_core.lab.service import detect_sparks
from signal_core.notify.dispatcher import dispatch
from signal_core.routines.engine import StepContext, step


@step("lab_spark")
async def step_spark(ctx: StepContext) -> dict[str, Any]:
    ideas = await detect_sparks(ctx.session, ctx.now, ctx.run.id)
    return {"sparks": len(ideas), "best": max((i.lab_score for i in ideas), default=None)}


@step("read_problems")
async def step_read_problems(ctx: StepContext) -> dict[str, Any]:
    if "reactions" in ctx.params:
        return {"skipped": "finishing a brainstorm"}
    return await read_problems(ctx.session, ctx.now, ctx.run.id)


@step("lab_brainstorm")
async def step_brainstorm(ctx: StepContext) -> dict[str, Any]:
    ids = (ctx.run.id, str(ctx.routine.id))
    if waiting := await waiting_run(ctx.session):
        state = close_waiting(waiting)
        if not ctx.params.get("fresh"):  # his answer, or a scheduled run that finds the last one unanswered
            said, note = ctx.params.get("reactions") or {}, ctx.params.get("note") or ""
            return await finish(ctx.session, state, said, note, *ids)
    out = await brainstorm(ctx.session, ctx.now, ctx.params.get("topic"), *ids)
    if "state" in out:
        ctx.outputs["_brainstorm_state"] = out.pop("state")  # "_" keeps it out of the API
        title = f"{len(out['waiting'])} rough product ideas are waiting for your yes or no in Lab"
        await dispatch(ctx.session, "app", "brainstorm", {"title": title})
    return out


@step("idea_of_week")
async def step_idea_of_week(ctx: StepContext) -> dict[str, Any]:
    ideas = list(
        (
            await ctx.session.execute(
                select(Idea)
                .where(
                    Idea.created_at >= ctx.now - timedelta(days=7), Idea.status.in_(["spark", "shortlisted"])
                )
                .order_by(Idea.lab_score.desc())
            )
        ).scalars()
    )
    best = next((i for i in ideas if i.type != "practical"), None)
    tryit = next((i for i in ideas if i.type == "practical"), None)
    return {
        "idea_of_week": {"id": str(best.id), "title": best.title} if best else None,
        "try_it_of_week": {"id": str(tryit.id), "title": tryit.title} if tryit else None,
    }


@step("idea_pipeline_review")
async def step_pipeline_review(ctx: StepContext) -> dict[str, Any]:
    stale = list(
        (
            await ctx.session.execute(
                select(Idea).where(
                    Idea.status.in_(["spark", "shortlisted", "validating"]),
                    Idea.updated_at < ctx.now - timedelta(days=30),
                )
            )
        ).scalars()
    )
    return {"stale_to_review": [{"id": str(i.id), "title": i.title, "status": i.status} for i in stale]}
