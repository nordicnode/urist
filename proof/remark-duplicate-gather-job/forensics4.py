#!/usr/bin/env python
"""One-off forensics 4: why can't the MUSKMELON at (64,31,179) (and
the BROAD_BEAN at (44,94,179)) be gathered? Check the plant's
growths, tile shape/material by NAME, and compare against a shrub
that gathered fine (the HEMP at (52,26,179) is gone; use a nearby
live shrub on the same level). Read-only; game stays paused.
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

PLANT_LUA = r"""
local function describe(x, y, z)
  local b = dfhack.maps.getTileBlock(x, y, z)
  local tile = nil
  if b then
    local tt = b.tiletype[x % 16][y % 16]
    local attrs = df.tiletype.attrs[tt]
    tile = {
      shape = tostring(df.tiletype_shape[attrs.shape]),
      material = tostring(df.tiletype_material[attrs.material]),
      special = tostring(df.tiletype_special[attrs.special]),
    }
  end
  local found = nil
  for _, p in ipairs(df.global.world.plants.all) do
    if p.pos.x == x and p.pos.y == y and p.pos.z == z then
      local raw = dfh_try(function()
        return df.global.world.raws.plants.all[p.material] end, nil)
      local growths = dfh_try(function() return #p.growths end, nil)
      local ginfo = dfh_arr()
      if growths ~= nil and growths > 0 then
        for i = 0, growths - 1 do
          local g = dfh_try(function() return p.growths[i] end, nil)
          if g ~= nil then
            ginfo[#ginfo + 1] = {
              id = dfh_try(function() return g.id end, nil),
              timing = dfh_try(function()
                return dfh_arr({g.timing_start, g.timing_end}) end, nil),
            }
          end
        end
      end
      found = {species = raw and raw.id or nil,
               is_shrub = p.flags.is_shrub,
               growth_count = growths,
               growths = ginfo}
      break
    end
  end
  return {pos = dfh_arr({x, y, z}), tile = tile, plant = found}
end
local out = dfh_arr()
for _, t in ipairs(PARAMS.targets) do
  out[#out + 1] = describe(t[1], t[2], t[3])
end
result = {ok = true, date = df.global.cur_year .. '-'
  .. tostring(df.global.cur_year_tick), targets = out}
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    print("paused:", actions.get_paused(client),
          "tick:", client.run_lua(
              "print(df.global.cur_year_tick)").strip())
    targets = [[64, 31, 179], [44, 94, 179], [53, 31, 179],
               [52, 26, 179], [50, 40, 179]]
    lua_targets = "{" + ", ".join(
        "{" + ",".join(str(v) for v in t) + "}" for t in targets) + "}"
    code = (PRELUDE + "\nPARAMS = {targets = " + lua_targets + "}\n"
            + PLANT_LUA)
    res = client.run_lua_json(code, timeout=30.0)
    print("date:", res.get("date"))
    for t in res.get("targets") or []:
        print(json.dumps(t))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
