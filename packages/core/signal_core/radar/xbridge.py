"""Bridge to the X watcher on the laptop (ADR-037): the server asks for an X read by writing a request file in the
shared data folder; the watcher (scripts/social_collect.py --watch, started at logon) runs the pass and reports
progress. No browser link or prompt; X is read only when you press Refresh, at most every cooldown_minutes."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from signal_core.settings import get_settings

WATCHER_ALIVE_WITHIN = timedelta(minutes=2)  # the watcher writes a heartbeat every 30 s


def inbox() -> Path:
    return get_settings().data_dir / "inbox" / "social"


def _json(name: str) -> dict[str, Any] | None:
    try:
        doc = json.loads((inbox() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def cooldown_minutes() -> int:
    try:
        import yaml

        cfg = yaml.safe_load((get_settings().config_dir / "social.yaml").read_text(encoding="utf-8"))
        return int(cfg.get("cooldown_minutes", 90))
    except (OSError, ValueError, AttributeError):
        return 90


def x_due(now: datetime) -> bool:
    last = (_json("status.json") or {}).get("at")
    if not last:
        return True
    return now - datetime.fromisoformat(last) >= timedelta(minutes=cooldown_minutes())


def watcher_alive(now: datetime) -> bool:
    beat = (_json("watcher.json") or {}).get("beat")
    return isinstance(beat, str) and now - datetime.fromisoformat(beat) < WATCHER_ALIVE_WITHIN


def request_x(now: datetime | None = None) -> bool:
    """Ask the watcher for one X read if X is due (cooldown). Returns whether a read was requested."""
    now = now or datetime.now(UTC)
    if not x_due(now):
        return False
    d = inbox()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "request.json.tmp"
    tmp.write_text(json.dumps({"requested_at": now.isoformat()}), encoding="utf-8")
    tmp.replace(d / "request.json")
    return True
