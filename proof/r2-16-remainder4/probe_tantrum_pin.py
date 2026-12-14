#!/usr/bin/env python3
"""Phase D4: pin citizens clustered, Olon stress pinned,
until a needs_trial crime appears. Teleport/stress are
recorded manufacture; tantrum + crime are game mechanics.
Scratch RPC 5101 only."""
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


PIN = r"""
local spots = {{96,94},{95,93},{97,93},{95,94},{97,94},
               {95,95},{97,95},{96,93},{96,95}}
local i = 0
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    i = i + 1
    local s = spots[((i-1) % #spots) + 1]
    dfhack.units.teleport(u, {x=s[1], y=s[2], z=175})
    u.status.current_soul.personality.stress_level =
      (u.id == 5409) and 500000 or 0
  end
end
print(df.global.cur_year_tick, #df.global.world.crimes.all)
for _, cr in ipairs(df.global.world.crimes.all) do
  print('crime', cr.id, cr.mode, cr.criminal,
        cr.flags.discovered, cr.flags.needs_trial,
        cr.flags.sentenced, #cr.witnesses)
end
"""


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    actions.set_paused(c, False)
    deadline = time.monotonic() + 420
    found = False
    while time.monotonic() < deadline:
        out = c.run_lua(PIN).strip()
        result["polls"].append(out)
        log(out.replace("\n", " | "))
        if "true\ttrue" in out:
            found = True
            break
        time.sleep(6)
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
