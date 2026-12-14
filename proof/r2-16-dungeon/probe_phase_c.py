#!/usr/bin/env python3
"""Phase C: cage flag+room (chain occupied) — isolate B downgrade.

B (flag only, cage free, chain occupied) downgraded criminal 5408.
C restores is_room on both restraints (flag already true) and
stages another sentence: jailed in cage #8 => both bits required
and wooden cage eligible; downgrade => cage ineligible/chain-only.
"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from probe_dungeon import DFHackClient, actions, log, mandate_cycle

c = DFHackClient("127.0.0.1", 5074, timeout=300.0)
actions.set_paused(c, True)
setup = c.run_lua(r"""
for _, b in ipairs(df.global.world.buildings.all) do
  local t = df.building_type[b:getType()]
  if t == 'Chain' or t == 'Cage' then
    b.is_room = true
    print(t, b.id, 'is_room', b.is_room, 'justice', b.flags.justice)
  end
end
dfhack.job.checkBuildingsNow()
""").strip()
log("phaseC_setup:\n" + setup)
verdict, samples = mandate_cycle(c, "C(cage flag+room)")
actions.set_paused(c, True)
out = {"setup": setup, "verdict": verdict, "samples": samples}
Path(sys.argv[1]).write_text(json.dumps(out, indent=2))
log(f"PHASE-C {verdict}")
