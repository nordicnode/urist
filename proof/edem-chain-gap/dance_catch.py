#!/usr/bin/env python3
"""Integrated catch step of the chain-gap dance (edem-chain-gap track).

The two-step dance (dance_watch freezes, dance_burst catches) kept
losing the link in the gap between the steps: the daemon's poller
unpauses the game for its collects, so a frozen game erodes ~50-250
ticks per collect and the suspended job is gone before the burst's
first poll lands (watch #5 froze at tick 182901; by the burst the
game was at 186287 and job #357 was gone). This script closes the
gap by doing both jobs in ONE continuously-polling process:
  1. it watches the journal (local sqlite, ~0.5 s) for Mestthos's
     next eat-suspend and records A (the suspended job id);
  2. it polls the game through ONE persistent DFHackClient
     (~0.2 s per poll) for Mestthos's current job;
  3. the poll Lua itself sets pause_state the instant it sees him
     on a NEW job id (atomic in-DF, no round-trip race), so the
     old job is still in the jobs list when the game freezes.
It then prints the frozen state and exits. The operator resumes
the daemon loop (it was never paused by this script) and the next
tick collects the frozen state and re-suspends the new job.

No UI keystrokes, no staged state: the jobs and hunger are real
game state; only the tick timing is controlled, reproducing live's
~210-tick planner cadence (live ticks land inside the window;
scratch ticks, 300-5000 game ticks apart, miss it).

Usage:
  dance_catch.py --unit 5412 --state dance [--timeout 1800]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

SCRATCH = Path("/home/mikey/urist/scratch/edem-chain-gap")
BASE = "http://127.0.0.1:8800"


def _token(state_dir: Path) -> str:
    return (state_dir / "token").read_text().strip()


def _poll_code(unit: int, old_job: int) -> str:
    # old_job -1: report only, never pause (no suspend seen yet).
    return (
        f"local A = {old_job}\n"
        f"local U = {unit}\n"
        "local tick = df.global.cur_year_tick\n"
        "local mest = nil\n"
        "for _, u in ipairs(df.global.world.units.active) do\n"
        "  if u.id == U then mest = u break end\n"
        "end\n"
        "local job_id = -1\n"
        "local job_type = -1\n"
        "if mest and mest.job.current_job then\n"
        "  job_id = mest.job.current_job.id\n"
        "  job_type = mest.job.current_job.job_type\n"
        "end\n"
        "local a_present = false\n"
        "if A ~= -1 then\n"
        "  for _, j in ipairs(df.global.world.jobs.list) do\n"
        "    if j.id == A then a_present = true break end\n"
        "  end\n"
        "end\n"
        "local caught = false\n"
        "if A ~= -1 and job_id ~= -1 and job_id ~= A then\n"
        "  df.global.pause_state = true\n"
        "  caught = true\n"
        "end\n"
        "print(\"tick=\" .. tostring(tick) .. \" job=\" .. tostring(job_id)\n"
        "  .. \" type=\" .. tostring(job_type)\n"
        "  .. \" A_present=\" .. tostring(a_present)\n"
        "  .. \" caught=\" .. tostring(caught))\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", type=int, default=5412)
    ap.add_argument("--state", default="dance")
    ap.add_argument("--timeout", type=float, default=1800.0)
    args = ap.parse_args(argv)
    state_dir = SCRATCH / f"state-{args.state}"
    db_path = state_dir / "journal.db"
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        baseline = con.execute(
            "SELECT MAX(id) FROM decisions").fetchone()[0] or 0
        con.close()
    except sqlite3.Error:
        baseline = 0
    print(f"baseline max decision id: {baseline}", flush=True)
    old_job = -1
    deadline = time.time() + args.timeout
    from dfhack_rpc import DFHackClient  # noqa: E402
    try:
        with DFHackClient("127.0.0.1", 5016, timeout=30.0) as client:
            while time.time() < deadline:
                # 1. Learn A from the journal (a landed eat-suspend
                # for our unit, newer than the baseline).
                if old_job == -1:
                    try:
                        con = sqlite3.connect(
                            f"file:{db_path}?mode=ro", uri=True)
                        rows = con.execute(
                            "SELECT id, tick, kwargs FROM decisions "
                            "WHERE goal_key = ? AND id > ? AND ok = 1 "
                            "ORDER BY id ASC LIMIT 1",
                            (f"needs:eat-suspend:{args.unit}",
                             baseline)).fetchall()
                        con.close()
                    except sqlite3.Error:
                        rows = []
                    if rows:
                        kwargs = json.loads(rows[0][2]) \
                            if rows[0][2] else {}
                        old_job = int(kwargs.get("job_id") or -1)
                        print(f"suspend seen: decision {rows[0][0]} "
                              f"tick {rows[0][1]} job {old_job}",
                              flush=True)
                # 2. Poll the game; the Lua pauses it the instant
                # a new job appears (old_job set).
                try:
                    out = client.run_lua(
                        _poll_code(args.unit, old_job),
                        timeout=30.0).strip()
                except Exception as exc:  # noqa: BLE001 - retry
                    print(f"poll error (retrying): {exc}", flush=True)
                    time.sleep(0.2)
                    continue
                if "caught=true" in out:
                    print(f"CAUGHT new job: {out}", flush=True)
                    print(f"FROZEN with old job {old_job} "
                          f"(A_present in the line above)", flush=True)
                    return 0
                time.sleep(0.2)
    except Exception as exc:  # noqa: BLE001 - report, do not hang
        print(f"RPC client failed: {exc}", flush=True)
        return 2
    print("TIMEOUT waiting for a new job", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
