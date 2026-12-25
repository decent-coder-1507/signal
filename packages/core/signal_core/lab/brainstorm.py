"""Deep idea brainstorm (LAB): think from a month of signals to at most two researched product ideas, often none.

It runs in two halves. After the rough ideas it stops and waits for Srijoy's yes or no (`waiting`); `finish` goes on
from there. If nobody answers, the next scheduled run finishes the waiting one with the critic's own picks.

Six separate Opus stages, so no stage marks its own homework: the shifts under the news → a
web hunt for real problems → 10–14 different candidates
→ a critic keeps at most 4 → each is researched on the web (competitors, demand, money, the killer question) → the ones
that survive become full ideas. Everything rejected is kept with its reason in the run's outputs, and later runs see it.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import zip_longest
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.config import get_config
from signal_core.db.base import OWNER_ID
from signal_core.db.models import (
    Idea,
    IdeaEvidence,
    ItemEnrichment,
    Profile,
    RawMaterial,
    Run,
    Story,
    StoryInsight,
    StoryItem,
)
from signal_core.db.session import session_scope
from signal_core.embeddings import get_embedder
from signal_core.lab.problems import add_problems, bank_problems
from signal_core.lab.service import lab_score
from signal_core.llm import router as llm
from signal_core.routines.engine import set_running
from signal_core.sources.http import PoliteClient

WEEKS, PER_WEEK, MAX_RESEARCH, MAX_IDEAS = 4, 30, 4, 2


async def _ask(task: str, inputs: dict[str, Any], run_id: uuid.UUID | None, **kw: Any) -> Any:
    """One stage in its own transaction: stages can run side by side, and a failed run resumes from the LLM cache."""
    async with session_scope() as s:
        return await llm.call(task, inputs, session=s, run_id=run_id, user_initiated=True, **kw)


async def _signals(session: AsyncSession, now: datetime, topic: str | None) -> list[dict[str, Any]]:
    """The strongest stories of each of the last four weeks (not just today's), plus the closest ones to a topic."""
    base = select(Story).where(Story.status == "active", Story.final_score > 0)
    stories: dict[uuid.UUID, Story] = {}
    if topic:
        qv = (await get_embedder().embed([topic]))[0]
        near = base.where(Story.centroid.is_not(None), Story.last_updated >= now - timedelta(days=90))
        near = near.order_by(Story.centroid.cosine_distance(qv)).limit(60)
        stories |= {s.id: s for s in (await session.execute(near)).scalars()}
    for w in range(WEEKS):
        q = base.where(
            Story.last_updated > now - timedelta(days=7 * (w + 1)),
            Story.last_updated <= now - timedelta(days=7 * w),
        ).order_by(desc(Story.final_score))
        # Best of each topic in turn: by score alone, two thirds would be AI engineering.
        topics: dict[str, list[Story]] = {}
        for s in (await session.execute(q)).scalars():
            topics.setdefault(s.topics[0] if s.topics else "other", []).append(s)
        turns = [s for row in zip_longest(*topics.values()) for s in row if s]
        stories |= {s.id: s for s in turns[: PER_WEEK // 3 if topic else PER_WEEK]}
    rows = (
        await session.execute(
            select(StoryInsight).where(StoryInsight.story_id.in_(stories)).order_by(StoryInsight.version)
        )
    ).scalars()
    insights = {i.story_id: i for i in rows}  # the latest version wins
    short = {
        sid: text
        for sid, text in await session.execute(
            select(StoryItem.story_id, ItemEnrichment.summary_1line)
            .join(ItemEnrichment, ItemEnrichment.item_id == StoryItem.item_id)
            .where(StoryItem.story_id.in_(stories))
        )
    }
    return [
        {
            "id": f"S{n}",
            "uid": str(s.id),
            "date": s.last_updated.date().isoformat(),
            "title": s.title,
            "durability": s.durability or "unknown",
            "what": insights[s.id].what_happened[:600] if s.id in insights else short.get(s.id, ""),
            "changes": insights[s.id].what_changes[:300] if s.id in insights else "",
        }
        for n, s in enumerate(sorted(stories.values(), key=lambda s: s.last_updated), 1)
    ]


async def _real_urls(urls: set[str]) -> set[str]:
    """URLs that answer. A cited page that doesn't exist (404, unknown host) is dropped with its claim."""

    async def ok(client: PoliteClient, url: str) -> bool:
        try:
            return (await client.get(url)).status_code not in (404, 410)
        except httpx.HTTPStatusError as e:
            return e.response.status_code not in (404, 410)
        except httpx.TimeoutException:
            return True  # slow is not fake
        except Exception:
            return False

    async with PoliteClient(retries=0, timeout_s=15) as c:
        good = await asyncio.gather(*(ok(c, u) for u in urls))
    return {u for u, g in zip(urls, good, strict=True) if g}


async def waiting_run(session: AsyncSession) -> Run | None:
    """The brainstorm that is waiting for a yes or no on its rough ideas, if any."""
    q = select(Run).where(
        Run.name == "action_brainstorm", Run.outputs["lab_brainstorm"]["waiting"].is_not(None)
    )
    return (await session.execute(q.order_by(desc(Run.started_at)).limit(1))).scalar_one_or_none()


def close_waiting(run: Run) -> dict[str, Any]:
    """Take the state out of a waiting run, which is then hidden: its story goes on in the run that finishes it."""
    out = dict(run.outputs)
    state: dict[str, Any] = out.pop("_brainstorm_state")
    out["lab_brainstorm"] = {k: v for k, v in out["lab_brainstorm"].items() if k != "waiting"} | {
        "replaced": True
    }
    run.outputs = out
    return state


async def _me(session: AsyncSession) -> tuple[Profile | None, dict[str, Any], list[str]]:
    cfg = get_config()
    prof = (await session.execute(select(Profile).where(Profile.user_id == OWNER_ID))).scalar_one_or_none()
    who = {"owner": cfg.profile.owner.name, "role": prof.role if prof else cfg.profile.owner.role}
    mine = await session.execute(select(RawMaterial.text).where(RawMaterial.confidentiality == "public"))
    return prof, who, [t[:400] for t in mine.scalars() if len(t) > 40]


def _picker(by_id: dict[str, dict[str, Any]]) -> Callable[[list[str]], list[dict[str, Any]]]:
    def pick(refs: list[str]) -> list[dict[str, Any]]:
        got = [by_id[r] for r in dict.fromkeys(refs) if r in by_id]  # unknown ids are dropped
        return [
            {
                "id": g["id"],
                "title": g.get("title") or f"Problem reported on {g['source']}",
                "what": g.get("what") or g.get("text", ""),
            }
            for g in got
        ]

    return pick


async def brainstorm(
    session: AsyncSession,
    now: datetime,
    topic: str | None = None,
    run_id: uuid.UUID | None = None,
    routine_id: str | None = None,
) -> dict[str, Any]:
    """First half: read, think, and return 10–14 rough ideas that wait for a yes or no."""

    async def progress(step: str) -> None:
        if routine_id:
            await set_running(routine_id, True, step=step)

    _, who, experience = await _me(session)
    signals = await _signals(session, now, topic)
    if not signals:
        return {"topic": topic, "note": "No scored stories in the last four weeks. Run a Refresh first."}
    pains, web_known, noticed = await bank_problems(session, topic)
    ideas = list((await session.execute(select(Idea).order_by(desc(Idea.created_at)).limit(60))).scalars())
    q = select(Run.outputs).where(Run.name == "action_brainstorm").order_by(desc(Run.started_at)).limit(10)
    old = list((await session.execute(q)).scalars())
    said = [x["his_note"] for o in old if (x := (o or {}).get("lab_brainstorm") or {}).get("his_note")]
    parked = [
        f"{p['title']}: {p['reason']}" + (f" Revive if: {p['revive_if']}" if p.get("revive_if") else "")
        for o in old
        for p in ((o or {}).get("lab_brainstorm") or {}).get("passed", [])
        if p.get("stage") != "first cut"
    ]
    pick = _picker({x["id"]: x for x in [*signals, *pains]})

    await progress("brainstorm_shifts")
    r = await _ask(
        "brainstorm_shifts",
        {"topic": topic, "stories": signals, "pains": pains},
        run_id,
        effort="xhigh",
    )
    shifts = [s.model_dump() for s in r.output.shifts]
    used = [ref for s in shifts for ref in s["evidence"]]

    # The feeds are technology news; real problems of other people have to be looked up.
    await progress("brainstorm_problems")
    r = await _ask("brainstorm_problems", {"topic": topic, "shifts": shifts}, run_id, web=True, effort="high")
    problems = [p.model_dump() for p in r.output.problems]
    real = await _real_urls({p["url"] for p in problems})
    problems = [p for p in problems if p["url"] in real]
    web = [
        {k: p[k] for k in ("who", "problem", "today")}
        | {
            "evidence": {
                "url": p["url"],
                "source": urlsplit(p["url"]).hostname,
                "date": now.date().isoformat(),
            }
        }
        for p in problems
    ]
    await add_problems(session, web, run_id)

    await progress("brainstorm_diverge")
    r = await _ask(
        "brainstorm_diverge",
        {
            **who,
            "topic": topic,
            "shifts": shifts,
            "problems": problems + [p for p in web_known if p["url"] not in real],
            "stories": pick(used),
            "experience": experience,
            "noticed": noticed,
            "said": said,
            "kept": [i.title for i in ideas if i.status not in ("spark", "killed", "archived")],
            "killed": [f"{i.title} ({i.kill_reason})" for i in ideas if i.status == "killed"],
            "existing": [i.title for i in ideas],
            "parked": parked[:20],
        },
        run_id,
        effort="xhigh",
    )
    cands = [{"n": n, **c.model_dump()} for n, c in enumerate(r.output.candidates, 1)]

    base: dict[str, Any] = {
        "topic": topic,
        "read": {"stories": len(signals), "problems": len(pains)},
        "shifts": [{**s, "evidence": [x["title"] for x in pick(s["evidence"])]} for s in shifts],
        "problems": problems,
        "candidates": len(cands),
    }
    if not cands:
        return base | {"researched": 0, "ideas": [], "passed": []}
    rough = [{"n": c["n"], "title": c["title"], "idea": c["idea"], "for": c["for_whom"]} for c in cands]
    refs = {ref for s in shifts for ref in s["evidence"]} | {ref for c in cands for ref in c["evidence"]}
    state: dict[str, Any] = {
        "base": base,
        "cands": cands,
        "shifts": shifts,
        "by_id": {x["id"]: x for x in [*signals, *pains]},
    }
    state["by_id"] = {k: v for k, v in state["by_id"].items() if k in refs}
    return base | {"waiting": rough, "state": state}


async def finish(
    session: AsyncSession,
    state: dict[str, Any],
    reactions: dict[str, str],
    note: str,
    run_id: uuid.UUID | None = None,
    routine_id: str | None = None,
) -> dict[str, Any]:
    """Second half: critic → research → full ideas. `reactions`: idea number → know (he knows such people) | yes | no.
    What he says no to is never researched; what he likes goes to research before the critic's own picks."""

    async def progress(step: str) -> None:
        if routine_id:
            await set_running(routine_id, True, step=step)

    prof, who, experience = await _me(session)
    base, cands, shifts, by_id = state["base"], state["cands"], state["shifts"], state["by_id"]
    pick = _picker(by_id)
    for c in cands:
        c["said"] = reactions.get(str(c["n"]), "")

    await progress("brainstorm_cull")
    passed: list[dict[str, Any]] = [
        _cut(c, "You said no.", "you said no") for c in cands if c["said"] == "no"
    ]
    todo: list[tuple[dict[str, Any], str]] = []
    if left := [c for c in cands if c["said"] != "no"]:
        r = await _ask(
            "brainstorm_cull",
            {"role": who["role"], "topic": base["topic"], "candidates": left, "note": note},
            run_id,
            effort="high",
        )
        cuts = {e.n: e for e in r.output.entries}
        rank = {n: e.rank for n, e in cuts.items()}
        liked = [c for c in left if c["said"]]
        liked.sort(key=lambda c: (c["said"] != "know", rank.get(c["n"], 99)))
        others = [c for c in left if not c["said"] and c["n"] in cuts and cuts[c["n"]].verdict == "research"]
        others.sort(key=lambda c: rank[c["n"]])
        chosen = [*liked, *others][:MAX_RESEARCH]
        for c in left:
            cut = cuts.get(c["n"])
            if c in chosen:
                question = cut.killer_question if cut else ""
                todo.append((c, question or "Would this person really use it every week, and pay for it?"))
            elif c["said"]:
                passed.append(
                    _cut(c, f"You liked it, but only {MAX_RESEARCH} are researched per run.", "liked")
                )
            else:
                passed.append(_cut(c, cut.reason if cut else "Not picked for research.", "first cut"))

    await progress("brainstorm_research")

    async def research(c: dict[str, Any], question: str) -> tuple[dict[str, Any], dict[str, Any]]:
        # No personal details go into a call that can reach the web.
        res = await _ask(
            "brainstorm_research",
            {"c": c, "killer_question": question, "signals": pick(c["evidence"])},
            run_id,
            web=True,
            effort="high",
        )
        out: dict[str, Any] = res.output.model_dump()
        real = await _real_urls({f["url"] for f in out["findings"]})
        out["findings"] = [f for f in out["findings"] if f["url"] in real]
        return c, out

    done = await asyncio.gather(*(research(c, q) for c, q in todo), return_exceptions=True)
    survivors: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for (c, _q), d in zip(todo, done, strict=True):
        if isinstance(d, BaseException):
            passed.append(
                {"title": c["title"], "idea": c["idea"], "for": c["for_whom"], "stage": "research failed"}
                | {"reason": f"The research did not finish: {str(d)[:200]}"}
            )
        elif d[1]["verdict"] in ("build", "test") and d[1]["findings"]:
            survivors.append(d)
        else:
            passed.append(_pass(c, d[1], d[1]["reason"]))
    survivors.sort(key=lambda x: (x[1]["verdict"] != "build", -lab_score(x[1]["scores"])))
    for c, res in survivors[MAX_IDEAS:]:
        passed.append(_pass(c, res, "Good, but two stronger ideas came first: " + res["reason"]))

    await progress("brainstorm_deepen")

    async def deepen(c: dict[str, Any], res: dict[str, Any]) -> Any:
        mine = [s for s in shifts if s["name"] in c["shifts"]]
        refs = [*c["evidence"], *(x for s in mine for x in s["evidence"])]
        return await _ask(
            "brainstorm_deepen",
            {**who, "stack": prof.stack if prof else [], "c": c, "r": res, "shifts": mine, "note": note}
            | {"signals": pick(refs), "experience": experience},
            run_id,
            effort="xhigh",
        )

    final = survivors[:MAX_IDEAS]
    made = []
    for (c, res), dr in zip(final, await asyncio.gather(*(deepen(c, r) for c, r in final)), strict=True):
        d = dr.output
        evidence = [e for e in d.card.evidence if e.ref in by_id]
        if not d.worth_it or not evidence:
            passed.append(_pass(c, res, d.worth_it_reason))
            continue
        card = d.card.model_dump(exclude={"evidence", "scores", "prior_art_refs"})
        scores = res["scores"]  # the researcher's scores, not the author's
        idea = Idea(
            **card,
            evidence=[{"ref": by_id[e.ref]["uid"], "why": e.why} for e in evidence],
            scores=scores,
            lab_score=lab_score(scores),
            prior_art=[
                {"id": f["url"], "title": f["claim"], "url": f["url"]}
                for f in res["findings"]
                if f["kind"] == "competitor"
            ],
            deep=d.model_dump(exclude={"card"})
            | {k: res[k] for k in ("findings", "not_found", "gap", "verdict")}
            | {"obvious_version": c["obvious_version"], "horizon": c["horizon"]},
            status="spark",
            origin="brainstorm",
            prompt_version=dr.prompt_version,
            model=dr.model,
        )
        session.add(idea)
        await session.flush()
        for e in evidence:
            key = "story_id" if e.ref.startswith("S") else "item_id"
            session.add(IdeaEvidence(idea_id=idea.id, note=e.why, **{key: uuid.UUID(by_id[e.ref]["uid"])}))
        made.append(
            {"id": str(idea.id), "title": idea.title, "one_liner": idea.one_liner, "verdict": res["verdict"]}
        )
    await session.flush()
    return {**base, "researched": len(todo), "ideas": made, "passed": passed, "his_note": note}


def _cut(c: dict[str, Any], reason: str, stage: str) -> dict[str, Any]:
    return {"title": c["title"], "idea": c["idea"], "for": c["for_whom"], "reason": reason, "stage": stage}


def _pass(c: dict[str, Any], res: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "title": c["title"],
        "idea": c["idea"],
        "for": c["for_whom"],
        "stage": "parked" if res["verdict"] == "park" else "after research",
        "reason": reason,
        "revive_if": res["revive_if"],
        "findings": res["findings"],
    }
