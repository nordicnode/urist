#!/usr/bin/env python3
"""Scratch-run helpers for hal-decider-bridge verification.

Small HTTP helpers against the SCRATCH daemon only
(http://127.0.0.1:8795, token in the scratch state dir).
Never pointed at the live daemon (8766).

Usage:
  scratch_tools.py digest     # snapshot tick / loop tick / age / stocks
  scratch_tools.py journal [N]  # last N journal decisions, newest first
  scratch_tools.py events [N]   # last N journal events
  scratch_tools.py health     # /v1/health
  scratch_tools.py wait-ticks N [timeout_s]  # wait until the journal
                                             # has N more decision rows
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8795"
STATE_DIR = Path("/home/mikey/urist/scratch/hal-decider-bridge/state")


def _token() -> str:
    return (STATE_DIR / "token").read_text().strip()


def req(method: str, path: str, body: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {_token()}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data,
                               headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"_http": exc.code,
                "_body": exc.read().decode("utf-8", "replace")[:500]}


def cmd_control(paused: bool) -> int:
    # POST /v1/control/daemon/pause|resume — persists
    # loop_paused to the scratch config.json.
    verb = "pause" if paused else "resume"
    print(json.dumps(req("POST", f"/v1/control/daemon/{verb}",
                         body={}), indent=2))
    return 0


def cmd_digest() -> int:
    snap = req("GET", "/v1/snapshot")
    text = (snap.get("snap") or {}).get("text") or snap.get("text") or ""
    lines = {}
    for key in ("Population", "Drink", "Food", "Wood", "Idle",
                "Date", "Tick"):
        m = re.search(rf"^{key}:[^\n]*", text, re.M)
        if m:
            lines[key] = m.group(0)[:120]
    print(json.dumps({
        "snapshot_tick": snap.get("snapshot_tick"),
        "snapshot_age_s": snap.get("snapshot_age_s"),
        "loop_tick": snap.get("loop_tick"),
        "lines": lines,
    }, indent=2))
    return 0


def cmd_journal(n: int) -> int:
    out = req("GET", f"/v1/journal?limit={n}")
    for row in out.get("decisions", []):
        print(f"tick={row.get('tick')} decider={row.get('decider')} "
              f"fallback={row.get('fallback_reason')} "
              f"domain={row.get('domain')} "
              f"action={row.get('action')} "
              f"status={row.get('status')}")
    print(json.dumps(out.get("counts", {})))
    return 0


def cmd_events(n: int) -> int:
    # Events live in the journal's daemon_events table (and
    # events.jsonl); there is no HTTP event feed. Read-only
    # sqlite query against the scratch journal only.
    import sqlite3
    db = STATE_DIR / "journal.db"
    if not db.exists():
        print("no journal.db yet", file=sys.stderr)
        return 1
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT tick, kind, detail FROM daemon_events "
            "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    finally:
        con.close()
    for tick, kind, detail in rows:
        print(f"tick={tick} kind={kind} detail={detail[:200]}")
    return 0


def cmd_health() -> int:
    print(json.dumps(req("GET", "/v1/health"), indent=2))
    return 0


def cmd_wait_ticks(n: int, timeout: float) -> int:
    before = req("GET", "/v1/journal?limit=1")
    start = len(before.get("decisions", []))
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        now = req("GET", "/v1/journal?limit=100")
        rows = now.get("decisions", [])
        if len(rows) >= start + n:
            print(f"waited {time.monotonic() - t0:.0f}s, "
                  f"{len(rows) - start} new rows")
            return 0
        time.sleep(5)
    print(f"TIMEOUT after {timeout:.0f}s", file=sys.stderr)
    return 1


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "digest"
    if cmd == "digest":
        return cmd_digest()
    if cmd == "pause":
        return cmd_control(True)
    if cmd == "resume":
        return cmd_control(False)
    if cmd == "journal":
        return cmd_journal(int(sys.argv[2]) if len(sys.argv) > 2
                           else 20)
    if cmd == "events":
        return cmd_events(int(sys.argv[2]) if len(sys.argv) > 2
                          else 20)
    if cmd == "health":
        return cmd_health()
    if cmd == "wait-ticks":
        return cmd_wait_ticks(int(sys.argv[2]),
                             float(sys.argv[3]) if len(sys.argv) > 3
                             else 600)
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
