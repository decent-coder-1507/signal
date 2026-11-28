"""Personal sources (ADR-032): the newsletter label over read-only IMAP, and X / Instagram drops from OpenCLI."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from signal_core.sources import adapters
from signal_core.sources.adapters import imap_mailbox, read_social_inbox, social_entry
from signal_core.sources.base import AdapterNotConfigured


def mail(uid: int) -> bytes:
    return (
        f"Message-ID: <issue-{uid}@news.example>\r\nFrom: AI Weekly <hi@news.example>\r\n"
        f"Subject: Issue {uid}: agents in production\r\nDate: Wed, 26 Nov 2026 07:00:00 +0000\r\n"
        "Content-Type: text/html\r\n\r\n<p>Three teams shipped eval harnesses.</p>"
    ).encode()


class FakeIMAP:
    """A label holding mails with UIDs `uids` under UIDVALIDITY `validity` (class attributes per test)."""

    calls: list[tuple[str, Any]] = []
    uids: list[int] = [42]
    validity = 7

    def __init__(self, host: str, port: int) -> None:
        self.calls.append(("connect", host))

    def login(self, user: str, pw: str) -> None:
        self.calls.append(("login", user))

    def select(self, box: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.calls.append(("select", (box, readonly)))
        return ("OK", [b"1"]) if box == '"SIGNAL"' else ("NO", [b"no such mailbox"])

    def response(self, code: str) -> tuple[str, list[bytes]]:
        return code, [str(self.validity).encode()]

    def uid(self, command: str, *args: Any) -> tuple[str, list[Any]]:
        if command == "SEARCH":
            criteria = args
            self.calls.append(("search", criteria))
            if criteria[0] == "UID":  # "n:*" also matches the newest mail, like a real server
                lo = int(criteria[1].split(":")[0])
                hits = [u for u in self.uids if u >= lo] or self.uids[-1:]
            else:
                hits = self.uids
            return "OK", [" ".join(map(str, hits)).encode()]
        self.calls.append(("fetch", args[1]))
        return "OK", [(b"1 (BODY[] {1}", mail(int(args[0])))]

    def logout(self) -> None:
        pass


@pytest.mark.parametrize(
    "url",
    [
        "imaps://me%40gmail.com:pw@imap.gmail.com/INBOX",
        "imaps://me%40gmail.com:pw@imap.gmail.com/",
        "imaps://me%40gmail.com:pw@imap.gmail.com",
        "imaps://me%40gmail.com:pw@imap.gmail.com/%5BGmail%5D/All%20Mail",
        "imaps://me%40gmail.com:pw@imap.gmail.com/[Gmail]/Sent Mail",
    ],
)
def test_personal_mailboxes_are_refused(url: str) -> None:
    with pytest.raises(AdapterNotConfigured):
        imap_mailbox(url)


def test_newsletter_label_is_read_only_and_never_marks_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeIMAP.calls, FakeIMAP.uids, FakeIMAP.validity = [], [42], 7
    monkeypatch.setattr(adapters.imaplib, "IMAP4_SSL", FakeIMAP)
    out, cursor = adapters._imap_fetch(
        "imaps://me%40gmail.com:app-pw@imap.gmail.com/SIGNAL", now=datetime(2026, 11, 28, tzinfo=UTC)
    )
    assert ("login", "me@gmail.com") in FakeIMAP.calls
    assert ("select", ('"SIGNAL"', True)) in FakeIMAP.calls  # EXAMINE, not SELECT
    assert ("fetch", "(BODY.PEEK[])") in FakeIMAP.calls  # PEEK never sets \\Seen
    assert ("search", ("SINCE", "21-Nov-2026")) in FakeIMAP.calls  # first run: last 7 days
    assert [e.external_id for e in out] == ["email:issue-42@news.example"] and cursor == "imap:7:42"
    assert out[0].content_type_hint == "newsletter" and "eval harnesses" in out[0].content_html


def test_each_run_reads_only_mail_after_the_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapters.imaplib, "IMAP4_SSL", FakeIMAP)
    url = "imaps://me%40gmail.com:pw@imap.gmail.com/SIGNAL"
    FakeIMAP.calls, FakeIMAP.uids, FakeIMAP.validity = [], [40, 41, 42], 7
    out, cursor = adapters._imap_fetch(url, cursor="imap:7:41")
    assert ("search", ("UID", "42:*")) in FakeIMAP.calls
    assert [e.title for e in out] == ["Issue 42: agents in production"] and cursor == "imap:7:42"
    # Nothing new: the server's "43:*" still returns the newest mail (42); it is not read again.
    FakeIMAP.calls = []
    out, cursor = adapters._imap_fetch(url, cursor="imap:7:42")
    assert out == [] and cursor == "imap:7:42" and not [c for c in FakeIMAP.calls if c[0] == "fetch"]
    # A backlog larger than one run's limit is read oldest first; the rest comes next run, nothing skipped.
    FakeIMAP.uids = list(range(43, 50))
    out, cursor = adapters._imap_fetch(url, limit=3, cursor="imap:7:42")
    assert [e.title.split(":")[0] for e in out] == [
        "Issue 43",
        "Issue 44",
        "Issue 45",
    ] and cursor == "imap:7:45"


def test_a_reset_mailbox_starts_over_from_the_lookback(monkeypatch: pytest.MonkeyPatch) -> None:
    # A new UIDVALIDITY means old UIDs mean nothing: fall back to the last 7 days (items still dedupe).
    monkeypatch.setattr(adapters.imaplib, "IMAP4_SSL", FakeIMAP)
    FakeIMAP.calls, FakeIMAP.uids, FakeIMAP.validity = [], [3], 9
    _, cursor = adapters._imap_fetch("imaps://me%40gmail.com:pw@imap.gmail.com/SIGNAL", cursor="imap:7:42")
    assert any(c[0] == "search" and c[1][0] == "SINCE" for c in FakeIMAP.calls) and cursor == "imap:9:3"


def test_missing_label_is_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapters.imaplib, "IMAP4_SSL", FakeIMAP)
    with pytest.raises(AdapterNotConfigured, match="create the Gmail label"):
        adapters._imap_fetch("imaps://me%40gmail.com:pw@imap.gmail.com/Newsletters")


def test_x_rows_map_to_posts_and_drop_ads() -> None:
    e = social_entry(
        "x",
        {
            "id": "1861",
            "author": "karpathy",
            "text": "New post on eval harnesses for agents\nmore",
            "created_at": "Wed Nov 26 10:00:00 +0000 2026",
            "likes": 900,
            "urls": ["https://karpathy.example/evals"],
        },
    )
    assert e and e.external_id == "x:1861" and e.url == "https://x.com/karpathy/status/1861"
    assert e.title == "@karpathy: New post on eval harnesses for agents"
    assert e.published_at == datetime(2026, 11, 26, 10, tzinfo=UTC)
    assert "https://karpathy.example/evals" in e.summary and e.signal_meta["likes"] == 900
    assert social_entry("x", {"id": "9", "text": "Buy now", "promoted": True}) is None
    assert social_entry("x", {"id": "9", "text": ""}) is None


def test_instagram_rows_use_shortcode_urls() -> None:
    e = social_entry(
        "instagram", {"shortcode": "Cxyz", "user": {"username": "ml.daily"}, "caption": "RAG tip"}
    )
    assert e and e.url == "https://www.instagram.com/p/Cxyz/" and e.author == "ml.daily"
    # OpenCLI `instagram saved` rows have no id or url: stable id from author + caption, linked to the profile.
    a = social_entry("instagram", {"index": 1, "user": "ml.daily", "caption": "Eval tip", "type": "reel"})
    b = social_entry("instagram", {"index": 7, "user": "ml.daily", "caption": "Eval tip", "type": "reel"})
    assert (
        a
        and b
        and a.external_id == b.external_id
        and a.url.startswith("https://www.instagram.com/ml.daily/?p=")
    )


def test_x_quoted_tweets_and_link_cards_reach_the_text() -> None:
    e = social_entry(
        "x",
        {
            "id": "5",
            "author": "a",
            "text": "This.",
            "quoted_tweet": {"text": "Claude Code adds hooks"},
            "card": {"url": "https://blog.example/hooks", "title": "Hooks guide"},
        },
    )
    assert e and "Quoting: Claude Code adds hooks" in e.summary and "https://blog.example/hooks" in e.summary


def test_inbox_reads_every_drop_and_dedupes(tmp_path: Path) -> None:
    d = tmp_path / "x"
    d.mkdir()
    row = {"id": "1", "author": "a", "text": "hello agents"}
    (d / "20261128-0100-timeline.json").write_text(json.dumps({"rows": [row]}), encoding="utf-8")
    (d / "20261128-0300-bookmarks.json").write_text(
        json.dumps({"rows": [row, {"id": "2", "text": "b"}]}), "utf-8"
    )
    (d / "broken.json").write_text("{not json", encoding="utf-8")
    entries, newest = read_social_inbox("x", tmp_path)
    assert (
        sorted(e.external_id for e in entries) == ["x:1", "x:2"] and newest == "20261128-0300-bookmarks.json"
    )  # unreadable file is not a cursor


def test_social_drops_are_read_once(tmp_path: Path) -> None:
    d = tmp_path / "x"
    d.mkdir()
    (d / "20261128-010000-following.json").write_text(
        json.dumps({"rows": [{"id": "1", "text": "a"}]}), "utf-8"
    )
    entries, newest = read_social_inbox("x", tmp_path)
    assert [e.external_id for e in entries] == ["x:1"] and newest == "20261128-010000-following.json"
    assert read_social_inbox("x", tmp_path, newest) == ([], newest)  # same drop: nothing re-read
    (d / "20261128-030000-following.json").write_text(
        json.dumps({"rows": [{"id": "2", "text": "b"}]}), "utf-8"
    )
    entries, newest = read_social_inbox("x", tmp_path, newest)
    assert [e.external_id for e in entries] == ["x:2"] and newest == "20261128-030000-following.json"


TLDR_LIKE = """<html><body>
<a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Ftldr.tech%2Fdevops/1/x">Sign Up</a> | <a href="https://t/adv">Advertise</a>
<div><a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fbuildkite.com%2Fci/1/x">What do Cursor and OpenAI have in common?</a>
 (Sponsor) Buildkite, the CI orchestration platform for AI, runs your pipelines at any scale.</div>
