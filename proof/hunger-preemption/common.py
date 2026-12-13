#!/usr/bin/env python3
"""Shared helpers for VG-35 attempt 5 scratch probes (VM only).

Scratch stack: Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
state ~/workspace/df-agent-harness/scratch/hunger-preemption/state.
Main fort (:99/5000/8766) is never addressed here.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees/hunger-preemption")
REPO = Path("/home/hatch/workspace/df-agent-harness")
SCRATCH = REPO / "scratch" / "hunger-preemption"
STATE_DIR = SCRATCH / "state"
PORT = 8770
DF_PORT = 5001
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


def act(name: str, **kwargs):
    code, body = http("POST", f"/v1/actions/{name}", kwargs)
    print(f"ACT {name} {kwargs} -> {code} ok={body.get('ok')} "
          f"{body.get('reason') or body.get('detail')}", flush=True)
    return code, body


def tick(c) -> int:
    out = c.run_lua("print(df.global.cur_year_tick)")
    return int(out.strip().split()[-1])


def state(c, sections=("status", "units", "jobs", "buildings")):
    return collect(c, sections=sections)


def citizens(st):
    return (st.get("units") or {}).get("citizens") or []


def jobs(st):
    return (st.get("jobs") or {}).get("list") or []


def buildings(st):
    return (st.get("buildings") or {}).get("list") or []


def summary(st, label=""):
    cits = citizens(st)
    print(f"[{label}] tick={(st.get('status') or {}).get('year_tick')} "
          f"paused={(st.get('status') or {}).get('paused')}", flush=True)
    for u in cits:
        j = u.get("job")
        print(f"  {u.get('id')} {u.get('name')} pos={u.get('pos')} "
              f"job={j.get('type') + '#' + str(j.get('id')) if j else None} "
              f"hunger={(u.get('counters') or {}).get('hunger')} "
              f"thirst={(u.get('counters') or {}).get('thirst')}",
              flush=True)
    for j in jobs(st):
        if j.get("type") in ("ConstructBuilding", "GatherPlants",
                             "StoreItemInStockpile", "PickupEquipment"):
            print(f"  JOB {j.get('type')}#{j.get('id')} worker="
                  f"{j.get('worker')} suspend={j.get('suspend')} "
                  f"pos={j.get('pos')}", flush=True)
    for b in buildings(st):
        if b.get("type") == "Workshop":
            print(f"  BLDG {b.get('subtype')}#{b.get('id')} stage="
                  f"{b.get('construction_stage')} center={b.get('center')}",
                  flush=True)


def journal_baseline():
    db = sqlite3.connect(f"file:{STATE_DIR / 'journal.db'}?mode=ro",
                         uri=True)
    try:
        d = db.execute("SELECT COALESCE(MAX(id),0) FROM decisions").fetchone()[0]
        e = db.execute(
            "SELECT COALESCE(MAX(id),0) FROM daemon_events").fetchone()[0]
        return d, e
    finally:
        db.close()


def journal_since(decision_id=0, event_id=0):
    db = sqlite3.connect(f"file:{STATE_DIR / 'journal.db'}?mode=ro",
                         uri=True)
    db.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in db.execute(
            "SELECT * FROM decisions WHERE id>? ORDER BY id",
            (decision_id,))]
        evts = [dict(r) for r in db.execute(
            "SELECT * FROM daemon_events WHERE id>? ORDER BY id",
            (event_id,))]
        return rows, evts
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
