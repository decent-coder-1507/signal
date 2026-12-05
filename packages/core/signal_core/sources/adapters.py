"""Source adapters (§6.2). Endpoints verified at build time (ADR-012)."""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import email
import email.policy
import hashlib
import imaplib
import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import feedparser
import lxml.etree
import lxml.html

from signal_core.settings import get_settings
from signal_core.sources.base import AdapterNotConfigured, FetchResult, RawEntry, SourceSpec, adapter
from signal_core.sources.http import PoliteClient

HN_API = "https://hacker-news.firebaseio.com/v0"
ARXIV_API = "https://export.arxiv.org/api/query"
HF_API = "https://huggingface.co/api"


def _ts(struct: Any) -> datetime | None:
    if not struct:
        return None
    try:
        d = datetime.fromtimestamp(calendar.timegm(struct), UTC)
    except (
        TypeError,
        ValueError,
        OverflowError,
        OSError,
    ):  # Windows raises OSError for pre-1970 / year-1 dates
        return None
    return d if d.year >= 1990 else None


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except ValueError:
        return None


def parse_feed(content: bytes, hint: str | None = None) -> list[RawEntry]:
    f = feedparser.parse(content)
    out: list[RawEntry] = []
    for e in f.entries:
        link = e.get("link") or ""
        if not link and e.get("links"):
            link = e["links"][0].get("href", "")
        ext = e.get("id") or e.get("guid") or link
        if not ext or not link:
            continue
        content_html = ""
        if e.get("content"):
            content_html = " ".join(c.get("value", "") for c in e["content"])
        media_desc = ""
        if e.get("media_description"):
            media_desc = e["media_description"]
        out.append(
            RawEntry(
                external_id=str(ext)[:500],
                url=link,
                title=(e.get("title") or "").strip() or link,
                published_at=_ts(e.get("published_parsed") or e.get("updated_parsed")),
                author=e.get("author"),
                summary=e.get("summary") or media_desc or "",
                content_html=content_html,
                content_type_hint=hint,
                raw={
                    "tags": [t.get("term") for t in e.get("tags", []) if t.get("term")][:10],
                    "enclosures": [x.get("href") for x in e.get("enclosures", [])][:3],
                },
            )
        )
    return out


