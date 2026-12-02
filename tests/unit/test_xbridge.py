"""ADR-037: the server asks the laptop's X watcher for a read (cooldown permitting) via the shared data folder."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from signal_core.radar import xbridge
from signal_core.settings import get_settings


@pytest.fixture
def inbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    d = tmp_path / "inbox" / "social"
    d.mkdir(parents=True)
    return d


def test_x_is_requested_only_outside_the_cooldown(inbox: Path) -> None:
    now = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
    assert xbridge.request_x(now)  # never read: due
    assert json.loads((inbox / "request.json").read_text())["requested_at"] == now.isoformat()
    (inbox / "status.json").write_text(json.dumps({"at": (now - timedelta(minutes=30)).isoformat()}))
    assert not xbridge.request_x(now)  # read 30 min ago: inside the 90-min cooldown
    (inbox / "status.json").write_text(json.dumps({"at": (now - timedelta(minutes=120)).isoformat()}))
    assert xbridge.request_x(now)


def test_watcher_heartbeat(inbox: Path) -> None:
    now = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
    assert not xbridge.watcher_alive(now)
    (inbox / "watcher.json").write_text(json.dumps({"beat": (now - timedelta(seconds=40)).isoformat()}))
    assert xbridge.watcher_alive(now)
    (inbox / "watcher.json").write_text(json.dumps({"beat": (now - timedelta(minutes=5)).isoformat()}))
    assert not xbridge.watcher_alive(now)
