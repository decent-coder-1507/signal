"""Host-side social collector (ADR-032). Runs on Windows, next to your Chrome.

SIGNAL runs headless in Docker and never sees your browser or its logins. This script runs the read-only
OpenCLI commands in config/social.yaml (OpenCLI drives your already-logged-in Chrome through its Browser
Bridge extension) and writes each result to data/inbox/social/<platform>/<stamp>-<job>.json, which the
`social_inbox` sources ingest. No cookies or passwords are read, copied or stored. Nothing is ever posted.

    python scripts/social_collect.py            # one collection pass (what the scheduled task runs)
    python scripts/social_collect.py --force    # ignore quiet hours
    python scripts/social_collect.py --install  # register the hidden Windows task "SIGNAL-social"

Status of the last pass: data/inbox/social/status.json.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[1]
INBOX = ROOT / "data" / "inbox" / "social"
TZ = ZoneInfo("Asia/Kolkata")
TASK = "SIGNAL-social"


def load_config() -> dict[str, Any]:
    cfg: dict[str, Any] = yaml.safe_load((ROOT / "config" / "social.yaml").read_text(encoding="utf-8"))
    for j in cfg.get("jobs", []):
        if j.get("platform") not in ("x", "instagram") or not j.get("args"):
            raise SystemExit(f"bad job in config/social.yaml: {j}")
    return cfg


def parse_output(out: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    """OpenCLI prints a JSON list of rows on success, or {"ok": false, "error": {...}} on failure."""
    start = min((i for i in (out.find("["), out.find("{")) if i >= 0), default=-1)
    if start < 0:
        return None, {"code": "NO_JSON", "message": out.strip()[:300]}
    try:
        doc, _ = json.JSONDecoder().raw_decode(out[start:])
    except ValueError as e:
        return None, {"code": "BAD_JSON", "message": str(e)}
    if isinstance(doc, list):
        return [r for r in doc if isinstance(r, dict)], None
    if isinstance(doc, dict) and doc.get("ok") is False:
        err = doc.get("error")
        if isinstance(err, dict) and err.get("code") == "EMPTY_RESULT":
            return [], None  # e.g. no bookmarks yet
        return None, err if isinstance(err, dict) else {"code": "ERROR", "message": str(err)}
    if isinstance(doc, dict) and isinstance(doc.get("data"), list):
        return [r for r in doc["data"] if isinstance(r, dict)], None
    return None, {"code": "UNEXPECTED", "message": str(doc)[:300]}


def run_job(opencli: str, job: dict[str, Any], now: datetime, profile: str) -> dict[str, Any]:
    # Pinned to one Chrome profile: OpenCLI never reads any other profile on this laptop.
    cmd = [
        opencli,
        "--profile",
        profile,
        *[str(a) for a in job["args"]],
        "-f",
        "json",
        "--window",
        "background",
    ]
    env = {**os.environ, "OPENCLI_SITE_SLOTS": "1"}
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", timeout=180, env=env, check=False
        )
        rows, err = parse_output(p.stdout or p.stderr)
    except subprocess.TimeoutExpired:
        rows, err = None, {"code": "TIMEOUT", "message": "opencli took longer than 180 s"}
    status: dict[str, Any] = {"job": job["name"], "platform": job["platform"], "at": now.isoformat()}
    if rows is None:
        return {**status, "ok": False, "error": err}
    d = INBOX / job["platform"]
    d.mkdir(parents=True, exist_ok=True)
    target = d / f"{now.strftime('%Y%m%d-%H%M%S')}-{job['name']}.json"
    tmp = target.with_suffix(".tmp")
    doc = {"platform": job["platform"], "job": job["name"], "collected_at": now.isoformat(), "rows": rows}
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)  # atomic: the worker never reads a half-written drop
    return {**status, "ok": True, "rows": len(rows), "file": target.name}


def prune(keep_days: int, now: datetime) -> int:
    cutoff = (now - timedelta(days=keep_days)).timestamp()
    n = 0
    for f in INBOX.glob("*/*.json"):
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)
            n += 1
    return n


def collect(force: bool = False) -> int:
    cfg = load_config()
    now = datetime.now(UTC)
    q_from, q_to = cfg.get("quiet_hours", [1, 7])
    if not force and q_from <= now.astimezone(TZ).hour < q_to:
        print("quiet hours, skipped")
        return 0
    opencli = shutil.which("opencli")
    if not opencli:
        raise SystemExit(
            "opencli not found: npm install -g @jackwener/opencli (and the OpenCLI Chrome extension)"
        )
    profile = str(cfg.get("chrome_profile") or "")
    if not profile:
        raise SystemExit("config/social.yaml needs chrome_profile (see: opencli profile list)")
    INBOX.mkdir(parents=True, exist_ok=True)
    results = []
    for i, job in enumerate(cfg.get("jobs", [])):
        if i:
            time.sleep(float(cfg.get("pause_between_s", 20)))
        r = run_job(opencli, job, datetime.now(UTC), profile)
        results.append(r)
        print(json.dumps(r, ensure_ascii=False))
    pruned = prune(int(cfg.get("keep_days", 3)), now)
    (INBOX / "status.json").write_text(
        json.dumps({"at": now.isoformat(), "results": results, "pruned": pruned}, indent=2), encoding="utf-8"
    )
    return 0 if any(r["ok"] for r in results) else 1


def install() -> None:
    """Hidden task every N hours (ignore-new-instance), run with this repo's venv Python."""
    every = int(load_config().get("every_hours", 2))
    py = Path(sys.executable)
    # A hidden console (like the SIGNAL task) rather than pythonw: the venv pythonw launcher hung under Task Scheduler.
    exe = py.with_name("python.exe")
    script = Path(__file__).resolve()
    ps = f"""
$ErrorActionPreference = 'Stop'
$a = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument '--headless "{exe}" "{script}"' -WorkingDirectory '{ROOT}'
$t1 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours {every})
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t1,$t2 -Principal $p -Settings $s -Description 'SIGNAL: read X/Instagram via OpenCLI into data/inbox/social (ADR-032)' -Force | Out-Null
'registered {TASK}: every {every} h and at logon'
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="ignore quiet hours")
    ap.add_argument("--install", action="store_true", help="register the Windows scheduled task")
    a = ap.parse_args()
    if a.install:
        install()
        return 0
    return collect(a.force)


if __name__ == "__main__":
    sys.exit(main())
