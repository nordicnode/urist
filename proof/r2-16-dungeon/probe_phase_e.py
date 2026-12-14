#!/usr/bin/env python3
"""Phase E: cage material manufacture (ash -> iron), flag+room.

C downgraded with wooden cage flag+room free, chain occupied.
E changes cage item+building material to iron (recorded
manufacture) and stages another sentence: jailed in cage =>
wooden cage ineligible, metal cage eligible; downgrade =>
cage type not a prison restraint in 47.05 (chain-only).
"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from probe_dungeon import DFHackClient, actions, log, mandate_cycle

c = DFHackClient("127.0.0.1", 5074, timeout=300.0)
actions.set_paused(c, True)
setup = c.run_lua(r"""
local iron = dfhack.matinfo.find('INORGANIC:IRON')
print('iron', iron.type, iron.index)
for _, b in ipairs(df.global.world.buildings.all) do
  if df.building_type[b:getType()] == 'Cage' then
    b.mat_type = iron.type; b.mat_index = iron.index
    for _, ci in ipairs(b.contained_items) do
      ci.item.mat_type = iron.type
      ci.item.mat_index = iron.index
      local mat = dfhack.matinfo.decode(ci.item)
      print('cage', b.id, 'item mat', mat and mat:toString() or '?',
        'is_room', b.is_room, 'justice', b.flags.justice)
    end
  end
end
dfhack.job.checkBuildingsNow()
""").strip()
log("phaseE_setup:\n" + setup)
verdict, samples = mandate_cycle(c, "E(iron cage flag+room)")
actions.set_paused(c, True)
Path(sys.argv[1]).write_text(json.dumps(
    {"setup": setup, "verdict": verdict, "samples": samples},
    indent=2))
log(f"PHASE-E {verdict}")