@adapter("rss", "podcast", "youtube")
async def rss(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    assert spec.url
    r = await http.get(spec.url, etag=spec.etag, last_modified=spec.last_modified)
    if r.status_code == 304:
        return FetchResult([], not_modified=True, etag=spec.etag, last_modified=spec.last_modified)
    r.raise_for_status()
    hint = {"podcast": "podcast", "youtube": "video"}.get(spec.type)
    return FetchResult(
        parse_feed(r.content, hint), etag=r.headers.get("etag"), last_modified=r.headers.get("last-modified")
    )


@adapter("hn")
async def hacker_news(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    """Official Firebase API. Items below min_points are skipped; points/comments kept as signal."""
    endpoint = spec.params.get("endpoint", "topstories")
    limit = int(spec.params.get("limit", 200))
    min_points = int(spec.params.get("min_points", 0))
    ids = (await http.get(f"{HN_API}/{endpoint}.json")).json()[:limit]

    async def one(i: int) -> dict[str, Any] | None:
        r = await http.get(f"{HN_API}/item/{i}.json")
        return r.json() if r.status_code == 200 else None

    items = await asyncio.gather(*(one(i) for i in ids))
    out: list[RawEntry] = []
    for it in items:
        if not it or it.get("type") != "story" or it.get("dead") or it.get("deleted"):
            continue
        if int(it.get("score", 0)) < min_points:
            continue
        discussion = f"https://news.ycombinator.com/item?id={it['id']}"
        published = datetime.fromtimestamp(int(it.get("time", 0)), UTC)
        age_h = max((datetime.now(UTC) - published).total_seconds() / 3600, 0.5)
        out.append(
            RawEntry(
                external_id=f"hn:{it['id']}",
                url=it.get("url") or discussion,
                title=it.get("title", ""),
                published_at=published,
                author=it.get("by"),
                summary=it.get("text", "") or "",
                content_type_hint="post" if not it.get("url") else None,
                signal_meta={
                    "hn_points": it.get("score", 0),
                    "hn_comments": it.get("descendants", 0),
                    "hn_points_per_hour": round(it.get("score", 0) / age_h, 2),
                    "hn_url": discussion,
                },
            )
        )
    return FetchResult(out)


@adapter("arxiv")
async def arxiv(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    cats = spec.params.get("categories") or ["cs.CL"]
    n = min(int(spec.params.get("max_per_day", 300)), 300)
    q = " OR ".join(f"cat:{c}" for c in cats)
    r = await http.get(
        ARXIV_API,
        params={
            "search_query": q,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "start": 0,
            "max_results": n,
        },
    )
    r.raise_for_status()
    out = []
    for e in parse_feed(r.content, "paper"):
        e.external_id = "arxiv:" + e.external_id.rsplit("/abs/", 1)[-1].split("v")[0]
        e.title = re.sub(r"\s+", " ", e.title)
        out.append(e)
    return FetchResult(out)


@adapter("hf")
async def huggingface(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    ep = spec.params.get("endpoint", "daily_papers")
    out: list[RawEntry] = []
    if ep == "daily_papers":
        data = (await http.get(f"{HF_API}/daily_papers")).json()
        for d in data:
            p = d.get("paper", d)
            pid = p.get("id")
            if not pid:
                continue
            out.append(
                RawEntry(
                    external_id=f"hf-paper:{pid}",
                    url=f"https://huggingface.co/papers/{pid}",
                    title=p.get("title") or d.get("title", ""),
                    published_at=_iso(d.get("publishedAt") or p.get("publishedAt")),
                    summary=p.get("summary", ""),
                    content_type_hint="paper",
                    signal_meta={
                        "hf_upvotes": p.get("upvotes", 0),
                        "arxiv_url": f"https://arxiv.org/abs/{pid}",
                    },
                )
            )
    else:
        data = (await http.get(f"{HF_API}/models", params={"sort": "trendingScore", "limit": 30})).json()
        for m in data:
            mid = m.get("id") or m.get("modelId")
            if not mid:
                continue
            out.append(
                RawEntry(
                    external_id=f"hf-model:{mid}",
                    url=f"https://huggingface.co/{mid}",
                    title=f"Trending model: {mid}",
                    published_at=_iso(m.get("createdAt")),
                    summary=f"{m.get('pipeline_tag') or 'model'} on Hugging Face; likes {m.get('likes', 0)}, "
                    f"downloads {m.get('downloads', 0)}.",
                    content_type_hint="release",
                    signal_meta={"hf_likes": m.get("likes", 0), "hf_trending": m.get("trendingScore", 0)},
                )
            )
    return FetchResult(out)


@adapter("github")
async def github_releases(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    """Watched-repo releases via public releases.atom feeds (no API quota)."""
    out: list[RawEntry] = []
    for repo in spec.params.get("repos", []):
        r = await http.get(f"https://github.com/{repo}/releases.atom")
        if r.status_code != 200:
            continue
        for e in parse_feed(r.content, "release")[:10]:
            e.title = f"{repo} {e.title}" if repo.split("/")[-1].lower() not in e.title.lower() else e.title
            e.raw["repo"] = repo
            out.append(e)
    return FetchResult(out)


_STARS = re.compile(r"([\d,]+)\s+stars?\s+(?:today|this week|this month)")


def parse_trending(html: str, since: str = "daily") -> list[RawEntry]:
    doc = lxml.html.fromstring(html)
    out: list[RawEntry] = []
    for row in doc.xpath("//article[contains(concat(' ', normalize-space(@class), ' '), ' Box-row ')]"):
        a = row.xpath(".//h2//a")
        if not a:
            continue
        repo = a[0].get("href", "").strip("/")
        desc_el = row.xpath(".//p")
        desc = desc_el[0].text_content().strip() if desc_el else ""
        m = _STARS.search(row.text_content())
        stars = int(m.group(1).replace(",", "")) if m else 0
        day = datetime.now(UTC).strftime("%Y%m%d")
        out.append(
            RawEntry(
                external_id=f"gh-trending:{repo}:{day}",
                url=f"https://github.com/{repo}",
                title=f"{repo}: {desc}" if desc else repo,
                published_at=datetime.now(UTC),
                summary=desc,
                content_type_hint="repo",
                signal_meta={"gh_stars_period": stars, "gh_trending_since": since},
            )
        )
    return out


@adapter("github_trending")
async def github_trending(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    since = spec.params.get("since", "daily")
    out: list[RawEntry] = []
    for lang in spec.params.get("languages", ["python"]):
        r = await http.get(f"https://github.com/trending/{lang}", params={"since": since}, html=True)
        r.raise_for_status()
        out.extend(parse_trending(r.text, since))
    return FetchResult(out)


@adapter("reddit")
async def reddit(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    s = get_settings()
    if not (s.reddit_client_id and s.reddit_client_secret):
        raise AdapterNotConfigured("Reddit needs SIGNAL_REDDIT_CLIENT_ID/SECRET (official API only)")
    tok = await http.post(
        "https://www.reddit.com/api/v1/access_token",
        data={"grant_type": "client_credentials"},
        auth=(s.reddit_client_id, s.reddit_client_secret),
    )
    tok.raise_for_status()
    h = {"authorization": f"bearer {tok.json()['access_token']}"}
    out: list[RawEntry] = []
    for sub in spec.params.get("subreddits", []):
        r = await http.get(
            f"https://oauth.reddit.com/r/{sub}/top", params={"t": "day", "limit": 25}, headers=h
        )
        for c in r.json().get("data", {}).get("children", []):
            d = c["data"]
            out.append(
                RawEntry(
                    external_id=f"reddit:{d['id']}",
                    url=d.get("url_overridden_by_dest") or f"https://www.reddit.com{d['permalink']}",
                    title=d["title"],
                    published_at=datetime.fromtimestamp(d["created_utc"], UTC),
                    author=d.get("author"),
                    summary=d.get("selftext", "")[:4000],
                    content_type_hint="post",
                    signal_meta={
                        "reddit_score": d.get("score", 0),
                        "reddit_comments": d.get("num_comments", 0),
                        "subreddit": sub,
                        "permalink": f"https://www.reddit.com{d['permalink']}",
                    },
                )
            )
    return FetchResult(out)


@adapter("producthunt")
async def producthunt(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    s = get_settings()
    if not s.producthunt_token:
        raise AdapterNotConfigured("Product Hunt needs SIGNAL_PRODUCTHUNT_TOKEN")
    q = "{ posts(first: 30, order: RANKING) { edges { node { id name tagline url votesCount createdAt website } } } }"
    r = await http.post(
        "https://api.producthunt.com/v2/api/graphql",
        json={"query": q},
        headers={"authorization": f"Bearer {s.producthunt_token}"},
    )
    r.raise_for_status()
    out = []
    for edge in r.json()["data"]["posts"]["edges"]:
        n = edge["node"]
        out.append(
            RawEntry(
                external_id=f"ph:{n['id']}",
                url=n.get("website") or n["url"],
                title=f"{n['name']}: {n['tagline']}",
                published_at=_iso(n.get("createdAt")),
                summary=n["tagline"],
                content_type_hint="launch",
                signal_meta={"ph_votes": n.get("votesCount", 0), "ph_url": n["url"]},
            )
        )
    return FetchResult(out)


@adapter("x")
async def x_lists(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    s = get_settings()
    if not s.x_bearer_token or not spec.params.get("list_id"):
        raise AdapterNotConfigured("X needs official API access (SIGNAL_X_BEARER_TOKEN) and a list_id")
    r = await http.get(
        f"https://api.x.com/2/lists/{spec.params['list_id']}/tweets",
        params={"max_results": 100, "tweet.fields": "created_at,author_id,public_metrics"},
        headers={"authorization": f"Bearer {s.x_bearer_token}"},
    )
    r.raise_for_status()
    out = []
    for t in r.json().get("data", []):
        out.append(
            RawEntry(
                external_id=f"x:{t['id']}",
                url=f"https://x.com/i/web/status/{t['id']}",
                title=t["text"][:120],
                published_at=_iso(t.get("created_at")),
                summary=t["text"],
                content_type_hint="post",
                signal_meta=t.get("public_metrics", {}),
            )
        )
    return FetchResult(out)


IMAP_LOOKBACK_DAYS = 7
# Mailboxes SIGNAL refuses to open: newsletters must arrive in their own label so personal mail is never read.
_PERSONAL_BOXES = ("INBOX", "[GMAIL]", "[GOOGLE MAIL]", "SENT", "DRAFTS", "ARCHIVE", "ALL MAIL")


def imap_mailbox(url: str) -> str:
    """The one mailbox (Gmail label) SIGNAL may read. It must be named explicitly and never be the inbox or a
    system folder: a Gmail filter puts newsletters under that label, and nothing else is ever opened."""
    box = unquote(urlsplit(url).path or "").strip("/")
    if not box or box.upper().startswith(_PERSONAL_BOXES):
        raise AdapterNotConfigured(
            "SIGNAL_IMAP_URL must name a newsletter-only label, e.g. imaps://you%40gmail.com:app-password@"
            "imap.gmail.com/SIGNAL (the inbox and system folders are never read)"
        )
    return box


# ---------- digest newsletters → one entry per story (GOALS plan step 1) ----------
DIGEST_MIN_STORIES = 4  # fewer linked headlines with summaries than this: a prose newsletter, kept whole
_NOT_A_STORY = re.compile(
    r"unsubscribe|advertis|sponsor|sign up|subscribe|view online|read online|manage your|preferences|refer|"
    r"apply here|privacy|terms of|powered by|read more|click here|track your|jobs@|create your own role|"
    r"read the full|full article|full story|reminder|register|rsvp|book your|get tickets|learn more",
    re.I,
)
_READ_TIME = re.compile(r"\s*\((\d+\s+minute read|github repo|website|podcast|video)\)\s*$", re.I)
_BLOCKS = {"p", "div", "td", "li", "section", "article", "tr", "h1", "h2", "h3", "h4"}
MAX_STORY_BLOCK = 1200  # chars: a block longer than this is a whole section or email, not one story
_LEAD = re.compile(r"^[^\w]+")  # bullets, emoji, arrows before a headline


def _tracked_target(href: str) -> str:
    """The real article URL behind a newsletter tracking link, when it is recoverable: TLDR-style
    `…/CL0/<url-encoded target>/…` paths and `?url=` / `?u=` / `?redirect=` query parameters. Else the link itself."""
    from urllib.parse import parse_qs

    if "/CL0/" in href:
        enc = href.split("/CL0/", 1)[1].split("/", 1)[0]
        target = unquote(enc)
        if target.startswith(("http://", "https://")):
            return target
    q = parse_qs(urlsplit(href).query)
    for key in ("url", "u", "redirect", "target"):
        for v in q.get(key, []):
            if v.startswith(("http://", "https://")):
                return v
    return href


def split_digest(html: str, mid: str, sender: str, date: datetime | None) -> list[RawEntry]:
    """Split a headline digest (each story = a linked headline + a short summary, e.g. TLDR, Hacker Newsletter)
    into one RawEntry per story, pointing at the real article. Sponsors, ads and footer links are skipped. Returns []
    for prose newsletters (fewer than DIGEST_MIN_STORIES headline+summary pairs), which are then kept whole."""
    if "<a" not in html.lower():
        return []
    try:
        doc = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return []
    found: dict[str, RawEntry] = {}
    for a in doc.iter("a"):
        title = " ".join(a.text_content().split())
        href = (a.get("href") or "").strip()
        if (
            not (20 <= len(title) <= 200)
            or _NOT_A_STORY.search(title)
            or not href.startswith(("http://", "https://"))
        ):
            continue
        block = a.getparent()
        while block is not None and block.tag not in _BLOCKS:
            block = block.getparent()
        context = " ".join(block.text_content().split()) if block is not None else ""
        if _NOT_A_STORY.search(context[:300]) and "sponsor" in context[:300].lower():
            continue
        # A digest headline opens its own block; a link inside running text is not a story.
        if len(context) > MAX_STORY_BLOCK or not _LEAD.sub("", context).startswith(_LEAD.sub("", title)[:20]):
            continue
        summary = context.replace(title, "", 1).strip(" -–—:·|")
        if len(summary) < 40 or any(e.summary == summary[:800] for e in found.values()):
            continue
        url = _tracked_target(href)
        if url in found:
            continue
        clean = _READ_TIME.sub("", title).strip()
        found[url] = RawEntry(
            external_id=f"email:{mid}:{hashlib.sha256(url.encode()).hexdigest()[:12]}",
            url=url,
            title=clean,
            published_at=date,
            author=sender or None,
            summary=summary[:800],
            content_type_hint="article",
            signal_meta={"via_newsletter": sender},
        )
    return list(found.values()) if len(found) >= DIGEST_MIN_STORIES else []


def imap_cursor(cursor: str | None) -> tuple[int, int] | None:
    """(UIDVALIDITY, last UID) from a stored cursor "imap:<validity>:<uid>", or None."""
    if not cursor or not cursor.startswith("imap:"):
        return None
    try:
        _, validity, uid = cursor.split(":")
        return int(validity), int(uid)
    except ValueError:
        return None


def _imap_fetch(
    url: str, limit: int = 50, now: datetime | None = None, cursor: str | None = None
) -> tuple[list[RawEntry], str | None]:
    """New newsletters since the stored cursor, and the cursor to store after them.

    IMAP UIDs only grow within one UIDVALIDITY, so "UID > last" is exact: a run never re-reads a mail it already
    read, and nothing is skipped (oldest first, `limit` per run, the rest next run). The cursor is saved by ingest
    in the same transaction as the items, so a failed run doesn't move it. The first run (or a reset mailbox, new
    UIDVALIDITY) starts from the last IMAP_LOOKBACK_DAYS days, newest `limit`."""
    u = urlsplit(url)
    box = imap_mailbox(url)
    conn = (
        imaplib.IMAP4_SSL(u.hostname or "", u.port or 993)
        if u.scheme == "imaps"
        else imaplib.IMAP4(u.hostname or "", u.port or 143)
    )
    try:
        conn.login(unquote(u.username or ""), unquote(u.password or ""))
        # Read-only (EXAMINE): SIGNAL never marks, moves or deletes anything in the mailbox.
        typ, _ = conn.select('"' + box.replace('"', "") + '"', readonly=True)
        if typ != "OK":
            raise AdapterNotConfigured(f"mailbox '{box}' not found: create the Gmail label and filter first")
        _, vdata = conn.response("UIDVALIDITY")
        validity = int(vdata[0]) if vdata and vdata[0] else 0
        prev = imap_cursor(cursor)
        if prev and prev[0] == validity:
            last = prev[1]
            _, data = conn.uid("SEARCH", "UID", f"{last + 1}:*")
            # "n:*" always matches the newest mail, even when n is past it: keep only UIDs above the cursor.
            uids = sorted(int(x) for x in (data[0].split() if data and data[0] else []) if int(x) > last)[
                :limit
            ]
        else:
            last = 0
            since = ((now or datetime.now(UTC)) - timedelta(days=IMAP_LOOKBACK_DAYS)).strftime("%d-%b-%Y")
            _, data = conn.uid("SEARCH", "SINCE", since)
            uids = sorted(int(x) for x in (data[0].split() if data and data[0] else []))[-limit:]
        out: list[RawEntry] = []
        for uid in uids:
            _, msg_data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
            raw = msg_data[0][1] if msg_data and isinstance(msg_data[0], tuple) else b""
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            body = msg.get_body(preferencelist=("html", "plain"))
            content = body.get_content() if body else ""
            date = parsedate_to_datetime(msg["date"]) if msg["date"] else None
            mid = (msg["message-id"] or f"imap:{validity}:{uid}").strip().strip("<>")
            stories = split_digest(str(content), mid, str(msg["from"] or ""), date)
            if stories:  # a headline digest (TLDR and similar): one entry per story, not one per email
                out.extend(stories)
                continue
            out.append(
                RawEntry(
                    external_id=f"email:{mid}",
                    url=f"mid:{mid}",
                    title=str(msg["subject"] or "(no subject)"),
                    published_at=date,
                    author=str(msg["from"] or ""),
                    content_html=str(content),
                    content_type_hint="newsletter",
                )
            )
        newest = max(uids, default=last)
        return out, (f"imap:{validity}:{newest}" if validity else cursor)
    finally:
        with contextlib.suppress(Exception):
            conn.logout()


@adapter("email_in")
async def email_in(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    url = get_settings().imap_url
    if not url:
        raise AdapterNotConfigured("email_in needs SIGNAL_IMAP_URL (imaps://user:app-password@host/LABEL)")
    entries, cursor = await asyncio.to_thread(_imap_fetch, url, 50, None, spec.etag)
    return FetchResult(entries, etag=cursor)


# ---------- social inbox (X / Instagram via OpenCLI on the host, ADR-032) ----------
SOCIAL_PLATFORMS = ("x", "instagram")


def _pick(row: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = row.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _name(v: Any) -> str:
    if isinstance(v, dict):
        v = _pick(v, "screen_name", "username", "handle", "name")
    return str(v or "").lstrip("@").strip()


def _when(v: Any) -> datetime | None:
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 1e12 else v, UTC)
    if not isinstance(v, str) or not v.strip():
        return None
    with contextlib.suppress(ValueError, TypeError):
        return parsedate_to_datetime(v)  # X's "Wed Nov 26 10:00:00 +0000 2026"
    return _iso(v)


def _media_note(row: dict[str, Any]) -> str:
    """What media a post carries, so the analysis knows what it could not see (ADR-040)."""
    if not row.get("has_media"):
        return ""
    urls = [str(u) for u in (row.get("media_urls") or []) if u]
    durations = [d for d in (row.get("media_durations") or []) if isinstance(d, (int, float))]
    videos = [d for d in durations if d > 0] or [0 for u in urls if ".mp4" in u or "video" in u]
    images = max(0, len(urls) - len(videos))
    parts = []
    if videos:
        secs = [int(d / 1000) for d in videos if d]
        length = f" ({secs[0] // 60}:{secs[0] % 60:02d})" if len(videos) == 1 and secs else ""
        parts.append(f"{len(videos)} video{'s' if len(videos) > 1 else ''}{length}")
    if images:
        parts.append(f"{images} image{'s' if images > 1 else ''}")
    if not parts:
        parts.append("media")
    return "Media: " + " and ".join(parts) + " (not viewed by SIGNAL: only the caption is known)"


def social_entry(platform: str, row: dict[str, Any]) -> RawEntry | None:
    """One OpenCLI row -> RawEntry. Field names vary between OpenCLI versions, so several are tried; rows without
    text or an id, and promoted posts, are dropped."""
    if row.get("promoted") or row.get("is_ad") or row.get("ad"):
        return None
    text = str(_pick(row, "text", "full_text", "content", "caption", "title", "description") or "").strip()
    author = _name(_pick(row, "author", "screen_name", "username", "user", "owner", "handle"))
    url = str(_pick(row, "url", "link", "permalink") or "")
    if platform == "x":
        pid = (
            str(_pick(row, "id", "tweet_id", "rest_id", "id_str") or "") or url.rstrip("/").rsplit("/", 1)[-1]
        )
        if not url and pid:
            url = f"https://x.com/{author or 'i/web'}/status/{pid}"
    else:
        pid = str(_pick(row, "shortcode", "code", "id", "pk") or "")
        if not url and pid:
            url = f"https://www.instagram.com/p/{pid}/"
        elif not url and author and text:
            # OpenCLI's saved/user rows carry no post id: a stable id from author + caption, linked to the profile.
            pid = hashlib.sha256(f"{author}\n{text}".encode()).hexdigest()[:16]
            url = f"https://www.instagram.com/{author}/?p={pid}"
    if not text or not pid or not url.startswith(("http://", "https://")):
        return None
    links = [str(x) for x in (row.get("urls") or row.get("links") or []) if isinstance(x, str)]
    extra = []
    quoted = row.get("quoted_tweet")
    if isinstance(quoted, dict):
        quoted = _pick(quoted, "text", "full_text")
    if isinstance(quoted, str) and quoted.strip():
        extra.append("Quoting: " + quoted.strip())
    media = _media_note(row)
    if media:
        extra.append(media)
    card = row.get("card")
    if isinstance(card, dict):
        card_txt = " — ".join(str(v) for v in (card.get("title"), card.get("description")) if v)
        if card.get("url"):
            links.append(str(card["url"]))
        if card_txt:
            extra.append("Link card: " + card_txt)
    summary = "\n\n".join([text, *extra] + (["Links: " + " ".join(links)] if links else []))
    meta: dict[str, Any] = {
        k: row[k] for k in ("likes", "retweets", "replies", "views", "comments", "bookmarks") if k in row
    }
    first = text.splitlines()[0]
    return RawEntry(
        external_id=f"{platform}:{pid}",
        url=url,
        title=(f"@{author}: " if author else "") + (first[:117] + "…" if len(first) > 118 else first),
        published_at=_when(_pick(row, "created_at", "time", "date", "timestamp", "taken_at")),
        author=author or None,
        summary=summary,
        content_type_hint="post",
        signal_meta={"platform": platform, **meta},
    )


def drop_cursor(cursor: str | None) -> str:
    return cursor[5:] if cursor and cursor.startswith("drop:") else ""


def read_social_inbox(platform: str, root: Path, after: str = "") -> tuple[list[RawEntry], str]:
    """Drop files written after `after` (file names start with a sortable UTC timestamp), and the newest name.
    A drop is read once: the cursor is saved with the items, so the next fetch skips it."""
    out: dict[str, RawEntry] = {}
    newest = after
    for f in sorted((root / platform).glob("*.json")):
        if f.name <= after:
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        newest = max(newest, f.name)
        rows = doc.get("rows", []) if isinstance(doc, dict) else doc
        for row in rows if isinstance(rows, list) else []:
            e = social_entry(platform, row) if isinstance(row, dict) else None
            if e:
                out[e.external_id] = e
    return list(out.values()), newest


@adapter("social_inbox")
async def social_inbox(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    platform = str(spec.params.get("platform", ""))
    if platform not in SOCIAL_PLATFORMS:
        raise AdapterNotConfigured(f"social_inbox needs platform: one of {', '.join(SOCIAL_PLATFORMS)}")
    root = get_settings().data_dir / "inbox" / "social"
    if not (root / platform).is_dir():
        raise AdapterNotConfigured(
            f"no {platform} drops yet: run scripts/social_collect.py on Windows (ADR-032)"
        )
    entries, newest = await asyncio.to_thread(read_social_inbox, platform, root, drop_cursor(spec.etag))
    return FetchResult(entries, etag=f"drop:{newest}" if newest else spec.etag)


@adapter("capture", "jobs")
async def not_fetched(spec: SourceSpec, http: PoliteClient) -> FetchResult:
    """Capture items arrive via POST /capture; job feeds are phase 2."""
    return FetchResult([])
