"""Routines engine (§10.1): Routine = cron (user TZ) + steps + channels. Each execution is a Run.

Steps are registered by the engines (`@step("score")`). The scheduler finds due routines and enqueues
`run_routine`; `run_routine` executes steps in order, records outputs/log/cost in `runs`.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.db.models import LLMCall, Routine, Run
from signal_core.db.session import session_scope
from signal_core.jobs import job
from signal_core.logging import get_logger

log = get_logger("routines")


@dataclass
class StepContext:
    session: AsyncSession
    routine: Routine
    run: Run
    now: datetime
    params: dict[str, Any]
    outputs: dict[str, Any] = field(default_factory=dict)
    log_lines: list[str] = field(default_factory=list)

    def log(self, msg: str) -> None:
        self.log_lines.append(f"{datetime.now(UTC).isoformat(timespec='seconds')} {msg}")


StepFn = Callable[[StepContext], Awaitable[Any]]
STEPS: dict[str, StepFn] = {}


def step(name: str) -> Callable[[StepFn], StepFn]:
    def deco(fn: StepFn) -> StepFn:
        STEPS[name] = fn
        return fn

    return deco


def load_step_modules() -> None:
    import importlib

    for mod in (
        "signal_core.radar.steps",
        "signal_core.radar.jobs",
        "signal_core.brief.steps",
        "signal_core.lab.steps",
        "signal_core.gym.steps",
        "signal_core.reviews.steps",
        "signal_core.ops.steps",
        "signal_core.notify.steps",
        "signal_core.studio.steps",
        "signal_core.analytics.steps",
    ):
        try:
            importlib.import_module(mod)
        except ModuleNotFoundError as e:
            if not e.name or not mod.startswith(e.name):
                raise


def next_fire(cron: str, tz: str, after: datetime) -> datetime:
    """Next fire time (UTC) of a cron expression interpreted in the routine's time zone."""
    local_after = after.astimezone(ZoneInfo(tz))
    nxt: datetime = croniter(cron, local_after).get_next(datetime)
    return nxt.astimezone(UTC)


def is_due(r: Routine, now: datetime) -> bool:
    if not r.enabled:
        return False
    base = r.last_run_at or (r.created_at if r.created_at else now)
    return next_fire(r.cron, r.timezone, base) <= now


async def execute(
    session: AsyncSession, routine: Routine, now: datetime | None = None, params: dict[str, Any] | None = None
) -> Run:
    load_step_modules()
    now = now or datetime.now(UTC)
    run = Run(routine_id=routine.id, name=routine.name, status="running", started_at=now)
    session.add(run)
    await session.flush()
    import structlog

    structlog.contextvars.bind_contextvars(run_id=str(run.id), routine=routine.name)
    ctx = StepContext(session, routine, run, now, {**(routine.params or {}), **(params or {})})
    status = "ok"
    for name in routine.steps:
        fn = STEPS.get(name)
        if fn is None:
            ctx.log(f"step {name}: not implemented yet, skipped")
            continue
        await set_running(str(routine.id), True, step=name)
        try:
            async with session.begin_nested():
                out = await fn(ctx)
            if out is not None:
                ctx.outputs[name] = out
            ctx.log(f"step {name}: ok")
        except Exception as e:
            status = "degraded"
            ctx.log(f"step {name}: ERROR {e.__class__.__name__}: {e}")
            log.warning("step_failed", routine=routine.name, step=name, error=str(e))
    if routine.channels:
        try:
            from signal_core.notify.steps import deliver

            async with session.begin_nested():
                delivered = await deliver(ctx)
            if delivered:
                ctx.outputs["_delivered"] = delivered
                ctx.log(f"delivered: {delivered}")
        except Exception as e:
            ctx.log(f"delivery ERROR {e.__class__.__name__}: {e}")
    cost = (
        await session.execute(
            select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0)).where(LLMCall.run_id == run.id)
        )
    ).scalar_one()
    run.status = status
    from signal_core.ops.metrics import ROUTINE_RUNS

    ROUTINE_RUNS.labels(routine.name, status).inc()
    run.finished_at = datetime.now(UTC) if now is None else now
    run.outputs = ctx.outputs
    run.log = "\n".join(ctx.log_lines)
    run.cost_usd = float(cost)
    routine.last_run_at = now
    routine.next_run_at = next_fire(routine.cron, routine.timezone, now)
    await session.flush()
    return run


RUNNING_KEY = (
    "running:{}"  # settings key: a routine queued or in progress (the Run row commits only at the end)
)
RUNNING_STALE = timedelta(hours=1)


async def set_running(routine_id: str, on: bool, step: str | None = None) -> None:
    """Record, in its own committed transaction, that a routine is queued/running, so every page (and a reload) can
    show it while it works. Cleared when the job ends, even on failure."""
    from signal_core.services.settings_store import get_setting, set_setting

    async with session_scope() as s:
        since = (
            ((await get_setting(s, RUNNING_KEY.format(routine_id), None)) or {}).get("since")
            if step
            else None
        )
        v = {"since": since or datetime.now(UTC).isoformat(), "step": step} if on else None
        await set_setting(s, RUNNING_KEY.format(routine_id), v)


