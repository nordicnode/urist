#!/usr/bin/env python3
"""Thirst preemption probe + resume_job re-dispatch check.

Resumes suspended GatherPlants #89 via shipped resume_job,
designates a far gather box, waits for Mestthos to claim a
GatherPlants job, stages thirst=26000 (V15 drank-at value;
hunger/sleepiness reset low to isolate thirst — disclosed probe
setup), drives the clock manually (loop paused) and watches
whether Drink/Drink2 preempts mid-job or he chains gathers
while thirst climbs.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from common import act, client, http, state, citizens, tick  # noqa: E402
from dfagent_harness import actions  # noqa: E402

UID = 5412
LUA = """
local u = df.unit.find(%d)
print('tick=' .. df.global.cur_year_tick
  .. ' hunger=' .. u.counters2.hunger_timer
  .. ' thirst=' .. u.counters2.thirst_timer
  .. ' unit_job=' .. tostring(u.job.current_job ~= nil
       and u.job.current_job.id or nil)
  .. ':' .. tostring(u.job.current_job ~= nil
       and df.job_type[u.job.current_job.job_type] or nil)
  .. ' pos=' .. u.pos.x .. ',' .. u.pos.y .. ',' .. u.pos.z)
""" % UID


def drive(c, seconds, label):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        c.run_lua("df.global.pause_state=false")
        print(label, c.run_lua(LUA).strip(), flush=True)
        time.sleep(4.0)


def main():
    c = client()
    print(http("POST", "/v1/control/daemon/pause", {}))
    c.run_lua("df.global.pause_state=true")
    print("tick", tick(c))
    res = actions.resume_job(c, 89, unit=UID)
    print("RESUME89 ok=", res.ok, res.reason, res.detail, flush=True)
    code, body = act("designate_gather",
                     box=[118, 63, 175, 126, 71, 175])
    print("far gather", code, body.get("ok"), body.get("reason"))
    # Drive until Mestthos claims a GatherPlants job.
    claimed = None
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        c.run_lua("df.global.pause_state=false")
        time.sleep(3.0)
        c.run_lua("df.global.pause_state=true")
        st = state(c, sections=("units", "jobs"))
        cit = next((x for x in citizens(st) if x.get("id") == UID), None)
        job = (cit or {}).get("job") or {}
        print("claim poll tick", tick(c), job.get("type"), job.get("id"),
              (cit or {}).get("counters"), flush=True)
        if job.get("type") == "GatherPlants":
            claimed = job["id"]
            break
    if claimed is None:
        print("THIRST-TEST-FAIL no gather claim")
        return 1
    c.run_lua(f"local u=df.unit.find({UID}) "
              "u.counters2.thirst_timer=26000 "
              "u.counters2.hunger_timer=1000 "
              "u.counters2.sleepiness_timer=1000")
    print("staged thirst=26000 on GatherPlants", claimed)
    drive(c, 110, "THIRST")
    c.run_lua("df.global.pause_state=true")
    print("paused tick", tick(c))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
