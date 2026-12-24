"""Daily Brief assembly (§6.8) incl. catch-up mode (§6.8) and the quiet-day rule (N1).

Composition: top line · 5–7 top stories (MMR-diverse, ≥ min_score, UPDATE badge for developing stories) ·
one post suggestion · one build spark (LAB, if any above threshold) · one learn item · quick hits ·
watches triggered · cards due · quiet-day evergreen deep-dive when nothing clears the bar.
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.config import get_config
from signal_core.db.models import Brief, Card, Story, StoryInsight, Watch, WatchHit
from signal_core.llm import router as llm
from signal_core.llm.provider import BudgetExceeded, LLMError
from signal_core.radar.insight import degraded_insight, generate_insights, latest_insight, needs_insight
from signal_core.radar.scoring import mmr
from signal_core.truth import first_sentence


async def last_opened_brief(session: AsyncSession) -> Brief | None:
    return (
        (
            await session.execute(
                select(Brief).where(Brief.opened_at.is_not(None)).order_by(desc(Brief.opened_at)).limit(1)
            )
        )
        .scalars()
        .first()
    )


async def decide_kind(session: AsyncSession, now: datetime, requested: str) -> tuple[str, datetime]:
    """Catch-up mode: no brief opened for ≥ catchup_after_days → one 'While you were away' brief over the gap."""
    cfg = get_config().profile.brief
    any_brief = (await session.execute(select(func.count()).select_from(Brief))).scalar_one()
    last = await last_opened_brief(session)
    if requested in ("daily", "weekend") and any_brief:
        last_seen = last.opened_at if last and last.opened_at else None
        if last_seen is None:
            first = (await session.execute(select(func.min(Brief.created_at)))).scalar_one()
            last_seen = first
        if last_seen and now - last_seen >= timedelta(days=cfg.catchup_after_days):
            return "catchup", last_seen
    return requested, now - timedelta(hours=36 if requested == "daily" else 60)


def _card(s: Story, ins: StoryInsight | None, update: bool, exploration: bool = False) -> dict[str, Any]:
    first = first_sentence(ins.what_happened) if ins else s.title
    post = next((a for a in (ins.actions if ins else []) if a.get("type") == "post"), None)
    return {
        "story_id": str(s.id),
        "title": s.title,
        "one_line": first,
        "ring": s.ring,
        "score": s.final_score,
        "why_you": ins.why_you if ins else None,
        "hype_verdict": ins.hype_verdict if ins else s.hype_verdict,
        "durability": ins.durability if ins else s.durability,
        "update": update,
        "what_changed": s.what_changed if update else None,
        "actions": ins.actions if ins else [],
        "post_action": post,
        "uncertainty": ins.uncertainty_labels if ins else [],
        "exploration": exploration,
        "citations": [
            {"id": c["id"], "url": c["url"], "source": c["source"], "title": c.get("title", "")}
            for c in (ins.citations if ins else [])
        ][:6],
        "degraded": bool(ins and ins.degraded),
    }


FILL_BATCH = 6  # analyses written per commit, so the Brief page fills in as they land
FILL_WAIT_S = 90  # the job can start before the Refresh run commits the brief: wait this long for it


async def fill_brief(brief_id: uuid.UUID) -> dict[str, Any]:
    """Write the full analysis for every story still marked pending in a brief, a few at a time, committing after
    each batch so the page updates as they land (ADR-038). Indicators and order stay as SIGNAL ranked them."""
    import asyncio

    from signal_core.db.session import session_scope

    loop = asyncio.get_running_loop()
    t0 = loop.time()
    while True:
        async with session_scope() as s:
            b = await s.get(Brief, brief_id)
            if b is not None:
                todo = [m["story_id"] for m in (b.content or {}).get("more", []) if m.get("pending")]
                break
        if loop.time() - t0 > FILL_WAIT_S:
            return {"skipped": "brief not found"}
        await asyncio.sleep(3)
    done = 0
    for k in range(0, len(todo), FILL_BATCH):
        ids = [uuid.UUID(x) for x in todo[k : k + FILL_BATCH]]
        async with session_scope() as s:
            stories = list((await s.execute(select(Story).where(Story.id.in_(ids)))).scalars())
            with contextlib.suppress(
                LLMError, BudgetExceeded
            ):  # these keep their summary; next Refresh upgrades
                await generate_insights(s, stories, None)
            await s.flush()
            b = await s.get(Brief, brief_id)
            if b is None:
                return {"skipped": "brief deleted"}
            content = dict(b.content)
            more = []
            for m in content.get("more", []):
                if m.get("pending") and uuid.UUID(m["story_id"]) in ids:
                    st = next((x for x in stories if x.id == uuid.UUID(m["story_id"])), None)
                    ins = await latest_insight(s, st.id) if st else None
                    if st is not None and ins is not None:
                        fresh = _card(st, ins, bool(m.get("update")), False)
                        keep = {
                            k2: m[k2]
                            for k2 in ("top_pick", "score", "post_type", "sources", "flags")
                            if k2 in m
                        }
                        m = {
                            **fresh,
                            **keep,
                            "one_line": first_sentence(ins.what_happened) or m.get("one_line"),
                        }
                    m = {**m, "pending": False}
                    done += 1
                more.append(m)
            content["more"] = more
            content["filling"] = sum(1 for m in more if m.get("pending"))
            b.content = content
    return {"filled": done}


MAX_MORE = 200  # "everything else" list cap (a very busy day); far above a normal day's count
MAX_FILTERED = 300


async def story_one_liners(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """A one-line summary per story from its first enriched item (no AI call): for the "everything else" list."""
    from signal_core.db.models import ItemEnrichment, StoryItem

    if not ids:
        return {}
    rows = (
        await session.execute(
            select(StoryItem.story_id, ItemEnrichment.summary_1line)
            .join(ItemEnrichment, ItemEnrichment.item_id == StoryItem.item_id)
            .where(StoryItem.story_id.in_(ids))
        )
    ).all()
    out: dict[uuid.UUID, str] = {}
    for sid, line in rows:
        if line and sid not in out:
            out[sid] = line
    return out


async def story_sizes(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    from signal_core.db.models import StoryItem

    if not ids:
        return {}
    rows = (
        await session.execute(
            select(StoryItem.story_id, func.count())
            .where(StoryItem.story_id.in_(ids))
            .group_by(StoryItem.story_id)
        )
    ).all()
    return {sid: int(n) for sid, n in rows}


async def last_brief_at(session: AsyncSession, now: datetime) -> datetime | None:
    return (
        await session.execute(
            select(func.max(Brief.created_at)).where(Brief.created_at < now, Brief.kind != "weekly")
        )
    ).scalar()


async def filtered_since(session: AsyncSession, since: datetime) -> list[dict[str, Any]]:
    """Items the relevance filter dropped since the last brief, best first, with source and score. Not hidden: you
    see what was judged off-topic and can open any of it (ADR-036)."""
    from signal_core.db.models import Item, Source

    rows = (
        await session.execute(
            select(Item, Source.name)
            .join(Source, Source.id == Item.source_id)
            .where(Item.status == "prefiltered_out", Item.fetched_at >= since)
            .order_by(desc(Item.prefilter_score))
            .limit(MAX_FILTERED)
        )
    ).all()
    return [
        {
            "item_id": str(i.id),
            "title": i.title,
            # Only http(s) is ever linked (email items have mid: ids; anything else is blanked).
            "url": i.canonical_url if (i.canonical_url or "").startswith(("http://", "https://")) else "",
            "source": name,
            "relevance": round(float(i.prefilter_score or 0.0), 2),
            "closest_topic": ((i.signal_meta or {}).get("prefilter") or {}).get("best"),
        }
        for i, name in rows
    ]


OFFTOPIC_BATCH = 40  # items per cheap summary call
REUSE_BELOW = 3  # a refresh with no top pick and fewer new stories than this keeps the recent brief
REUSE_WITHIN = timedelta(hours=6)


async def recent_brief(session: AsyncSession, now: datetime) -> Brief | None:
    return (
        await session.execute(
            select(Brief)
            .where(
                Brief.kind.in_(["daily", "weekend", "catchup"]),
                Brief.period_end >= now - REUSE_WITHIN,
                Brief.period_end <= now,
            )
            .order_by(desc(Brief.period_end))
            .limit(1)
        )
    ).scalar_one_or_none()


async def summarise_filtered(
    session: AsyncSession, filtered: list[dict[str, Any]], run_id: uuid.UUID | None = None
) -> None:
    """A one-line Claude summary for each off-topic item (fast tier, 40 per call), stored on the item so it's never
    paid for twice. A failed call leaves those items with their title only; the brief still builds."""
    from signal_core.db.models import Item

    todo = []
    for f in filtered:
        it = await session.get(Item, uuid.UUID(f["item_id"]))
        if it is None:
            continue
        line = (it.signal_meta or {}).get("summary_1line")
        if line:
            f["summary"] = line
        else:
            todo.append((f, it))
    for k in range(0, len(todo), OFFTOPIC_BATCH):
        batch = todo[k : k + OFFTOPIC_BATCH]
        payload = [
            {"item_id": str(it.id), "title": it.title, "text": " ".join((it.text or "").split()[:120])}
            for _f, it in batch
        ]
        try:
            r = await llm.call("offtopic_summaries", {"items": payload}, session=session, run_id=run_id)
        except (LLMError, BudgetExceeded):
            return
        got = {x.item_id: x.summary_1line.strip() for x in r.output.items}
        for f, it in batch:
            line = got.get(str(it.id))
            if line:
                it.signal_meta = {**(it.signal_meta or {}), "summary_1line": line}
                f["summary"] = line
    await session.flush()


MAX_PER_TYPE = 2  # the brief is a mix: at most this many stories of one post type (ADR-034)


async def story_types(session: AsyncSession, story_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Each story's post type: the most common type among its enriched items ("other" when unknown)."""
    from collections import Counter

    from signal_core.db.models import ItemEnrichment, StoryItem

    if not story_ids:
        return {}
    rows = (
        await session.execute(
            select(StoryItem.story_id, ItemEnrichment.enrich_content_type)
            .join(ItemEnrichment, ItemEnrichment.item_id == StoryItem.item_id)
            .where(StoryItem.story_id.in_(story_ids))
        )
    ).all()
    counts: dict[uuid.UUID, Counter[str]] = {}
    for sid, t in rows:
        counts.setdefault(sid, Counter())[t or "other"] += 1
    out = {}
    for sid, c in counts.items():
        known = [(n, t) for t, n in c.items() if t != "other"]
        out[sid] = max(known)[1] if known else "other"
    return out


