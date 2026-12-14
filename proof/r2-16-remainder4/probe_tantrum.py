#!/usr/bin/env python3
"""Phase D: witnessed tantrum -> open (needs_trial, discovered)
case for interrogation. Manufacture: citizens clustered,
Olon (5409, ANGER_PROPENSITY 87 per vg234) stress set high,
others 0 — same staging as proof/vg234-r216, but clustered
tight so witnesses report. Scratch RPC 5101 only."""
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


def crimes(c):
    st = observe.collect(c, sections=("justice", "reports"),
                         timeout=120.0)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    assert actions.get_paused(c) is True
    # Let Ral's beating finish first (sheriff free afterwards).
    actions.set_paused(c, False)
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        n = int(c.run_lua(
            "print(#df.global.ui.punishments)").split()[-1])
        log(f"punishments={n}")
        if n == 0:
            break
        time.sleep(5)
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["staging"] = c.run_lua(r"""
local spots = {{95,93},{96,93},{97,93},{95,94},{96,94},{97,94},{96,95}}
local i = 0
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    i = i + 1
    local s = spots[i]
    if s then dfhack.units.teleport(u, {x=s[1], y=s[2], z=175}) end
    u.status.current_soul.personality.stress_level =
      (u.id == 5409) and 500000 or 0
    print('citizen', u.id, u.pos.x, u.pos.y, u.pos.z,
          'stress', u.status.current_soul.personality.stress_level)
  end
end
print('active', df.global.ui.justice_active,
      'tick', df.global.cur_year_tick)
""").strip()
    log(result["staging"])
    actions.set_paused(c, False)
    deadline = time.monotonic() + 900
    found = None
    while time.monotonic() < deadline:
        time.sleep(5)
        st = crimes(c)
        j = st.get("justice") or {}
        ann = [a.get("text") for a in
               (st.get("reports") or {}).get("announcements") or []]
        rows = [(cr.get("id"), cr.get("mode"),
                 (cr.get("flags") or {}).get("discovered"),
                 (cr.get("flags") or {}).get("needs_trial"),
                 (cr.get("flags") or {}).get("sentenced"),
                 cr.get("witness_count"))
                for cr in j.get("crimes") or []]
        result["polls"].append({"crimes": rows, "ann_tail": ann[-2:]})
        log(f"crimes={rows} ann={ann[-2:]}")
        for cr in j.get("crimes") or []:
            f = cr.get("flags") or {}
            if f.get("needs_trial") and f.get("discovered"):
                found = cr
        if found:
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["open_case"] = found
    st = crimes(c)
    result["final_justice"] = st.get("justice")
    result["announcements"] = [
        a.get("text") for a in
        (st.get("reports") or {}).get("announcements") or []]
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print("OPEN_CASE" if found else "NO_OPEN_CASE")
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main())
