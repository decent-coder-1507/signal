"""Host-side social collector (ADR-032). Runs on Windows, next to your Chrome.

SIGNAL runs headless in Docker and never sees your browser or its logins. This script runs the read-only
OpenCLI commands in config/social.yaml (OpenCLI drives your already-logged-in Chrome through its Browser
Bridge extension) and writes each result to data/inbox/social/<platform>/<stamp>-<job>.json, which the
`social_inbox` sources ingest. No cookies or passwords are read, copied or stored. Nothing is ever posted.

    python scripts/social_collect.py --start-watcher  # with the app: X is read when you press Refresh (no browser link)
    python scripts/social_collect.py --stop-watcher   # when the app is stopped
    python scripts/social_collect.py --force     # one pass from the terminal

Nothing runs on a schedule: a pass happens only when you click the button (or run it yourself).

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
    # "{since}" in a search query becomes the date 3 days ago, so searches return recent posts only.
    since = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    cmd = [
        opencli,
        "--profile",
        profile,
        *[str(a).replace("{since}", since) for a in job["args"]],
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


LOG = INBOX / "collector.log"


def log(msg: str) -> None:
    """Every launch leaves a trace (the browser-link launch has no console): data/inbox/social/collector.log."""
    INBOX.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now(UTC).isoformat(timespec='seconds')} pid={os.getpid()} {msg}\n")
    try:  # keep it small
        lines = LOG.read_text(encoding="utf-8").splitlines()
        if len(lines) > 2000:
            LOG.write_text("\n".join(lines[-1000:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def stable_path() -> None:
    """Rebuild PATH from the Windows registry (machine + user), so finding opencli and node never depends on the
    environment of whatever launched us (a long-running Chrome, Explorer, a terminal)."""
    if os.name != "nt":
        return
    import winreg

    keys = (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    )
    parts: list[str] = []
    for root, key in keys:
        try:
            with winreg.OpenKey(root, key) as k:
                parts.append(os.path.expandvars(str(winreg.QueryValueEx(k, "Path")[0])))
        except OSError:
            continue
    parts.append(os.environ.get("PATH", ""))
    os.environ["PATH"] = os.pathsep.join(x for x in os.pathsep.join(parts).split(os.pathsep) if x)


def collect(force: bool = False) -> int:
    stable_path()
    cfg = load_config()
    now = datetime.now(UTC)
    q_from, q_to = cfg.get("quiet_hours", [1, 7])
    if not force and q_from <= now.astimezone(TZ).hour < q_to:
        print("quiet hours, skipped")
        return 0
    opencli = shutil.which("opencli")
    log(f"start force={force} opencli={opencli}")
    if not opencli:
        raise SystemExit(
            "opencli not found: npm install -g @jackwener/opencli (and the OpenCLI Chrome extension)"
        )
    profile = str(cfg.get("chrome_profile") or "")
    if not profile:
        raise SystemExit("config/social.yaml needs chrome_profile (see: opencli profile list)")
    INBOX.mkdir(parents=True, exist_ok=True)
    results = []
    jobs = cfg.get("jobs", [])

    def progress(
        finished: bool = False,
    ) -> None:  # the server waits on this while a pass runs (reload-safe Refresh)
        doc = {"started": now.isoformat(), "done": len(results), "of": len(jobs), "finished": finished}
        (INBOX / "progress.json").write_text(json.dumps(doc), encoding="utf-8")
        if "--watch" in sys.argv:  # a read outlasts the 90 s heartbeat window
            HEARTBEAT.write_text(
                json.dumps({"beat": datetime.now(UTC).isoformat(), "pid": os.getpid()}), "utf-8"
            )

    progress()
    for i, job in enumerate(cfg.get("jobs", [])):
        if i:
            time.sleep(float(cfg.get("pause_between_s", 20)))
        log(f"read {job['name']} ...")
        r = run_job(opencli, job, datetime.now(UTC), profile)
        results.append(r)
        log(
            f"read {job['name']}: ok={r['ok']} rows={r.get('rows')} error={(r.get('error') or {}).get('code')}"
        )
        print(json.dumps(r, ensure_ascii=False))
        progress()
    pruned = prune(int(cfg.get("keep_days", 3)), now)
    (INBOX / "status.json").write_text(
        json.dumps({"at": now.isoformat(), "results": results, "pruned": pruned}, indent=2), encoding="utf-8"
    )
    progress(finished=True)
    log(f"done: {sum(r['ok'] for r in results)}/{len(results)} reads ok")
    return 0 if any(r["ok"] for r in results) else 1


LINK = "signal-social"
DEFAULT_COOLDOWN_MIN = 90  # config/social.yaml cooldown_minutes: X is read at most this often (safety net)


def register_link() -> None:
    """Register the signal-social:// link for this Windows user (HKCU, no admin, no background process).
    SIGNAL's "X" action button opens it; Chrome asks once before opening the app. The URL itself is
    ignored, so a link cannot pass commands; the only effect is one read-only collection pass."""
    import winreg

    exe = Path(sys.executable).with_name("python.exe")
    cmd = f'conhost.exe --headless "{exe}" "{Path(__file__).resolve()}" --from-link'
    base = rf"Software\Classes\{LINK}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:SIGNAL social collector")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
    print(f"registered {LINK}:// -> {cmd}")


def recently_collected() -> bool:
    """A Refresh within cooldown_minutes of the last X read doesn't read X again (keeps X traffic human-like)."""
    gap = 60 * float(load_config().get("cooldown_minutes", DEFAULT_COOLDOWN_MIN))
    try:
        return time.time() - (INBOX / "status.json").stat().st_mtime < gap
    except OSError:
        return False


