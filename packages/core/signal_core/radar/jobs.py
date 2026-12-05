"""RADAR ingestion jobs + the `ingest_due_sources` routine step."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from signal_core.db.session import session_scope
from signal_core.jobs import job
from signal_core.radar.ingest import (
    apply_phase,
    due_sources,
    fetch_phase,
    group_sources,
    ingest_source,
    screen_new_items,
    spec_of,
)
from signal_core.routines.engine import StepContext, step
from signal_core.settings import get_settings
from signal_core.sources.http import PoliteClient


@job("ingest_source")
async def ingest_source_job(source_id: str, now: str | None = None) -> dict[str, Any]:
    async with session_scope() as s:
        st = await ingest_source(s, uuid.UUID(source_id), now=datetime.fromisoformat(now) if now else None)
        return {"source": st.source, "status": st.status, "new": st.new, "passed": st.passed}


async def ingest_all_due(
    now: datetime | None = None, http: PoliteClient | None = None, groups: set[str] | None = None
) -> list[dict[str, Any]]:
    """Phase 1: fetch every due source concurrently over HTTP, holding no DB connection.
    Phase 2: store each source's entries in its own short transaction (sequential, so the DB pool is never
    exhausted). Phase 3: screen (dedupe + prefilter) everything once, oldest first."""
    now = now or datetime.now(UTC)
    async with session_scope() as s:
        srcs = await (group_sources(s, groups) if groups is not None else due_sources(s, now))
        specs = [spec_of(src) for src in srcs]
    own = http is None
    if http is None and get_settings().is_mock:
        from signal_core.demo import fixture_client

        http = fixture_client(now)
    client = http or PoliteClient(
        concurrency=get_settings().http_concurrency, timeout_s=get_settings().http_timeout_s
    )
    try:
        outcomes = await asyncio.gather(*(fetch_phase(sp, client) for sp in specs))
    finally:
        if own:
            await client.aclose()
    results: list[dict[str, Any]] = []
    for oc in outcomes:
        try:
            async with session_scope() as s:
                st = await apply_phase(s, oc, now, screen=False)
            results.append(
                {
                    "source": st.source,
                    "status": st.status,
                    "found": st.found,
                    "new": st.new,
                    "passed": 0,
                    "duplicates": 0,
                    "error": st.error,
                }
            )
        except Exception as e:
            results.append(
                {
                    "source": str(oc.source_id),
                    "status": "error",
                    "found": 0,
                    "new": 0,
                    "passed": 0,
                    "duplicates": 0,
                    "error": f"store failed: {e.__class__.__name__}: {e}"[:500],
                }
            )
    # Screen (dedupe + prefilter) once everything is committed, sequentially and oldest-first.
    async with session_scope() as s:
        sc = await screen_new_items(s, now)
    linked: dict[str, int] = {}
    if sc.passed_ids and not get_settings().is_mock:
        # Short X posts that passed: read the page they link to, so ranking and analysis see what was shared.
        from signal_core.radar.postlinks import read_post_links

        async with PoliteClient(
            concurrency=get_settings().http_concurrency, timeout_s=get_settings().http_timeout_s
        ) as pc:
            linked = await read_post_links(sc.passed_ids, pc)
    results.append(
        {
            "source": "_screen",
            "status": "ok",
            "found": 0,
            "new": 0,
            "passed": sc.passed,
            "duplicates": sc.duplicates,
            "prefiltered_out": sc.prefiltered_out,
            "links_read": linked.get("read", 0),
            "error": None,
        }
    )
    return results


@step("ingest_due_sources")
async def step_ingest(ctx: StepContext) -> dict[str, Any]:
    results = await ingest_all_due(ctx.now)
    return {
        "sources": len(results),
        "new_items": sum(r["new"] for r in results),
        "passed_prefilter": sum(r["passed"] for r in results),
        "errors": [r["source"] for r in results if r["status"] == "error"],
    }


GROUPS = {"feeds", "newsletters", "x"}
X_START_WAIT_S = 30  # the page launched the X collector: wait this long for its pass to start
X_FINISH_WAIT_S = 360  # ...and this long for it to finish (9 reads take ~3 min); then go on without it
X_POLL_S = 3.0


async def wait_for_x(launched_at: datetime) -> str:
    """Wait for the X pass the page just launched (progress.json, written by the collector on this laptop), so the
    whole Refresh runs server-side and a page reload never stops it. Returns what happened, for the run log."""
    import json

    f = get_settings().data_dir / "inbox" / "social" / "progress.json"

    def read() -> dict[str, Any] | None:
        try:
            doc: dict[str, Any] = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        started = doc.get("started")
        if not started or datetime.fromisoformat(started) < launched_at - timedelta(seconds=5):
            return None  # an older pass, not the one this Refresh launched
        return doc

    loop = asyncio.get_running_loop()
    t0 = loop.time()
    while (doc := read()) is None:
        if loop.time() - t0 > X_START_WAIT_S:
            return "not started (skipped: cooldown, Chrome prompt not accepted, or collector unavailable)"
        await asyncio.sleep(X_POLL_S)
    while not doc.get("finished"):
        if loop.time() - t0 > X_FINISH_WAIT_S:
            return f"timed out after {doc.get('done', 0)}/{doc.get('of', '?')} reads"
        await asyncio.sleep(X_POLL_S)
        doc = read() or doc
    return f"read {doc.get('done', 0)}/{doc.get('of', '?')}"


@step("ingest_group")
async def step_ingest_group(ctx: StepContext) -> dict[str, Any]:
    """Fetch one source group now (the action buttons): params.group = feeds | newsletters | x | all."""
    g = str(ctx.params.get("group", "all"))
    groups = GROUPS if g == "all" else {g} & GROUPS
    if not groups:
        raise ValueError(f"unknown source group '{g}'")
    x_wait = None
    waiting = "x" in groups and bool(ctx.params.get("wait_for_x"))
    # Feeds and newsletters first, while the laptop reads X in parallel; then collect X (ADR-038). A pass that
    # finished during the feed fetch is still recognised: wait_for_x matches on the Refresh's queued_at.
    first = groups - {"x"} if waiting else groups
    results = await ingest_all_due(ctx.now, groups=first) if first else []
    if waiting:
        x_wait = await wait_for_x(
            datetime.fromisoformat(str(ctx.params.get("queued_at") or ctx.now.isoformat()))
        )
        results += await ingest_all_due(ctx.now, groups={"x"})
    srcs = [r for r in results if r["source"] != "_screen"]
    screens = [r for r in results if r["source"] == "_screen"]
    return {
        "group": g,
        "sources": len(srcs),
        "found": sum(r["found"] for r in srcs),
        "new_items": sum(r["new"] for r in srcs),
        "passed_prefilter": sum(r.get("passed", 0) for r in screens),
        "duplicates": sum(r.get("duplicates", 0) for r in screens),
        "errors": [r["source"] for r in srcs if r["status"] == "error"],
        "x": x_wait,
    }
