#!/usr/bin/env python3
"""Dump justice-adjacent structure fields on scratch RPC 5074."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5074, timeout=120.0)
print(c.run_lua(r"""
local function fields(name, obj)
  local ks = {}
  local ok, err = pcall(function()
    for k, v in pairs(obj) do ks[#ks+1] = tostring(k) end
  end)
  table.sort(ks)
  print(name, ok and table.concat(ks, ',') or ('ERR '..tostring(err)))
end
fields('ui', df.global.ui)
fields('plotinfo', df.global.plotinfo)
-- any ui/plotinfo field whose name smells justice/jail/chain/cage
for _, pair in ipairs({{'ui', df.global.ui},
                       {'plotinfo', df.global.plotinfo}}) do
  for k, v in pairs(pair[2]) do
    local lk = string.lower(tostring(k))
    if lk:find('just') or lk:find('jail') or lk:find('chain')
       or lk:find('cage') or lk:find('prison') or lk:find('reserv')
       or lk:find('punish') or lk:find('crime') then
      print('MATCH', pair[1], k, type(v), tostring(v))
    end
  end
end
-- viewscreen types with justice in the name
for k, v in pairs(df) do
  local lk = string.lower(tostring(k))
  if lk:find('justice') then print('DFTYPE', k, type(v)) end
end
"""))
print(c.run_lua(r"""
-- chain/cage items in stock: material identity
for _, it in ipairs(df.global.world.items.all) do
  local t = df.item_type[it:getType()]
  if t == 'CHAIN' or t == 'CAGE' then
    local mat = dfhack.matinfo.decode(it)
    print(t, it.id, 'mat_type', it.mat_type, 'mat_index', it.mat_index,
      'mat', mat and mat:toString() or '?',
      'flags.forbid', it.flags.forbid, 'in_job', it.flags.in_job,
      'pos', it.pos.x, it.pos.y, it.pos.z)
  end
end
-- citizens
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    print('citizen', u.id, dfhack.units.getReadableName(u),
      u.pos.x, u.pos.y, u.pos.z, 'histfig', u.hist_figure_id)
  end
end
print('buildings:')
for _, b in ipairs(df.global.world.buildings.all) do
  print(' b', b.id, df.building_type[b:getType()], b.centerx,
    b.centery, b.z, 'is_room', b.is_room, 'owner', b.owner_id)
end
"""))
