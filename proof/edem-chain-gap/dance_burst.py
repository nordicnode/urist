#!/usr/bin/env python3
"""Time-critical step of the chain-gap dance (edem-chain-gap track).

After the eat rule suspends job A for a dwarf (in the Planner map),
the dwarf takes a NEW long job at the next boundary and the game
cancels A within ~100-300 ticks — faster than a planner tick lands
(300-5000 game ticks apart on scratch), so the re-suspend never
fires naturally. This script closes that timing gap the way live
does: live planner ticks are ~210 game ticks apart, inside the
window. Here we freeze the game the moment the dwarf takes the
new job, so the daemon's next tick observes (in map + new job)
with A still present.

Prerequisite (done by hand before running this): the daemon loop
is PAUSED (dance_watch.py) and the game is PAUSED, with the dwarf
suspended on job A (in the map, A still in the jobs list). This
script then:
  1. unpauses the game (HTTP pause action, daemon's set_paused
     with Space fallback),
  2. polls the game through ONE persistent DFHackClient (a fresh
     lua_probe process per poll costs ~5 s — the whole vanish
     window at 50 ticks/s — so the first version of this script
     always caught the new job with A already gone; the
     persistent client polls in ~0.2 s),
  3. the poll Lua itself sets pause_state the instant it sees
     the dwarf on a NEW job id (atomic in-DF, no round-trip race),
  4. prints the frozen state (tick, new job B, A still present)
     and exits.

Then (by hand): verify A is still in the jobs list, resume the
daemon loop — its next tick collects the frozen state and
re-suspends B. No UI keystrokes, no staged state: the jobs and
hunger are real game state; only the tick timing is controlled,
reproducing live's ~210-tick planner cadence.

Usage:
  dance_burst.py --unit 5412 --old-job 363 --state dance [--timeout 120]
"""
from __future__ import annotations

import argparse
import json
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


def _http(method: str, path: str, token: str, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", type=int, required=True)
    ap.add_argument("--old-job", type=int, required=True)
    ap.add_argument("--state", default="dance")
    ap.add_argument("--timeout", type=float, default=120.0)
    args = ap.parse_args(argv)
    state_dir = SCRATCH / f"state-{args.state}"
    token = _token(state_dir)
    poll_code = (
        f"local A = {args.old_job}\n"
        f"local U = {args.unit}\n"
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
        "for _, j in ipairs(df.global.world.jobs.list) do\n"
        "  if j.id == A then a_present = true break end\n"
        "end\n"
        "local caught = false\n"
        "if job_id ~= -1 and job_id ~= A then\n"
        "  df.global.pause_state = true\n"
        "  caught = true\n"
        "end\n"
        "print(\"tick=\" .. tostring(tick) .. \" job=\" .. tostring(job_id)\n"
        "  .. \" type=\" .. tostring(job_type)\n"
        "  .. \" A_present=\" .. tostring(a_present)\n"
        "  .. \" caught=\" .. tostring(caught))\n")
    # 1. Unpause the game (daemon's set_paused, Space fallback).
    print("unpausing game ...", flush=True)
    print(_http("POST", "/v1/actions/pause", token, {"paused": False}),
          flush=True)
    # 2. Poll on ONE persistent RPC client until the Lua catches
    # a new job (it pauses the game itself) or the timeout
    # expires. A fresh lua_probe per poll costs seconds — the
    # whole vanish window — so the client stays open here.
    from dfhack_rpc import DFHackClient  # noqa: E402
    deadline = time.time() + args.timeout
    last = ""
    try:
        with DFHackClient("127.0.0.1", 5016, timeout=30.0) as client:
            while time.time() < deadline:
                try:
                    last = client.run_lua(poll_code,
                                          timeout=30.0).strip()
                except Exception as exc:  # noqa: BLE001 - retry
                    print(f"poll error (retrying): {exc}", flush=True)
                    time.sleep(0.2)
                    continue
                if "caught=true" in last:
                    print(f"CAUGHT new job: {last}", flush=True)
                    return 0
                time.sleep(0.2)
    except Exception as exc:  # noqa: BLE001 - report, do not hang
        print(f"RPC client failed: {exc}", flush=True)
        return 2
    print(f"TIMEOUT waiting for a new job (last poll: {last})",
          flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
