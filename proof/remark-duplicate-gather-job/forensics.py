#!/usr/bin/env python
"""One-off forensics after probe run 2: why did jobs 92/93 vanish?

Reads the game's recent reports for Gather Plants cancellations and
checks dwarf 5412's current state. Read-only; game stays paused.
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

REPORTS_LUA = r"""
local out = dfh_arr()
local all = df.global.world.status.announcements
local n = #all
local from = math.max(0, n - 30)
for i = from, n - 1 do
  local r = all[i]
  out[#out + 1] = {
    i = i,
    year = dfh_try(function() return r.year end, nil),
    time = dfh_try(function() return r.time end, nil),
    type = dfh_try(function() return tostring(r.type) end, nil),
    text = dfh_try(function() return r.text end, nil),
    pos = dfh_try(function()
      return dfh_arr({r.pos.x, r.pos.y, r.pos.z}) end, nil),
  }
end
result = {ok = true, total = n, reports = out}
dfh_print(result)
"""

UNIT_LUA = r"""
local u = nil
for _, cand in ipairs(df.global.world.units.active) do
  if cand.id == PARAMS.unit_id then u = cand break end
end
if u == nil then
  result = {ok = false, error = 'no such unit'}
else
  local job = dfh_try(function() return u.job.current_job end, nil)
  result = {ok = true, unit_id = u.id,
            pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
            job_id = job and job.id or nil,
            job_type = job and tostring(df.job_type[job.job_type]) or nil}
end
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    print("paused:", actions.get_paused(client),
          "tick:", client.run_lua(
              "print(df.global.cur_year_tick)").strip())
    reps = client.run_lua_json(PRELUDE + "\n" + REPORTS_LUA, timeout=30.0)
    print("reports total:", reps.get("total"))
    for r in reps.get("reports") or []:
        txt = (r.get("text") or "")
        if "ather" in txt or "ancel" in txt or "Gather" in txt:
            print(json.dumps(r))
    unit = client.run_lua_json(
        PRELUDE + "\nPARAMS = {unit_id = 5412}\n" + UNIT_LUA, timeout=30.0)
    print("unit 5412:", json.dumps(unit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