REQUEST = INBOX / "request.json"  # written by SIGNAL's server when you press Refresh
HANDLED = INBOX / "request-handled.txt"
HEARTBEAT = INBOX / "watcher.json"
WATCH_POLL_S = 3


def watch() -> None:
    """Idle loop started together with SIGNAL: when SIGNAL's server asks for an X read (request.json, in the shared data folder),
    run one pass. No browser link, no prompt, nothing scheduled: X is read only when you press Refresh."""
    log("watcher started")
    try:
        _watch_loop()
    except BaseException as e:  # never die silently: say why in collector.log
        log(f"watcher stopped: {e.__class__.__name__}: {e}")
        raise


def _watch_loop() -> None:
    beat = 0.0
    while True:
        now = time.time()
        if now - beat > 30:  # lets SIGNAL show whether the watcher is alive
            HEARTBEAT.write_text(
                json.dumps({"beat": datetime.now(UTC).isoformat(), "pid": os.getpid()}), "utf-8"
            )
            beat = now
        try:
            req = json.loads(REQUEST.read_text(encoding="utf-8")).get("requested_at", "")
        except (OSError, ValueError):
            req = ""
        done = HANDLED.read_text(encoding="utf-8").strip() if HANDLED.exists() else ""
        if req and req != done:
            HANDLED.write_text(
                req, encoding="utf-8"
            )  # first, so a crash never re-runs the same request in a loop
            log(f"request {req}")
            try:
                collect(force=True)
            except Exception as e:  # one bad pass must never stop the watcher
                log(f"pass failed: {e.__class__.__name__}: {e}")
        time.sleep(WATCH_POLL_S)


def watcher_pid() -> int | None:
    """The running watcher's pid if its heartbeat is fresh (written every 30 s)."""
    try:
        doc = json.loads(HEARTBEAT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    beat = datetime.fromisoformat(doc.get("beat", "1970-01-01T00:00:00+00:00"))
    return int(doc["pid"]) if (datetime.now(UTC) - beat).total_seconds() < 90 and doc.get("pid") else None


def start_watcher() -> None:
    """Start the watcher hidden in the background, unless one is already running. Started with SIGNAL on request
    ("start the app"), never at logon (ADR-037)."""
    if pid := watcher_pid():
        print(f"watcher already running (pid {pid})")
        return
    flags = (
        0x08000000 | 0x00000008 | 0x00000200
    )  # CREATE_NO_WINDOW | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    exe = Path(sys.executable).with_name("python.exe")
    errlog = (HEARTBEAT.parent / "watcher-stderr.log").open("a", encoding="utf-8")
    args = [str(exe), str(Path(__file__).resolve()), "--watch"]
    kw: dict[str, Any] = dict(
        cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=errlog, stderr=errlog, close_fds=True
    )
    try:
        # CREATE_BREAKAWAY_FROM_JOB: the shell that starts it (e.g. a Claude session) may sit in a Windows job that
        # kills its children when it's cleaned up; the watcher died silently minutes after start that way.
        subprocess.Popen(args, creationflags=flags | 0x01000000, **kw)
    except OSError:  # the job doesn't allow breakaway: start it normally
        subprocess.Popen(args, creationflags=flags, **kw)
    for _ in range(20):
        time.sleep(0.5)
        if pid := watcher_pid():
            print(f"watcher started (pid {pid})")
            return
    raise SystemExit("watcher did not start: see data/inbox/social/collector.log")


def stop_watcher() -> None:
    pid = watcher_pid()
    if not pid:
        print("watcher not running")
        return
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
    HEARTBEAT.unlink(missing_ok=True)
    log(f"watcher stopped (pid {pid})")
    print(f"watcher stopped (pid {pid})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="ignore quiet hours")
    ap.add_argument(
        "--register", action="store_true", help="register the signal-social:// link for the web button"
    )
    ap.add_argument("--from-link", nargs="?", const="", help=argparse.SUPPRESS)
    ap.add_argument("--watch", action="store_true", help="run the watcher loop (what the logon task runs)")
    ap.add_argument(
        "--start-watcher", action="store_true", help="start the watcher in the background (with the app)"
    )
    ap.add_argument("--stop-watcher", action="store_true", help="stop the watcher (when the app is stopped)")
    a = ap.parse_args()
    if a.start_watcher:
        start_watcher()
        return 0
    if a.stop_watcher:
        stop_watcher()
        return 0
    if a.watch:
        watch()
        return 0
    if a.register:
        register_link()
        return 0
    if a.from_link is not None:
        if recently_collected():
            log("link: read recently (cooldown), skipped")
            return 0
        return collect(force=True)
    return collect(a.force)


if __name__ == "__main__":
    try:
        log(f"launch argv={sys.argv[1:]}")
        code = main()
        log(f"exit {code}")
        sys.exit(code)
    except SystemExit as e:  # incl. "opencli not found": never silent
        if e.code not in (0, None):
            log(f"exit: {e.code}")
        raise
    except (
        BaseException
    ):  # launched from the browser link there is no console: leave the error where it can be read
        import traceback

        log("crash: " + traceback.format_exc().replace("\n", " | "))
        raise
