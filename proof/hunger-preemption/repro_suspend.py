#!/usr/bin/env python3
"""Repro: shipped suspend_job on a dwarf mid-GatherPlants.

Loop must already be resumed (daemon owns clock, rule decider,
survival budget 2 / other 0). Polls for Mestthos (HERBALIST) on a
GatherPlants job with a worker ref, pauses the loop, stages
hunger_timer=39041 (live decision 698 value, disclosed probe
setup), calls the SHIPPED actions.suspend_job, probes linkage
(job flag, getWorker, general_refs, unit.current_job) paused,
then resumes and watches whether he eats or re-takes gather work.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from common import client, http, state, citizens, jobs, tick  # noqa: E402
from dfagent_harness import actions  # noqa: E402

UID = 5412

LINK_LUA = """
local uid, jid = %d, %d
local u = df.unit.find(uid)
local job = nil
local node = df.global.world.jobs.list
while node ~= nil do
  if node.item ~= nil and node.item.id == jid then job = node.item break end
  node = node.next
end
local refs = {}
if job ~= nil then
  for _, ref in ipairs(job.general_refs) do
    refs[#refs+1] = tostring(df.general_ref_type[ref:getType()])
      .. ':' .. tostring(ref.unit_id)
  end
end
local w = job ~= nil and dfhack.job.getWorker(job) or nil
print('LINK tick=' .. df.global.cur_year_tick
  .. ' paused=' .. tostring(df.global.pause_state)
  .. ' job_exists=' .. tostring(job ~= nil)
  .. ' suspend=' .. tostring(job ~= nil and job.flags.suspend)
  .. ' worker=' .. tostring(w ~= nil and w.id or nil)
  .. ' refs=' .. table.concat(refs, ',')
  .. ' unit_job=' .. tostring(u.job.current_job ~= nil
       and u.job.current_job.id or nil)
  .. ' unit_job_type=' .. tostring(u.job.current_job ~= nil
       and df.job_type[u.job.current_job.job_type] or nil)
  .. ' hunger=' .. u.counters2.hunger_timer
  .. ' thirst=' .. u.counters2.thirst_timer
  .. ' pos=' .. u.pos.x .. ',' .. u.pos.y .. ',' .. u.pos.z)
"""


def link(c, jid, label):
    out = c.run_lua(LINK_LUA % (UID, jid)).strip()
    print(label, out, flush=True)
    return out


def main():
    c = client()
    print("start tick", tick(c), "paused", actions.get_paused(c))
    target = None
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        st = state(c, sections=("units", "jobs"))
        cit = next((x for x in citizens(st) if x.get("id") == UID), None)
        job = (cit or {}).get("job") or {}
        listed = next((j for j in jobs(st)
                       if j.get("id") == job.get("id")), None)
        print("poll tick", tick(c), "mestthos job", job.get("type"),
              job.get("id"), "worker", (listed or {}).get("worker"),
              "counters", (cit or {}).get("counters"), flush=True)
        if job.get("type") == "GatherPlants" and listed \
                and listed.get("worker") == UID:
            target = job["id"]
            break
        time.sleep(2.0)
    if target is None:
        print("REPRO-FAIL never claimed GatherPlants with worker ref")
        return 1
    print("loop pause", http("POST", "/v1/control/daemon/pause", {}))
    time.sleep(2.0)
    print("paused", actions.get_paused(c), "tick", tick(c))
    c.run_lua(f"df.unit.find({UID}).counters2.hunger_timer = 39041")
    link(c, target, "BEFORE")
    result = actions.suspend_job(c, target, unit=UID)
    print("SUSPEND ok=", result.ok, "reason=", result.reason,
          "detail=", result.detail, flush=True)
    link(c, target, "AFTER-PAUSED")
    print("loop resume", http("POST", "/v1/control/daemon/resume", {}))
    for i in range(16):
        time.sleep(3.0)
        link(c, target, f"AFTER+{i}")
    print("loop pause", http("POST", "/v1/control/daemon/pause", {}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
