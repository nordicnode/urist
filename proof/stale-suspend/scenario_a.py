#!/usr/bin/env python3
"""Scenario A (action-level, deterministic): the stale-suspend race.

PAUSE first (freezes the fort — no daemon running, so no pause
contention), then, with the game frozen:
  1. Find the unit's current GatherPlants job and capture the
     tick-start jobs list (the job is listed).
  2. Suspend it -> ok=1 (flag write needs no game time).
Then UNPAUSE and:
  3. Poll until the game cancels the suspended gather (job vanishes).
  4. Re-suspend the SAME job with the captured tick-start state as
     evidence -> BASELINE: ok=0 "stale suspend (VG-26 race)";
     FIXED: ok=1 "already gone".
  5. Bogus control: suspend a never-existed job id with the same
     state -> ok=0 precondition on BOTH (hallucinated ids still fail).

Usage: .venv/bin/python proof/stale-suspend/scenario_a.py
       --root /home/mikey/urist --unit 5412
The daemon must be STOPPED for this script (its poller contends
on the pause gate with direct reads). Prints each step with ticks
and wall times.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--root", default="/home/mikey/urist")
ap.add_argument("--rpc-port", type=int, default=5013)
ap.add_argument("--unit", type=int, required=True)
ap.add_argument("--poll-seconds", type=float, default=10.0)
ap.add_argument("--vanish-timeout-seconds", type=float, default=600.0)
args = ap.parse_args()
sys.path.insert(0, str(Path(args.root) / "src"))
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

client = DFHackClient(port=args.rpc_port)
UNIT = args.unit


def _jobs() -> list:
    return (actions._read_section(client, "jobs").get("list") or [])


def _tick() -> int | None:
    return actions._read_section(client, "status").get("year_tick")


def _unit_job() -> dict:
    units = actions._read_section(client, "units").get("citizens") or []
    for c in units:
        if c.get("id") == UNIT:
            return c.get("job") or {}
    return {}


# Freeze the fort so find + capture + suspend are atomic.
print(f"[{time.strftime('%H:%M:%S')}] pausing game ...", flush=True)
actions.set_paused(client, True)
job = _unit_job()
print(f"tick={_tick()} paused={actions.get_paused(client)} unit "
      f"#{UNIT} job={job.get('type')}#{job.get('id')}", flush=True)
if job.get("type") != "GatherPlants" or not job.get("id"):
    print(f"unit #{UNIT} is not on a GatherPlants job; abort "
          f"(re-run when he takes one)", flush=True)
    actions.set_paused(client, False)
    sys.exit(2)
JID = job["id"]
t0 = time.time()
# 1. Tick-start evidence: the jobs list while the job is listed.
state = {"jobs": {"list": _jobs()}}
assert any(j.get("id") == JID for j in state["jobs"]["list"]), \
    "job not in captured list"
print(f"tick-start state captured: {len(state['jobs']['list'])} "
      f"jobs listed, #{JID} present", flush=True)
# 2. Suspend -> ok=1.
r = actions.act(client, "suspend_job", job_id=JID, unit=UNIT)
print(f"[{time.strftime('%H:%M:%S')}] suspend #{JID}: ok={r.ok} "
      f"reason={r.reason!r}", flush=True)
assert r.ok, "first suspend must land ok=1"
# 3. Unpause; poll until the game cancels the suspended gather.
actions.set_paused(client, False)
print(f"[{time.strftime('%H:%M:%S')}] game running; polling for "
      f"the vanish of #{JID} ...", flush=True)
deadline = time.time() + args.vanish_timeout_seconds
vanished_tick = None
while time.time() < deadline:
    time.sleep(args.poll_seconds)
    if not any(isinstance(j, dict) and j.get("id") == JID
               for j in _jobs()):
        vanished_tick = _tick()
        break
    print(f"[{time.strftime('%H:%M:%S')}] tick={_tick()} "
          f"job #{JID} still listed", flush=True)
if vanished_tick is None:
    print(f"TIMEOUT: job #{JID} never vanished in "
          f"{args.vanish_timeout_seconds}s", flush=True)
    sys.exit(3)
print(f"[{time.strftime('%H:%M:%S')}] job #{JID} VANISHED at tick "
      f"{vanished_tick} ({time.time() - t0:.0f}s after capture)",
      flush=True)
# 4. Re-suspend with tick-start evidence.
r2 = actions.act(client, "suspend_job", job_id=JID, unit=UNIT,
                 state=state)
print(f"re-suspend #{JID} with evidence: ok={r2.ok} "
      f"error_kind={r2.error_kind} reason={r2.reason!r} "
      f"detail={r2.detail}", flush=True)
# 5. Bogus control.
r3 = actions.act(client, "suspend_job", job_id=999999, unit=UNIT,
                 state=state)
print(f"bogus suspend #999999 with evidence: ok={r3.ok} "
      f"error_kind={r3.error_kind} reason={r3.reason!r}", flush=True)
