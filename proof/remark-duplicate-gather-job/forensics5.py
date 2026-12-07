#!/usr/bin/env python
"""One-off forensics 5: dump the full field list of the ungatherable
MUSKMELON at (64,31,179) vs a live shrub, to find what differs.
Read-only; game stays paused.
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

DUMP_LUA = r"""
local function dump_plant(x, y, z)
  for _, p in ipairs(df.global.world.plants.all) do
    if p.pos.x == x and p.pos.y == y and p.pos.z == z then
      local fields = dfh_arr()
      for k, v in pairs(p) do
        local tv = type(v)
        if tv == 'number' or tv == 'string' or tv == 'boolean' then
          fields[#fields + 1] = tostring(k) .. '=' .. tostring(v)
        elseif tv == 'table' then
          -- vector-like: try # and ipairs count
          local n = dfh_try(function() return #v end, nil)
          fields[#fields + 1] = tostring(k) .. '=<table#'
            .. tostring(n) .. '>'
        else
          fields[#fields + 1] = tostring(k) .. '=<' .. tv .. '>'
        end
      end
      local raw = dfh_try(function()
        return df.global.world.raws.plants.all[p.material] end, nil)
      return {pos = dfh_arr({x, y, z}),
              species = raw and raw.id or nil,
              fields = fields}
    end
  end
  return {pos = dfh_arr({x, y, z}), species = nil, fields = dfh_arr()}
end
-- A live shrub for comparison: the first live shrub found near
-- the centroid (51,42,179).
local comp = nil
local bestd = nil
for _, p in ipairs(df.global.world.plants.all) do
  if p.flags.is_shrub then
    local b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y, p.pos.z)
    local dead = false
    if b then
      local tt = b.tiletype[p.pos.x % 16][p.pos.y % 16]
      dead = df.tiletype.attrs[tt].special == df.tiletype_special.DEAD
    end
    if not dead and p.pos.z == 179 then
      local d = math.abs(p.pos.x - 51) + math.abs(p.pos.y - 42)
      if bestd == nil or d < bestd then
        bestd = d comp = p
      end
    end
  end
end
local out = dfh_arr()
out[#out + 1] = dump_plant(64, 31, 179)
out[#out + 1] = dump_plant(44, 94, 179)
if comp ~= nil then
  out[#out + 1] = dump_plant(comp.pos.x, comp.pos.y, comp.pos.z)
end
result = {ok = true, plants = out}
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    print("paused:", actions.get_paused(client),
          "tick:", client.run_lua(
              "print(df.global.cur_year_tick)").strip())
    res = client.run_lua_json(PRELUDE + "\n" + DUMP_LUA, timeout=30.0)
    for p in res.get("plants") or []:
        print(json.dumps(p, indent=None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
