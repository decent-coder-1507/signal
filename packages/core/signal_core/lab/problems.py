"""The problem bank (LAB): real people's problems found in what SIGNAL reads, kept for good and counted when repeated."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.db.models import BankProblem, Item, Source
from signal_core.db.session import session_scope
from signal_core.embeddings import get_embedder
from signal_core.llm import router as llm
from signal_core.logging import get_logger
from signal_core.radar.enrich import _clip, make_batches
from signal_core.settings import get_settings
from signal_core.truth import is_verbatim

log = get_logger("problems")
MAX_ITEMS, CHUNK = 600, 25
NOTICED = "you"  # the evidence source of a problem he typed in himself


async def notice(session: AsyncSession, text: str, now: datetime) -> None:
    ev = {"source": NOTICED, "url": "", "date": now.date().isoformat()}
    vec = (await get_embedder().embed([text]))[0]
    session.add(
        BankProblem(who="You noticed", problem=text, evidence=[ev], last_seen=now.date(), embedding=vec)
    )


async def read_problems(
    session: AsyncSession, now: datetime, run_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Read everything not read yet (business sources first) and put the problems it reports in the bank."""
    q = (
        select(Item)
        .where(
            Item.status.in_(["problem_source", "enriched"]),
            Item.content_type.in_(["article", "post", "newsletter"]),
            Item.fetched_at >= now - timedelta(days=28),
            ~Item.signal_meta.has_key("problems_read"),
        )
        .order_by(desc(Item.status == "problem_source"), desc(Item.published_at))
        .limit(MAX_ITEMS)
    )
    items = list((await session.execute(q)).scalars())
    names = {s.id: s.name for s in (await session.execute(select(Source))).scalars()}
    slots = asyncio.Semaphore(max(1, get_settings().runner_concurrency))

    async def read(batch: list[Item]) -> Any:
        payload = [
            {"item_id": str(i.id), "source": names[i.source_id], "title": i.title, "text": _clip(i.text)}
            for i in batch
        ]
        async with slots, session_scope() as s:
            return await llm.call("read_problems", {"items": payload}, session=s, run_id=run_id)

    batches = make_batches(items)
    results = await asyncio.gather(*(read(b) for b in batches), return_exceptions=True)
    found: list[dict[str, Any]] = []
    failed = 0
    for batch, res in zip(batches, results, strict=True):
        if isinstance(res, BaseException):
            log.warning("read_problems_failed", error=str(res))
            failed += len(batch)  # not marked as read, so the next run tries again
            continue
        by_id = {str(i.id): i for i in batch}
        for p in res.output.problems:
            i = by_id.get(p.item_id)
            if i is None or not is_verbatim(p.quote_span, f"{i.title}\n{i.text}"):
                continue
            ev = {
                "item_id": str(i.id),
                "url": i.canonical_url,
                "title": i.title,
                "source": names[i.source_id],
            }
            ev |= {"date": (i.published_at or i.fetched_at).date().isoformat(), "quote": p.quote_span}
            found.append(p.model_dump(exclude={"item_id", "quote_span"}) | {"evidence": ev})
        for i in batch:
            i.signal_meta = {**(i.signal_meta or {}), "problems_read": True}
    new = await add_problems(session, found, run_id)
    return {"read": len(items) - failed, "failed": failed, "found": len(found), "new": new}


async def add_problems(session: AsyncSession, found: list[dict[str, Any]], run_id: uuid.UUID | None) -> int:
    """Add problems to the bank. One that is already there gets the new evidence instead. Returns how many are new."""
    new = 0
    for start in range(0, len(found), CHUNK):
        chunk = found[start : start + CHUNK]
        vecs = await get_embedder().embed([f"{p['who']}: {p['problem']}" for p in chunk])
        near: dict[uuid.UUID, BankProblem] = {}
        for v in vecs:
            q = select(BankProblem).order_by(BankProblem.embedding.cosine_distance(v)).limit(4)
            near |= {b.id: b for b in (await session.execute(q)).scalars()}
        rows = {f"B{n}": b for n, b in enumerate(near.values(), 1)}
        async with session_scope() as s:
            r = await llm.call(
                "match_problems",
                {
                    "bank": [{"id": k, "who": b.who, "problem": b.problem} for k, b in rows.items()],
                    "new": [
                        {"id": f"N{n}", "who": p["who"], "problem": p["problem"]}
                        for n, p in enumerate(chunk, 1)
                    ],
                },
                session=s,
                run_id=run_id,
            )
        same = {m.n: m.same_as for m in r.output.matches}
        for n, (p, v) in enumerate(zip(chunk, vecs, strict=True), 1):
            row = rows.get(same.get(f"N{n}", ""))  # only earlier ones are in `rows`
            ev = p["evidence"]
            if row is None:
                row = BankProblem(
                    **{k: x for k, x in p.items() if k != "evidence"}, evidence=[ev], embedding=v
                )
                row.last_seen = date.fromisoformat(ev["date"])
                session.add(row)
                new += 1
            elif ev["url"] not in {e["url"] for e in row.evidence}:
                row.evidence = [*row.evidence, ev]
                row.seen = len({e["date"] for e in row.evidence})
                row.last_seen = max(row.last_seen, date.fromisoformat(ev["date"]))
                for k in ("how_often", "cost", "today"):
                    setattr(row, k, getattr(row, k) or p.get(k, ""))
            rows[f"N{n}"] = row
        await session.flush()
    return new


async def bank_problems(
    session: AsyncSession, topic: str | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """For a brainstorm: up to 50 problems from stored items (most repeated first, then spread over the rest, or the
    closest to the topic), up to 15 that earlier brainstorms found on the web, and what he noticed himself."""
    q = select(BankProblem).order_by(
        desc(BankProblem.seen), desc(BankProblem.last_seen), desc(BankProblem.id)
    )
    if topic:
        q = select(BankProblem).order_by(
            BankProblem.embedding.cosine_distance((await get_embedder().embed([topic]))[0])
        )
    pains, web, noticed = [], [], []
    for b in (await session.execute(q)).scalars():
        if b.evidence[0]["source"] == NOTICED:
            noticed.append(b.problem)  # kept apart: his own words never go into a call that can reach the web
            continue
        item = next((e for e in b.evidence if e.get("item_id")), None)
        if item is None:
            web.append(
                {"who": b.who, "problem": b.problem, "today": b.today, "url": b.evidence[0]["url"]}
                | {"why_it_changes": ""}
            )
            continue
        text = f"{b.who}: {b.problem}"
        for label, x in (("How often", b.how_often), ("Cost", b.cost), ("Today", b.today)):
            text += f" {label}: {x}" if x else ""
        times = f", reported on {b.seen} different days" if b.seen > 1 else ""
        pains.append({"uid": item["item_id"], "source": item["source"] + times, "text": text, "seen": b.seen})
    if not topic:
        top = [p for p in pains if p["seen"] > 1][:25]
        rest = [p for p in pains if p not in top]
        room = 50 - len(top)
        pains = top + rest[:: max(1, len(rest) // room)][:room]
    return [{**p, "id": f"P{n}"} for n, p in enumerate(pains[:50], 1)], web[:15], noticed[:20]
