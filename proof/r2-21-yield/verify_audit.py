#!/usr/bin/env python3
"""Restart-2 live re-verification of the audit reads (paused,
read-only): seed caps, sheep/goat grazer, pregnancy_timer,
FarmPlot fields, animal labors. Scratch :187 / RPC 5087."""
import json
import sys
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/r2-21-yield")
sys.path.insert(0, str(WT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402

LUA = r"""
local json = require('json')
local out = {}
out.specific_seed_cap = df.global.d_init.specific_seed_cap
out.fortress_seed_cap = df.global.d_init.fortress_seed_cap
for _, raw in ipairs(df.global.world.raws.creatures.all) do
  if raw.creature_id == 'SHEEP' or raw.creature_id == 'GOAT' then
    local g = {}
    for i, caste in ipairs(raw.caste) do
      g[#g+1] = {caste=i-1, grazer=caste.misc.grazer}
    end
    out[raw.creature_id] = g
  end
end
for _, b in ipairs(df.global.world.buildings.all) do
  if b:getType() == df.building_type.FarmPlot then
    local fields = {}
    for k, v in pairs(b) do fields[#fields+1] = tostring(k) end
    table.sort(fields)
    out.farmplot_fields = fields
    local ff = {}
    for k, v in pairs(b.farm_flags) do ff[tostring(k)] = tostring(v) end
    out.farm_flags = ff
    break
  end
end
local animals = {}
for _, u in ipairs(df.global.world.units.active) do
  if u.race ~= df.global.ui.race_id then
    animals[#animals+1] = {id=u.id,
      race=df.creature_raw.find(u.race).creature_id,
      sex=u.sex, pregnancy_timer=u.pregnancy_timer}
  end
end
out.animals = animals
local labors = {}
for i = 0, 200 do
  local n = df.unit_labor[i]
  if n and (tostring(n):find('ANIMAL')
            or tostring(n):find('CARE')) then
    labors[#labors+1] = tostring(n)
  end
end
out.animal_labors = labors
print(json.encode(out))
"""

if __name__ == "__main__":
    c = DFHackClient("127.0.0.1", 5087, timeout=60)
    print(json.dumps(c.run_lua_json(LUA, timeout=60), indent=1))
