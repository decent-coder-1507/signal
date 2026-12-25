"""Action buttons (Today): fetch a source group or build the brief now, instead of polling on a schedule.

Each action is an on-demand routine (`action_*` in config/routines.yaml, never scheduled) run by the worker, so
the request returns at once and the run is recorded like any other (Ops → Runs, cost in the LLM ledger).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from signal_api.deps import DB, CurrentUser
from signal_core.db.models import Routine, Run
from signal_core.jobs import enqueue
from signal_core.lab.brainstorm import waiting_run
from signal_core.routines.engine import is_pipeline, pipeline_running, running_since, set_running

router = APIRouter(tags=["actions"])

ACTIONS = {
    "feeds": "Refresh public feeds",
    "newsletters": "Fetch newsletters",
    "x": "Add X posts",
    "brief": "Build brief now",
    "all": "Refresh everything + brief",
    "post": "Draft a post for me",
    "brainstorm": "Brainstorm product ideas",
}
STALE_RUN = timedelta(hours=1)  # a "running" run older than this died with its worker; don't let it block


async def _routine(db: DB, action: str) -> Routine:
    if action not in ACTIONS:
        raise HTTPException(404, f"unknown action '{action}'")
    r = (await db.execute(select(Routine).where(Routine.name == f"action_{action}"))).scalar_one_or_none()
    if r is None:
        raise HTTPException(409, "actions are not set up yet: run `signal_core.cli seed`")
    return r


async def _last_run(db: DB, r: Routine) -> Run | None:
    q = select(Run).where(Run.routine_id == r.id).order_by(desc(Run.started_at)).limit(1)
    return (await db.execute(q)).scalar_one_or_none()


def _run_out(run: Run | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": str(run.id),
        "status": run.status,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "outputs": {k: v for k, v in (run.outputs or {}).items() if not k.startswith("_")},
        "cost_usd": run.cost_usd,
    }


def _running(run: Run | None, now: datetime) -> bool:
    return bool(run and run.status == "running" and now - run.started_at < STALE_RUN)


async def _health(db: DB, run: Run | None, rid: str) -> dict[str, Any]:
    """Current Refresh step, whether Claude is logged in, and AI calls that failed in the last Refresh."""
    from sqlalchemy import func

    from signal_core.db.models import LLMCall
    from signal_core.routines.engine import RUNNING_KEY
    from signal_core.services.settings_store import get_setting

    marker = await get_setting(db, RUNNING_KEY.format(rid), None) or {}
    last = (
        await db.execute(
            select(LLMCall.error)
            .where(LLMCall.status.in_(["ok", "error"]))
            .order_by(desc(LLMCall.created_at))
            .limit(1)
        )
    ).scalar_one_or_none()
    failed = 0
    if run is not None:
        failed = (
            await db.execute(
                select(func.count()).where(
                    LLMCall.run_id == run.id, LLMCall.status.in_(["error", "budget_blocked"])
                )
            )
        ).scalar_one()
    return {
        "step": marker.get("step"),
        "claude_login_ok": "not authenticated" not in (last or ""),
        "ai_failed": failed,
    }


@router.get("/actions")
async def list_actions(_: CurrentUser, db: DB) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    busy = await pipeline_running(
        db, now
    )  # a scheduled brief counts: a Refresh click would join it (ADR-039)
    out = []
    for action, label in ACTIONS.items():
        r = (await db.execute(select(Routine).where(Routine.name == f"action_{action}"))).scalar_one_or_none()
        run = await _last_run(db, r) if r else None
        since = await running_since(db, str(r.id), now) if r else None
        joined = None
        if since is None and action == "all" and busy and busy[0].name != "action_all":
            joined, since = busy[0].name, busy[1]
        extra: dict[str, Any] = {}
        if action in ("all", "brainstorm"):
            extra = await _health(db, run, str(r.id) if r else "")
        out.append(
            {
                **extra,
                "action": action,
                "label": label,
                "running": since is not None or _running(run, now),
                "running_since": since.isoformat() if since else None,
                "joined": joined,  # the scheduled routine this Refresh is waiting on, if any
                "last": _run_out(run),
            }
        )
    return out


class ActionIn(BaseModel):
    wait_for_x: bool = False  # legacy (older pages): the server now decides about X itself
    topic: str | None = Field(None, max_length=1000)  # brainstorm: think about this instead of everything
    # brainstorm: his answer to the rough ideas (idea number → reaction), which starts the research
    reactions: dict[int, Literal["know", "yes", "no"]] | None = None
    note: str = Field("", max_length=1000)


@router.post("/actions/{action}", status_code=202)
async def start_action(action: str, _: CurrentUser, db: DB, body: ActionIn | None = None) -> dict[str, Any]:
    """Queue the action in the worker. A second click while it runs returns the running one (no double work)."""
    r = await _routine(db, action)
    now = datetime.now(UTC)
    run = await _last_run(db, r)
    if _running(run, now) or await running_since(db, str(r.id), now):
        return {"action": action, "queued": False, "running": True, "last": _run_out(run)}
    if action == "brainstorm" and body and body.reactions is not None and not await waiting_run(db):
        raise HTTPException(409, "this brainstorm is already finished")
    busy = await pipeline_running(db, now) if is_pipeline(r) else None
    if (
        busy
    ):  # a scheduled brief is fetching and building right now: join it instead of a second, competing run
        return {
            "action": action,
            "queued": False,
            "running": True,
            "joined": busy[0].name,
            "last": _run_out(run),
        }
    await db.commit()
    await set_running(str(r.id), True)  # visible to every page at once, before the worker picks it up
    # X: the server asks the watcher on the laptop for a read (cooldown permitting) and the worker waits for it.
    from signal_core.radar.xbridge import request_x

    x = action in ("all", "x") and request_x(now)
    params: dict[str, Any] | None = {"wait_for_x": True, "queued_at": now.isoformat()} if x else None
    if action == "brainstorm":
        params = {"fresh": True, "topic": ((body and body.topic) or "").strip() or None}
        if body and body.reactions is not None:
            params = {"reactions": {str(n): v for n, v in body.reactions.items()}, "note": body.note.strip()}
    await enqueue(
        "run_routine",
        key=f"{r.id}:{now.strftime('%Y%m%d%H%M%S')}",
        routine_id=str(r.id),
        now=now.isoformat(),
        params=params,
    )
    return {"action": action, "queued": True, "running": False, "started_at": now.isoformat()}
