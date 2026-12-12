#!/usr/bin/env python3
"""Shared helpers for the R2-23 rewind live proof (VM only).

Scratch stack: Xvfb :134 / DFHack RPC 5034 / daemon HTTP 8834,
state ~/workspace/df-agent-harness/scratch/r2-23-rewind/state.
Main fort (:99/5000/8766) is never addressed here.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/r2-23-rewind")
REPO = Path("/home/hatch/workspace/df-agent-harness")
SCRATCH = REPO / "scratch" / "r2-23-rewind"
STATE_DIR = SCRATCH / "state"
PORT = 8834
DF_PORT = 5034
SAVE = "r223-clean"
sys.path.insert(0, str(WT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402


def client() -> DFHackClient:
    return DFHackClient("127.0.0.1", DF_PORT, timeout=30.0)


def token() -> str:
    return (STATE_DIR / "token").read_text().strip()


def http(method: str, path: str, body=None, timeout=120.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw or "{}")
        except Exception:
            return exc.code, {"raw": raw}


def clock(c) -> tuple[int, int]:
    out = c.run_lua("print(df.global.cur_year, df.global.cur_year_tick)")
    year, tick = out.strip().split()[-2:]
    return int(year), int(tick)


def status_direct(c) -> dict:
    return (collect(c, sections=("status",)) or {}).get("status") or {}


def journal_rows():
    db = sqlite3.connect(f"file:{STATE_DIR / 'journal.db'}?mode=ro",
                         uri=True)
    db.row_factory = sqlite3.Row
    try:
        evts = [dict(r) for r in db.execute(
            "SELECT * FROM daemon_events ORDER BY id")]
        decs = [dict(r) for r in db.execute(
            "SELECT * FROM decisions ORDER BY id")]
        return decs, evts
    finally:
        db.close()


def wait_for(pred, timeout_s, poll_s=2.0, label=""):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(poll_s)
    print(f"wait_for timeout: {label}", flush=True)
    return None
