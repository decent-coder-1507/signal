"""Career layer (GOALS step 5): what employers hiring for your next role ask for, against your Gym levels.

Monthly: read the Hacker News "Who is hiring?" thread (real postings), keep AI/LLM engineering roles, and ask Claude
once which skills they require and how often, mapped onto the Gym skill tree. Every skill must be backed by a verbatim
quote from a posting (never-invent rule); ungrounded ones are dropped. The result is stored as a snapshot, shown in
Gym ("Your next role"), and weighs Gym's learn-next priorities by real hiring demand.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from signal_core.config import get_config
from signal_core.config.schemas import CareerCfg
from signal_core.db.models import Skill
from signal_core.llm import router as llm
from signal_core.radar.normalise import strip_html
from signal_core.services.settings_store import get_setting, set_setting
from signal_core.sources.http import PoliteClient

SNAPSHOT_KEY = "career_map"


def _norm(s: str) -> str:
    return " ".join(s.split()).lower()


def relevant(text: str, cfg: CareerCfg) -> bool:
    t = f" {text.lower()} "
    ai = any(f" {w.lower()}" in t or f"{w.lower()} " in t for w in cfg.match_any)
    return ai and any(w.lower() in t for w in cfg.role_words)


async def fetch_postings(http: PoliteClient, cfg: CareerCfg) -> tuple[str, list[dict[str, str]]]:
    """The latest "Who is hiring?" thread's top-level comments that are AI/LLM engineering roles, senior first."""
    hits = (await http.get(cfg.source.thread_search)).json().get("hits", [])
    thread = next(
        (h for h in hits if cfg.source.title_contains.lower() in (h.get("title") or "").lower()), None
    )
    if thread is None:
        return "", []
    item = (await http.get(cfg.source.item.format(id=thread["objectID"]))).json()
    out = []
    for c in item.get("children", []):
        text = strip_html(c.get("text") or "")
        if text and relevant(text, cfg):
            out.append({"id": str(c.get("id")), "text": text})
    senior = [p for p in out if any(w in p["text"].lower() for w in cfg.seniority_words)]
    rest = [p for p in out if p not in senior]
    return thread.get("title", ""), (senior + rest)[: cfg.max_postings]


async def build(
    session: AsyncSession,
    now: datetime,
    postings: list[dict[str, str]] | None = None,
    thread: str = "",
    run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Build and store this month's career map. `postings` can be passed in (tests); otherwise fetched."""
    from signal_core.settings import get_settings

    cfg = get_config().career
    if postings is None and get_settings().is_mock:
        return {"skipped": "mock mode is offline"}  # tests pass postings in
    if postings is None:
        http = PoliteClient()
        try:
            thread, postings = await fetch_postings(http, cfg)
        finally:
            await http.aclose()
    if not postings:
        return {"skipped": "no hiring thread or no matching postings"}
    skills = list((await session.execute(select(Skill).where(Skill.parent_id.is_not(None)))).scalars())
    texts = {p["id"]: p["text"][: cfg.posting_chars] for p in postings}
    r = await llm.call(
        "career_map",
        {
            "roles": cfg.target_roles,
            "skills": [s.name for s in skills],
            "postings": [{"id": k, "text": v} for k, v in texts.items()],
        },
        session=session,
        run_id=run_id,
    )

    def grounded(d: Any) -> list[dict[str, str]]:
        ok = []
        for e in d.evidence:
            src = texts.get(e.posting_id)
            if src and e.quote.strip() and _norm(e.quote) in _norm(src):
                ok.append({"posting_id": e.posting_id, "quote": e.quote.strip()})
        return ok

    names = {s.name.lower(): s.name for s in skills}
    tracked, new = [], []
    for d in r.output.tracked:
        ev = grounded(d)
        name = names.get(d.skill.strip().lower())
        if ev and name:
            tracked.append({"skill": name, "share": round(d.share, 2), "evidence": ev})
    for d in r.output.new_skills:
        ev = grounded(d)
        if ev and d.skill.strip().lower() not in names:
            new.append({"skill": d.skill.strip(), "share": round(d.share, 2), "evidence": ev})
    snap = {
        "built_at": now.isoformat(),
        "thread": thread,
        "postings": len(postings),
        "roles": cfg.target_roles,
        "tracked": sorted(tracked, key=lambda x: -x["share"]),
        "new_skills": sorted(new, key=lambda x: -x["share"]),
        "market_note": r.output.market_note,
        "prompt_version": r.prompt_version,
    }
    await set_setting(session, SNAPSHOT_KEY, snap)
    return {"postings": len(postings), "tracked": len(tracked), "new_skills": len(new)}


async def demand(session: AsyncSession) -> dict[str, float]:
    """Skill name → share of next-role postings asking for it (empty until the first map)."""
    snap = await get_setting(session, SNAPSHOT_KEY, None) or {}
    return {d["skill"]: float(d["share"]) for d in snap.get("tracked", [])}


async def view(session: AsyncSession) -> dict[str, Any] | None:
    """The snapshot plus your level on each in-demand skill, biggest gap first (Gym's "Your next role")."""
    snap = await get_setting(session, SNAPSHOT_KEY, None)
    if not snap:
        return None
    levels = {s.name: s for s in (await session.execute(select(Skill))).scalars()}
    rows = []
    for d in snap.get("tracked", []):
        sk = levels.get(d["skill"])
        if sk is None:
            continue
        gap = max(sk.target_level - sk.current_level, 0.0)
        rows.append({**d, "level": sk.current_level, "target": sk.target_level, "gap": round(gap, 2)})
    rows.sort(key=lambda x: -(x["share"] * (1 + x["gap"])))
    return {**snap, "tracked": rows}
