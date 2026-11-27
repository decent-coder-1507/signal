"""Personal sources (ADR-032): the newsletter label over read-only IMAP, and X / Instagram drops from OpenCLI."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from signal_core.sources import adapters
from signal_core.sources.adapters import imap_mailbox, read_social_inbox, social_entry
from signal_core.sources.base import AdapterNotConfigured

NEWSLETTER = (
    b"Message-ID: <issue-42@news.example>\r\nFrom: AI Weekly <hi@news.example>\r\n"
    b"Subject: Issue 42: agents in production\r\nDate: Wed, 26 Nov 2026 07:00:00 +0000\r\n"
    b"Content-Type: text/html\r\n\r\n<p>Three teams shipped eval harnesses.</p>"
)


class FakeIMAP:
    calls: list[tuple[str, Any]] = []

    def __init__(self, host: str, port: int) -> None:
        self.calls.append(("connect", host))

    def login(self, user: str, pw: str) -> None:
        self.calls.append(("login", user))

    def select(self, box: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.calls.append(("select", (box, readonly)))
        return ("OK", [b"1"]) if box == '"SIGNAL"' else ("NO", [b"no such mailbox"])

    def search(self, charset: Any, *criteria: str) -> tuple[str, list[bytes]]:
        self.calls.append(("search", criteria))
        return "OK", [b"1"]

    def fetch(self, num: bytes, what: str) -> tuple[str, list[Any]]:
        self.calls.append(("fetch", what))
        return "OK", [(b"1 (BODY[] {1}", NEWSLETTER)]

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
    FakeIMAP.calls = []
    monkeypatch.setattr(adapters.imaplib, "IMAP4_SSL", FakeIMAP)
    out = adapters._imap_fetch(
        "imaps://me%40gmail.com:app-pw@imap.gmail.com/SIGNAL", now=datetime(2026, 11, 28, tzinfo=UTC)
    )
    assert ("login", "me@gmail.com") in FakeIMAP.calls
    assert ("select", ('"SIGNAL"', True)) in FakeIMAP.calls  # EXAMINE, not SELECT
    assert ("fetch", "(BODY.PEEK[])") in FakeIMAP.calls  # PEEK never sets \Seen
    assert ("search", ("SINCE", "21-Nov-2026")) in FakeIMAP.calls
    assert [e.external_id for e in out] == ["email:issue-42@news.example"]
    assert out[0].content_type_hint == "newsletter" and "eval harnesses" in out[0].content_html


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
    assert sorted(e.external_id for e in read_social_inbox("x", tmp_path)) == ["x:1", "x:2"]
