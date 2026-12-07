#!/usr/bin/env python
"""One-off forensics 6: read the plant RAWs for the two ungatherable
species (MUSKMELON 58, BROAD_BEAN 38) vs two that gathered fine
(HEMP, FINGER_MILLET) — growth timings, flags. The plant instance
has no growths field; growths live in the raw. Read-only.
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

RAW_LUA = r"""
local out = dfh_arr()
for _, want in ipairs(PARAMS.species) do
  local found = nil
  for _, raw in ipairs(df.global.world.raws.plants.all) do
    if raw.id == want then
      local growths = dfh_arr()
      local okg, gl = pcall(function() return raw.growths end)
      if okg and gl ~= nil then
        for _, g in ipairs(gl) do
          growths[#growths + 1] = {
            id = dfh_try(function() return g.id end, nil),
            name = dfh_try(function() return g.name end, nil),
            timing = dfh_try(function()
              return dfh_arr({g.timing_start, g.timing_end}) end, nil),
          }
        end
      end
      local flags = dfh_arr()
      local okf, fl = pcall(function() return raw.flags end)
      if okf and fl ~= nil then
        for k, v in pairs(fl) do
          if v == true then flags[#flags + 1] = tostring(k) end
        end
      end
      found = {id = raw.id,
               flags = flags,
               growths = growths,
               growdur = dfh_try(function() return raw.growdur end, nil)}
      break
    end
  end
  out[#out + 1] = found or {id = want, error = 'no such raw'}
end
result = {ok = true, year = df.global.cur_year,
          year_tick = df.global.cur_year_tick, raws = out}
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    print("paused:", actions.get_paused(client),
          "tick:", client.run_lua(
              "print(df.global.cur_year_tick)").strip())
    species = ["MUSKMELON", "BROAD_BEAN", "HEMP", "FINGER_MILLET"]
    lua_list = "{" + ",".join('"%s"' % s for s in species) + "}"
    code = (PRELUDE + "\nPARAMS = {species = " + lua_list + "}\n"
            + RAW_LUA)
    res = client.run_lua_json(code, timeout=30.0)
    print("year:", res.get("year"), "year_tick:", res.get("year_tick"))
    for r in res.get("raws") or []:
        print(json.dumps(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