async def running_since(session: AsyncSession, routine_id: str, now: datetime) -> datetime | None:
    from signal_core.services.settings_store import get_setting

    v = await get_setting(session, RUNNING_KEY.format(routine_id), None)
    if not isinstance(v, dict) or not v.get("since"):
        return None
    since = datetime.fromisoformat(v["since"])
    return since if now - since < RUNNING_STALE else None


# Routines with any of these steps fetch sources or build a brief. Only one runs at a time (ADR-039): two at once
# (a scheduled brief recovered during a Refresh) halved each other's Claude slots and made two briefs.
PIPELINE_STEPS = frozenset({"ingest_group", "ingest_due_sources", "assemble_brief"})
PIPELINE_LOCK_KEY = 0x5164_0001  # Postgres advisory lock id; held by the worker for the whole run


def is_pipeline(r: Routine) -> bool:
    return bool(PIPELINE_STEPS & set(r.steps or []))


@asynccontextmanager
async def pipeline_lock() -> AsyncIterator[bool]:
    """Try to take the pipeline lock for the duration of a run; yields whether it was taken. A session-level
    advisory lock on its own connection, so a worker that dies releases it at once (no stale marker to wait out)."""
    from sqlalchemy import text

    from signal_core.db.session import get_engine

    async with get_engine().connect() as conn:
        got = bool(
            (await conn.execute(text("select pg_try_advisory_lock(:k)"), {"k": PIPELINE_LOCK_KEY})).scalar()
        )
        await conn.commit()
        try:
            yield got
        finally:
            if got:
                try:
                    await conn.execute(text("select pg_advisory_unlock(:k)"), {"k": PIPELINE_LOCK_KEY})
                    await conn.commit()
                except Exception:
                    await (
                        conn.invalidate()
                    )  # never hand a connection that still holds the lock back to the pool


async def pipeline_running(session: AsyncSession, now: datetime) -> tuple[Routine, datetime] | None:
    """The pipeline routine queued or running now, if any (from the running markers), for the pages."""
    for r in (await session.execute(select(Routine))).scalars():
        if is_pipeline(r) and (since := await running_since(session, str(r.id), now)):
            return r, since
    return None


async def _record_skip(routine_id: str, now: datetime | None, why: str) -> str:
    """A run row for a slot skipped because another pipeline run held the lock, so the scheduler doesn't treat
    the slot as lost and re-run it later."""
    async with session_scope() as s:
        r = await s.get(Routine, uuid.UUID(routine_id))
        if r is None:
            raise LookupError(f"routine {routine_id} not found")
        at = now or datetime.now(UTC)
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        run = Run(routine_id=r.id, name=r.name, status="skipped", started_at=at, finished_at=at, outputs={})
        run.log = f"{stamp} skipped: {why}"
        s.add(run)
        await s.flush()
        log.info("routine_skipped", routine=r.name, reason=why)
        return str(run.id)


@job("run_routine")
async def run_routine(routine_id: str, now: str | None = None, params: dict[str, Any] | None = None) -> str:
    at = datetime.fromisoformat(now) if now else None
    async with session_scope() as s:
        r = await s.get(Routine, uuid.UUID(routine_id))
        if r is None:
            raise LookupError(f"routine {routine_id} not found")
        pipeline = is_pipeline(r)
    if not pipeline:
        return await _run(routine_id, at, params)
    async with pipeline_lock() as got:
        if not got:
            await set_running(routine_id, False)  # a Refresh queued by the page joins the run in progress
            return await _record_skip(
                routine_id, at, "another Refresh or brief was running; its brief covers this"
            )
        return await _run(routine_id, at, params)


async def _run(routine_id: str, at: datetime | None, params: dict[str, Any] | None) -> str:
    await set_running(routine_id, True)
    try:
        async with session_scope() as s:
            r = await s.get(Routine, uuid.UUID(routine_id))
            if r is None:
                raise LookupError(f"routine {routine_id} not found")
            run = await execute(s, r, at, params)
            return str(run.id)
    finally:
        await set_running(routine_id, False)


async def due_routines(session: AsyncSession, now: datetime) -> list[Routine]:
    rows = (await session.execute(select(Routine).where(Routine.enabled.is_(True)))).scalars().all()
    return [r for r in rows if is_due(r, now)]


LOST_GRACE = timedelta(minutes=20)
LOST_HORIZON = timedelta(hours=24)


async def lost_routines(session: AsyncSession, now: datetime) -> list[Routine]:
    """Routines the scheduler claimed (last_run_at set) whose job never started: no run began at or after the
    claim, LOST_GRACE after it. Happens when the worker or WSL dies with the job queued; without recovery the day's
    brief is silently skipped until the next cron slot. A run records the claim time as its start, so a missing
    run is exact. Only claims within LOST_HORIZON are recovered, so an old gap never triggers a stale run."""
    from sqlalchemy import exists

    started = exists().where(Run.routine_id == Routine.id, Run.started_at >= Routine.last_run_at)
    q = select(Routine).where(
        Routine.enabled.is_(True),
        Routine.last_run_at.is_not(None),
        Routine.last_run_at <= now - LOST_GRACE,
        Routine.last_run_at >= now - LOST_HORIZON,
        ~started,
    )
    return list((await session.execute(q)).scalars())
