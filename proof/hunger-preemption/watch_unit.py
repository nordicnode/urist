#!/usr/bin/env python3
"""Watch a unit while driving the scratch clock manually.

Loop paused (planner not interfering); each poll re-unpauses via
Lua pause_state=false (daemon advance re-pauses periodically).
Usage: watch_unit.py <uid> <seconds> [job_id]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import client, http  # noqa: E402

UID = int(sys.argv[1]) if len(sys.argv) > 1 else 5412
SECONDS = float(sys.argv[2]) if len(sys.argv) > 2 else 90
JID = int(sys.argv[3]) if len(sys.argv) > 3 else 89

LUA = """
local u = df.unit.find(%d)
local job = nil
local node = df.global.world.jobs.list
while node ~= nil do
  if node.item ~= nil and node.item.id == %d then job = node.item break end
  node = node.next
end
print('tick=' .. df.global.cur_year_tick
  .. ' hunger=' .. u.counters2.hunger_timer
  .. ' thirst=' .. u.counters2.thirst_timer
  .. ' sleep=' .. u.counters2.sleepiness_timer
  .. ' unit_job=' .. tostring(u.job.current_job ~= nil
       and u.job.current_job.id or nil)
  .. ':' .. tostring(u.job.current_job ~= nil
       and df.job_type[u.job.current_job.job_type] or nil)
  .. ' job%d=' .. tostring(job ~= nil)
  .. ' suspend=' .. tostring(job ~= nil and job.flags.suspend)
  .. ' worker=' .. tostring(job ~= nil
       and dfhack.job.getWorker(job) ~= nil
       and dfhack.job.getWorker(job).id or nil)
  .. ' pos=' .. u.pos.x .. ',' .. u.pos.y .. ',' .. u.pos.z)
""" % (UID, JID, JID)


def main():
    c = client()
    print(http("POST", "/v1/control/daemon/pause", {}))
    deadline = time.monotonic() + SECONDS
    last = None
    while time.monotonic() < deadline:
        c.run_lua("df.global.pause_state=false")
        out = c.run_lua(LUA).strip()
        # print on change of job/hunger band, else every poll
        print(out, flush=True)
        last = out
        time.sleep(4.0)
    c.run_lua("df.global.pause_state=true")
    print("final", last)


if __name__ == "__main__":
    main()
