#!/usr/bin/env python
"""One-off forensics 3: what is the tile at the target shrub, and can a
dwarf stand there? Read-only; game stays paused.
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

TILE_LUA = r"""
local function tileinfo(x, y, z)
  local b = dfhack.maps.getTileBlock(x, y, z)
  if b == nil then return {x = x, y = y, z = z, block = false} end
  local tt = b.tiletype[x % 16][y % 16]
  local attrs = df.tiletype.attrs[tt]
  local occ = b.occupancy[x % 16][y % 16]
  return {x = x, y = y, z = z,
          shape = tostring(attrs.shape),
          material = tostring(attrs.material),
          special = tostring(attrs.special),
          walkable = dfh_try(function()
            return dfhack.maps.isWalkable(x, y, z) end, nil),
          unit = occ.unit,
          building = tostring(occ.building)}
end
local out = dfh_arr()
for dy = -2, 2 do
  for dx = -2, 2 do
    out[#out + 1] = tileinfo(PARAMS.x + dx, PARAMS.y + dy, PARAMS.z)
  end
end
-- The plant itself at the target tile.
for _, p in ipairs(df.global.world.plants.all) do
  if p.pos.x == PARAMS.x and p.pos.y == PARAMS.y and p.pos.z == PARAMS.z then
    local raw = dfh_try(function()
      return df.global.world.raws.plants.all[p.material] end, nil)
    result = {ok = true, tiles = out,
              plant = {species = raw and raw.id or nil,
                       is_shrub = p.flags.is_shrub,
                       flags = dfh_dump(p.flags)}}
    dfh_print(result)
    return
  end
end
result = {ok = false, error = 'no plant at tile', tiles = out}
dfh_print(result)
"""


def main() -> int:
    client = DFHackClient("127.0.0.1", 5013, timeout=30.0)
    print("paused:", actions.get_paused(client),
          "tick:", client.run_lua(
              "print(df.global.cur_year_tick)").strip())
    code = (PRELUDE + "\nPARAMS = {x = 44, y = 94, z = 179}\n" + TILE_LUA)
    res = client.run_lua_json(code, timeout=30.0)
    print("plant:", json.dumps(res.get("plant")))
    for t in res.get("tiles") or []:
        print(json.dumps(t))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
