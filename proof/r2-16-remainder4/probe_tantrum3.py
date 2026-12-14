#!/usr/bin/env python3
"""Phase D3: berserk manufacture (unit 5407 mood=Berserk,
clustered citizens as witnesses) -> witnessed attack crime,
open case for interrogation. Scratch RPC 5101 only."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, observe  # noqa: E402

OUT = Path(sys.argv[1])
result: dict = {"polls": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    actions.set_paused(c, True)
    result["staging"] = c.run_lua(r"""
local spots = {}
for dx=-2,2 do for dy=-2,2 do
  spots[#spots+1] = {96+dx, 94+dy} end end
local i = 0
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    i = i + 1
    local s = spots[((i-1) % #spots) + 1]
    dfhack.units.teleport(u, {x=s[1], y=s[2], z=175})
  end
end
local b = df.unit.find(5407)
b.status.current_soul.personality.traits.ANGER_PROPENSITY=100 b.status.current_soul.personality.stress_level=500000
print('clustered', i, 'tantrum-candidate', b.id, b.name.first_name,
      'mood', b.mood, 'tick', df.global.cur_year_tick)
""").strip()
    log(result["staging"])
    actions.set_paused(c, False)
    deadline = time.monotonic() + 420
    found = False
    while time.monotonic() < deadline:
        time.sleep(4)
        out = c.run_lua(r"""
print(df.global.cur_year_tick, #df.global.world.crimes.all)
for _, cr in ipairs(df.global.world.crimes.all) do
  print('crime', cr.id, cr.mode, cr.criminal,
        cr.flags.discovered, cr.flags.needs_trial,
        cr.flags.sentenced, #cr.witnesses)
end
""").strip()
        result["polls"].append(out)
        log(out.replace("\n", " | "))
        if "true\ttrue" in out:
            found = True
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    st = observe.collect(c, sections=("justice", "reports"),
                         timeout=120.0)
    result["final_justice"] = st.get("justice")
    result["announcements"] = [
        a.get("text") for a in
        (st.get("reports") or {}).get("announcements") or []]
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print("OPEN_CASE" if found else "NO_OPEN_CASE")
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main())
