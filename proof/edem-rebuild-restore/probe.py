#!/usr/bin/env python3
"""Lightweight probe of the edem-rebuild-restore scratch fort.

One RPC call per section, no full collect: units_lite (the event
poller's cheap citizen summary — max hunger + the hungriest
dwarf's job) + jobs (suspended jobs, max job id, GatherPlants
count) + status (tick, paused). This is the edem PROOF's
discipline: journal sqlite reads + lightweight reads only, no
manual full collects and no watch polls while the daemon runs.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \
    proof/edem-rebuild-restore/probe.py [--once]
Without --once, prints one JSON line every 60 s.
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.observe import DFHackClient, run_section  # noqa: E402

RPC_PORT = 5017


def poll(client):
    units = run_section(client, "units", lite_units=True)
    jobs = run_section(client, "jobs")
    status = run_section(client, "status")
    citizens = (units.get("units") or {}).get("citizens") or []
    best = None
    for c in citizens:
        ctr = c.get("counters") or {}
        h = ctr.get("hunger")
        if isinstance(h, int) and (best is None
                                   or h > best["hunger"]):
            job = c.get("job") or {}
            best = {"name": c.get("name"), "id": c.get("id"),
                    "hunger": h, "thirst": ctr.get("thirst"),
                    "job": job.get("type"), "job_id": job.get("id"),
                    "idle": c.get("idle")}
    job_list = (jobs.get("jobs") or {}).get("list") or []
    susp = [{"id": j.get("id"), "type": j.get("type")}
            for j in job_list if j.get("suspend")]
    gathers = sum(1 for j in job_list
                  if j.get("type") == "GatherPlants")
    max_job = max((j.get("id") for j in job_list
                   if isinstance(j.get("id"), int)), default=None)
    st = status.get("status") or {}
    return {"at": time.strftime("%H:%M:%S", time.gmtime()),
            "tick": st.get("year_tick"),
            "paused": st.get("paused"),
            "citizens": len(citizens),
            "max_hunger": best,
            "suspended": susp,
            "gather_jobs": gathers,
            "max_job_id": max_job}


def main(argv):
    client = DFHackClient(port=RPC_PORT)
    while True:
        try:
            row = poll(client)
        except Exception as exc:  # noqa: BLE001 - probe must not die
            row = {"at": time.strftime("%H:%M:%S", time.gmtime()),
                   "error": repr(exc)[:200]}
        print(json.dumps(row), flush=True)
        if "--once" in argv:
            return 0
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