def pick_mixed(ranked: list[Story], k: int, types: dict[uuid.UUID, str]) -> list[Story]:
    """Take stories in ranked order, at most MAX_PER_TYPE of one post type ("other" is not capped). If the cap
    leaves the brief short, the best of the skipped stories fill it, so a quiet day never loses stories."""
    chosen: list[Story] = []
    skipped: list[Story] = []
    per: dict[str, int] = {}
    for s in ranked:
        t = types.get(s.id, "other")
        if t != "other" and per.get(t, 0) >= MAX_PER_TYPE:
            skipped.append(s)
            continue
        chosen.append(s)
        per[t] = per.get(t, 0) + 1
        if len(chosen) == k:
            return chosen
    return chosen + skipped[: k - len(chosen)]


async def assemble(
    session: AsyncSession,
    now: datetime,
    kind: str = "daily",
    params: dict[str, Any] | None = None,
    run_id: uuid.UUID | None = None,
) -> Brief:
    cfg = get_config()
    params = params or {}
    kind, since = await decide_kind(session, now, kind)
    max_stories = int(params.get("max_stories", cfg.profile.brief.max_stories))
    if kind == "catchup":
        max_stories = cfg.profile.brief.catchup_max_stories
    min_score = float(params.get("min_score", cfg.profile.brief.min_score))

    pool = list(
        (
            await session.execute(
                select(Story)
                .where(
                    Story.status == "active",
                    Story.last_updated >= since,
                    Story.final_score > -0.5,
                )
                .order_by(desc(Story.final_score))
            )
        ).scalars()
    )

    def is_update(s: Story) -> bool:
        return bool(s.last_shown_at and s.material_update_at and s.material_update_at > s.last_shown_at)

    types = await story_types(session, [s.id for s in pool])

    def fresh(s: Story) -> bool:
        # Top-story candidates only: bait and the wide lens never take a top slot. They are NOT hidden: every other
        # story is listed below the top stories with its indicators (ADR-036: rank and label, don't filter).
        return (not s.last_shown_at or is_update(s)) and types.get(s.id) != "hype" and s.ring != "wide"

    eligible = [s for s in pool if s.final_score >= min_score and fresh(s)]
    near_miss: set[uuid.UUID] = set()
    want = min(cfg.profile.brief.min_stories, max_stories)
    if len(eligible) < want:
        # Thin day: the best near-misses fill the brief (a 0.54 story is as good as a 0.55 one).
        floor = min_score - cfg.profile.brief.near_miss_margin
        extra = [s for s in pool if floor <= s.final_score < min_score and fresh(s)]
        near_miss = {s.id for s in extra}
        eligible += extra
    from signal_core.radar.cluster import cfg_now

    # Never two stories about one thing: anything as similar as the clustering merge threshold is a duplicate.
    ranked = mmr(eligible, len(eligible), cfg.scoring.mmr_lambda, cfg_now().merge_threshold)
    above = [s for s in ranked if s.id not in near_miss]
    below = [s for s in ranked if s.id in near_miss]
    top = pick_mixed(above, max_stories, types)
    if len(top) < want:
        top += pick_mixed(below, want - len(top), types)
    exploration: Story | None = None
    if cfg.scoring.exploration_slot and len(top) >= 5:
        # 10% "outside your usual" slot (filter-bubble guard, §20.1): best story on a topic not already covered.
        covered = {t for s in top for t in (s.topics or [])}
        exploration = next(
            (
                s
                for s in pool
                if s not in top
                and not s.last_shown_at
                and s.ring != "wide"
                and types.get(s.id) != "hype"
                and s.final_score >= min_score * 0.8
                and not (set(s.topics or []) & covered)
            ),
            None,
        )
        if exploration is not None:
            top = [*top[: max_stories - 1], exploration]

    # The brief's own stories get real insights first (≤ max_stories calls): the pipeline's insight pool is ranked
    # across all stories, so the few chosen here could otherwise fall back to degraded summaries.
    missing = [s for s in top if needs_insight(s, await latest_insight(session, s.id))]
    if missing:
        await generate_insights(session, missing, run_id)
        await session.flush()

    degraded = False
    cards = []
    for s in top:
        ins = await latest_insight(session, s.id)
        if ins is None:
            ins = await degraded_insight(session, s)
        degraded = degraded or bool(ins.degraded)
        cards.append(
            {
                **_card(s, ins, is_update(s), s is exploration),
                "post_type": types.get(s.id, "other"),
                "near_miss": s.id in near_miss,
                "top_pick": True,  # SIGNAL's ranking: shown first, with a "Top pick" label
            }
        )

    # Every other new story gets the same full analysis as the top picks (ADR-036): SIGNAL ranks and labels,
    # you decide. Only the "Top pick" label differs.
    rest = [s for s in pool if s not in top and (not s.last_shown_at or is_update(s))][:MAX_MORE]
    # Best-ranked first, capped per run so a big backlog can't make one Refresh too long; the rest show their
    # extractive summary (marked degraded) and are upgraded automatically on the next run.
    missing_rest = [s for s in rest if needs_insight(s, await latest_insight(session, s.id))][
        : cfg.scoring.insights_per_run
    ]
    defer = bool(params.get("defer_more"))  # the Refresh: show the brief now, fill these in a follow-up job
    if missing_rest and not defer:
        await generate_insights(session, missing_rest, run_id)
        await session.flush()
    pending = {s.id for s in missing_rest} if defer else set()
    lines = await story_one_liners(session, [s.id for s in rest])
    sizes = await story_sizes(session, [s.id for s in rest])
    floor = min_score - cfg.profile.brief.near_miss_margin
    more = []
    for s in rest:
        ins = await latest_insight(session, s.id)
        if ins is None:
            ins = await degraded_insight(session, s)
        t = types.get(s.id, "other")
        more.append(
            {
                **_card(s, ins, is_update(s), False),
                "top_pick": False,
                "pending": s.id in pending,  # full analysis on its way (brief_fill job)
                "one_line": first_sentence(ins.what_happened) if ins.what_happened else lines.get(s.id, ""),
                "score": round(float(s.final_score), 2),
                "post_type": t,
                "sources": sizes.get(s.id, 1),
                "flags": [
                    f
                    for f, on in (
                        ("hype", t == "hype"),
                        ("wide", s.ring == "wide"),
                        ("close_call", floor <= s.final_score < min_score),
                        ("low_relevance", s.final_score < floor),
                    )
                    if on
                ],
            }
        )
    quick = more[: cfg.profile.brief.quick_hits]  # compat: Today's preview and older clients
    filtered = await filtered_since(session, await last_brief_at(session, now) or since)
    await summarise_filtered(session, filtered, run_id)

    if not top and len(rest) < REUSE_BELOW:
        prev = await recent_brief(session, now)
        if prev is not None:
            # A refresh that found (almost) nothing new keeps the recent brief instead of replacing a full one
            # with a near-empty one; the few new stories stay unshown and roll into the next brief.
            return prev
    titles = [c["title"] for c in cards]
    topline = None
    try:
        if not titles:
            raise LLMError("no titles: nothing to summarise")  # never ask Claude to summarise an empty list
        r = await llm.call("brief_topline", {"titles": titles}, session=session, run_id=run_id)
        topline = r.output.topline
    except (LLMError, BudgetExceeded):
        degraded = True
        topline = (titles[0] + (f" (+{len(titles) - 1} more)" if len(titles) > 1 else "")) if titles else None

    post_suggestion = None
    for c in cards:
        if c["post_action"]:
            post_suggestion = {"story_id": c["story_id"], "title": c["title"], **c["post_action"]}
            break
    learn = None
    for c in cards:
        a = next((x for x in c["actions"] if x.get("type") == "learn"), None)
        if a:
            learn = {
                "story_id": c["story_id"],
                "skill": a.get("skill") or a.get("label"),
                "label": a.get("label"),
            }
            break
    spark = await _build_spark(session, since)

    hits = (
        await session.execute(
            select(WatchHit, Watch, Story)
            .join(Watch, Watch.id == WatchHit.watch_id)
            .join(Story, Story.id == WatchHit.story_id)
            .where(WatchHit.in_brief_id.is_(None))
        )
    ).all()
    watches = [
        {
            "watch": w.query,
            "story_id": str(s.id),
            "title": s.title,
            "explanation": h.explanation,
            "urgency": w.urgency,
        }
        for h, w, s in hits
    ]
    cards_due = (
        await session.execute(select(func.count()).select_from(Card).where(Card.due_at <= now))
    ).scalar_one()

    quiet = None
    if not cards:
        deep = (
            (
                await session.execute(
                    select(Story)
                    .where(Story.durability == "fundamental", Story.status == "active")
                    .order_by(desc(Story.final_score))
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        quiet = {
            "message": (
                "Today's news couldn't be processed (the AI step failed). SIGNAL retries automatically on the "
                "next run; nothing is lost."
                if params.get("pipeline_failed")
                else "Quiet day. Nothing important for you. Here is one evergreen deep-dive instead."
            ),
            "deep_dive": {"story_id": str(deep.id), "title": deep.title} if deep else None,
        }

    content = {
        "kind": kind,
        "topline": topline,
        "stories": cards,
        "post_suggestion": post_suggestion,
        "build_spark": spark,
        "learn": learn,
        "quick_hits": quick,
        "more": more,  # every other new story, ranked, with indicators
        "filling": sum(1 for m in more if m.get("pending")),  # analyses still being written in the background
        "filtered": filtered,  # items the relevance filter judged off-topic since the last brief
        "watches": watches,
        "cards_due": int(cards_due),
        "quiet": quiet,
        "degraded": degraded or bool(params.get("pipeline_failed")),
        "since": since.isoformat(),
        "generated_at": now.isoformat(),
        # Provenance ("How this brief was made"): what the selection saw, before MMR picked the top stories.
        "stats": {
            "stories_considered": len(pool),
            "stories_eligible": len(eligible),
            "stories_listed": len(cards) + len(more),
            "filtered_listed": len(filtered),
        },
    }
    brief = Brief(
        routine_run_id=run_id,
        kind=kind,
        period_start=since,
        period_end=now,
        content=content,
        rendered_md=render_md(content),
        degraded=degraded or bool(params.get("pipeline_failed")),
    )
    session.add(brief)
    await session.flush()
    for s in [*top, *rest]:  # everything listed was shown: the next brief brings only what's new
        s.last_shown_at = now
    for h, _w, _s in hits:
        h.in_brief_id = brief.id
    await session.flush()
    return brief


async def _build_spark(session: AsyncSession, since: datetime) -> dict[str, Any] | None:
    """≤ 1 LAB spark, only above lab_spark_threshold (§8.6). Ideas exist from M6."""
    from signal_core.db.models import Idea

    thr = get_config().scoring.lab_spark_threshold
    idea = (
        (
            await session.execute(
                select(Idea)
                # Brainstorm ideas passed a critic and web research; their sceptic's scores are lower by design.
                .where(
                    Idea.status == "spark",
                    (Idea.lab_score >= thr) | (Idea.origin == "brainstorm"),
                    Idea.created_at >= since,
                )
                .order_by(desc(Idea.origin == "brainstorm"), desc(Idea.lab_score))
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if idea is None:
        return None
    return {
        "idea_id": str(idea.id),
        "title": idea.title,
        "one_liner": idea.one_liner,
        "type": idea.type,
        "lab_score": idea.lab_score,
    }


def render_md(c: dict[str, Any]) -> str:
    title = {"catchup": "While you were away", "daily": "Daily Brief", "weekend": "Weekend Brief"}.get(
        c["kind"], c["kind"].title()
    )
    lines = [f"# {title}", ""]
    if c.get("topline"):
        lines += [f"**{c['topline']}**", ""]
    if c.get("quiet"):
        lines += [c["quiet"]["message"], ""]
    for i, s in enumerate(c["stories"], 1):
        badges = " · ".join(
            b
            for b in [
                s["ring"].title(),
                "UPDATE" if s["update"] else "",
                (s.get("hype_verdict") or "").replace("_", " "),
                s.get("durability") or "",
            ]
            if b
        )
        lines += [f"## {i}. {s['title']}", f"_{badges}_", "", s["one_line"], ""]
        if s.get("why_you"):
            lines += [f"**Why it matters to you:** {s['why_you']}", ""]
    more = c.get("more") or c.get("quick_hits") or []
    if more:
        lines += ["## Everything else", *[f"- {q['title']}" for q in more], ""]
    if c.get("filtered"):
        lines += [
            f"## Judged off-topic ({len(c['filtered'])})",
            *[f"- {f['title']} ({f['source']})" for f in c["filtered"]],
            "",
        ]
    if c.get("watches"):
        lines += ["## Watches triggered", *[f"- {w['watch']}: {w['title']}" for w in c["watches"]], ""]
    lines.append(f"Cards due: {c['cards_due']}")
    return "\n".join(lines)
