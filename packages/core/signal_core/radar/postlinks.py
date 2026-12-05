"""Read what a short X post links to (ADR-040).

Many relevant X posts are a headline and a t.co link. Without the linked page, SIGNAL would rank and explain the
headline alone. For posts that passed the relevance screen and have few words of their own, follow the link and keep
the page's text with the post, before enrichment and analysis. X's own media (photos, videos) can't be read this way:
the post's "Media: … not viewed" line already says so. Nothing is excluded or down-ranked either way.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from signal_core.config import get_config
from signal_core.db.models import Item, Source
from signal_core.logging import get_logger
from signal_core.radar.normalise import extract_text
from signal_core.sources.http import PoliteClient

log = get_logger("postlinks")

URL = re.compile(r"https?://[^\s<>\"')\]]+")
X_HOSTS = {"x.com", "twitter.com", "t.co", "pic.x.com", "pic.twitter.com", "mobile.twitter.com"}
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def own_words(text: str) -> int:
    """Words the author wrote: the post's first block, without links or @handles."""
    first = (text or "").split("\n\n", 1)[0]
    return len([w for w in URL.sub(" ", first).split() if not w.startswith("@")])


def post_links(text: str) -> list[str]:
    """Links in the post, its link card and its "Links:" line, in order, without repeats."""
    seen: list[str] = []
    for u in URL.findall(text or ""):
        u = u.rstrip(".,;:!?…")
        if u not in seen:
            seen.append(u)
    return seen


def _host(url: str) -> str:
    h = urlsplit(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


async def read_link(client: PoliteClient, url: str, max_chars: int) -> dict[str, Any]:
    """Follow one link to its destination and read the page. Returns what was found, never raises."""
    try:
        dest = await client.resolve(url)
        if _host(dest) in X_HOSTS:
            return {"url": dest, "skipped": "x media or post"}
        r = await client.get(dest, html=True, timeout=15.0)
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return {"url": dest, "skipped": f"HTTP {r.status_code} {r.headers.get('content-type', '')}"[:80]}
        html = r.text
        text = extract_text(html, dest)
        m = TITLE.search(html[:20000])
        title = " ".join(m.group(1).split())[:200] if m else ""
        if len(text.split()) < 30:
            return {"url": dest, "skipped": "no readable text"}
        return {"url": dest, "title": title, "text": text[:max_chars]}
    except Exception as e:  # robots.txt, SSRF guard, timeouts, bad HTML: the post keeps its own text
        return {"url": url, "skipped": f"{e.__class__.__name__}: {e}"[:120]}


async def read_post_links(item_ids: list[uuid.UUID], client: PoliteClient) -> dict[str, int]:
    """For the given (relevant) items: X posts with few words of their own get their linked page's text appended.
    Each post is tried once (signal_meta.linked records the outcome). No DB connection is held while reading."""
    from signal_core.db.session import session_scope

    cfg = get_config().scoring.post_links
    stats = {"tried": 0, "read": 0}
    if not cfg.enabled or not item_ids or cfg.per_run == 0:
        return stats
    async with session_scope() as s:
        rows = (
            await s.execute(
                select(Item.id, Item.text, Item.signal_meta)
                .join(Source, Source.id == Item.source_id)
                .where(Item.id.in_(item_ids), Source.type == "social_inbox")
            )
        ).all()
    todo = [
        (r.id, r.text)
        for r in rows
        if "linked" not in (r.signal_meta or {})
        and own_words(r.text) <= cfg.max_post_words
        and post_links(r.text)
    ][: cfg.per_run]
    if not todo:
        return stats

    async def one(text: str) -> dict[str, Any]:
        found: dict[str, Any] = {"skipped": "no links"}
        for url in post_links(text)[:3]:
            found = await read_link(client, url, cfg.max_chars)
            if "text" in found:
                break
        return found

    results = await asyncio.gather(*(one(text) for _id, text in todo))
    async with session_scope() as s:
        for (item_id, _text), found in zip(todo, results, strict=True):
            i = await s.get(Item, item_id)
            if i is None:
                continue
            stats["tried"] += 1
            meta = {k: v for k, v in found.items() if k != "text"}
            if "text" in found:
                stats["read"] += 1
                head = f"Linked page ({_host(found['url'])}){': ' + found['title'] if found.get('title') else ''}"
                i.text = "\n\n".join([i.text, f"{head}\n{found['text']}"])
                i.word_count = len(i.text.split())
                meta["words"] = len(found["text"].split())
            i.signal_meta = {**(i.signal_meta or {}), "linked": meta}
    log.info("post_links", **stats)
    return stats
