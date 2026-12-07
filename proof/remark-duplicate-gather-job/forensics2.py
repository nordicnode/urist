#!/usr/bin/env python
"""One-off forensics 2: list EVERY GatherPlants job in the fort with
pos/worker/suspend, to check whether jobs 92/93 moved off the tile
instead of vanishing. Read-only; game stays paused.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

WT = Path("/home/hatch/workspace/df-agent-harness-worktrees"
          "/remark-duplicate-gather-job")
sys.path.insert(0, str(WT / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.actions import _LUA_DIR  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

PRELUDE = (_LUA_DIR / "json.lua").read_text()

ALL_JOBS_LUA = r"""
local out = dfh_arr()
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  local job = node.item
  if job ~= nil and tostring(df.job_type[job.job_type]) == 'GatherPlants' then
    out[#out + 1] = {
      id = job.id,
      pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z}),
      suspend = dfh_try(function() return job.flags.suspend end, nil),
      worker = dfh_try(function()
        local w = dfhack.job.getWorker(job)
        return w and w.id or nil end, nil),
    }
  end
  node = node.next
end
result = {ok = true, count = #out, jobs = out}
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    print("paused:", actions.get_paused(client),
          "tick:", client.run_lua(
              "print(df.global.cur_year_tick)").strip())
    res = client.run_lua_json(PRELUDE + "\n" + ALL_JOBS_LUA, timeout=30.0)
    print("GatherPlants jobs in fort:", res.get("count"))
    for j in res.get("jobs") or []:
        print(json.dumps(j))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