<div><a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fkubernetes.io%2Fblog%2Fk138%3Futm_source%3Dtldr/1/x">Kubernetes v1.38 Sneak Peek (5 minute read)</a><br>
 Kubernetes v1.38 is expected to change how kubelets obtain their cgroup driver and more.</div>
<div><a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Ffly.io%2Fblog%2Fagents/1/x">Holding the Door for Agents (8 minute read)</a><br>
 Agents now perform at least 55% of deployments to Fly.io, and bots recently surpassed humans.</div>
<div><a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fblog.cloudflare.com%2Fdns/1/x">Probing DNS at Cloudflare (9 minute read)</a><br>
 A scheduling bug left DNS record changes unpublished for hours while Cloudflare's checks stayed green.</div>
<div><a href="https://tracking.tldrnewsletter.com/CL0/https:%2F%2Fgithub.com%2Fmvanh%2Flast30/1/x">Last30days-skill (GitHub Repo)</a><br>
 Last30days-skill is an AI agent that researches topics across Reddit, X and YouTube for you.</div>
<p>If you have any comments or feedback, just respond. <a href="https://t/unsub">unsubscribe</a></p>
</body></html>"""


def test_headline_digest_splits_into_stories_with_real_links() -> None:
    from signal_core.sources.adapters import split_digest

    out = split_digest(TLDR_LIKE, "m1@tldr", "TLDR DevOps <dan@tldrnewsletter.com>", None)
    titles = [e.title for e in out]
    assert titles == [
        "Kubernetes v1.38 Sneak Peek",
        "Holding the Door for Agents",
        "Probing DNS at Cloudflare",
        "Last30days-skill",
    ]  # sponsor, sign-up, advertise and unsubscribe links are not stories
    k8s = out[0]
    assert k8s.url == "https://kubernetes.io/blog/k138?utm_source=tldr"  # the real article, not the tracker
    assert "cgroup driver" in k8s.summary and k8s.external_id.startswith("email:m1@tldr:")
    assert len({e.external_id for e in out}) == 4


def test_prose_newsletter_stays_whole() -> None:
    from signal_core.sources.adapters import split_digest

    prose = (
        "<p>This week <a href='https://link.mail.beehiiv.com/v2/c/abc'>Tasks in Gemini free in India</a> means anyone"
        " with Gmail gets an agent. Also <a href='https://x/y'>Read more</a></p>"
    )
    assert split_digest(prose, "m2", "Mindstream", None) == []
