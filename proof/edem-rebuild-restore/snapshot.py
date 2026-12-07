#!/usr/bin/env python3
"""Snapshot the edem-rebuild-restore scratch fort (one-shot).

Lightweight RPC reads only (units lite + jobs + status), like
probe.py — no full collect, no daemon calls. Dumps every
citizen (id, name, hunger, thirst, job type/id, idle) and every
job (id, type, suspend/suspended flags) plus status (tick,
date, paused) to a JSON file, so a checkpoint's exact game
state can be checked later (which jobs existed, whose flag
was clear, who was fed).

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/edem-rebuild-restore/snapshot.py OUT.json [--rpc-port N]
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.observe import DFHackClient, run_section  # noqa: E402


def main(argv) -> int:
    out = Path(argv[0]) if argv else Path("snapshot.json")
    rpc_port = 5017
    for i, a in enumerate(argv):
        if a == "--rpc-port" and i + 1 < len(argv):
            rpc_port = int(argv[i + 1])
    client = DFHackClient(port=rpc_port)
    units = run_section(client, "units", lite_units=True)
    jobs = run_section(client, "jobs")
    status = run_section(client, "status")
    citizens = []
    for c in (units.get("units") or {}).get("citizens") or []:
        ctr = c.get("counters") or {}
        job = c.get("job") or {}
        citizens.append({
            "id": c.get("id"), "name": c.get("name"),
            "hunger": ctr.get("hunger"), "thirst": ctr.get("thirst"),
            "job_type": job.get("type"), "job_id": job.get("id"),
            "idle": c.get("idle"),
        })
    job_list = []
    for j in (jobs.get("jobs") or {}).get("list") or []:
        job_list.append({
            "id": j.get("id"), "type": j.get("type"),
            "suspend": j.get("suspend"),
            "suspended": j.get("suspended"),
        })
    st = status.get("status") or {}
    data = {
        "at_utc": time.strftime("%H:%M:%S", time.gmtime()),
        "tick": st.get("year_tick"),
        "date": st.get("date"),
        "paused": st.get("paused"),
        "focus": st.get("focus"),
        "citizens": citizens,
        "jobs": job_list,
    }
    out.write_text(json.dumps(data, indent=1) + "\n")
    gathers = [j for j in job_list if j["type"] == "GatherPlants"]
    susp = [j for j in job_list if j["suspend"] is True
            or j["suspended"] is True]
    fed = [c for c in citizens
           if isinstance(c["hunger"], int) and c["hunger"] < 10000]
    print(f"snapshot -> {out}: tick={data['tick']} date={data['date']} "
          f"paused={data['paused']} citizens={len(citizens)} "
          f"jobs={len(job_list)} gathers={len(gathers)} "
          f"suspended={len(susp)} fed(<10000)={len(fed)}")
    for c in sorted(citizens,
                    key=lambda c: (c["hunger"] is None, c["hunger"])):
        print(f"  #{c['id']} {c['name']} hunger={c['hunger']} "
              f"job={c['job_type']}#{c['job_id']} idle={c['idle']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
