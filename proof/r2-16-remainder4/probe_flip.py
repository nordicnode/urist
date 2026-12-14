#!/usr/bin/env python3
"""R2-16 remainder4 phase A: does UI sheriff appointment flip
justice_active? Scratch RPC 5101 / display :201 only.

Prior proofs appointed by lua row-fill and justice_active stayed
false; appoint_noble drives the real nobles screen, never tested
for the flip. Manufacture: none in this phase.
"""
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
result: dict = {}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def justice(c):
    st = observe.collect(c, sections=("justice", "status"),
                         timeout=120.0)
    return st.get("justice"), st.get("status")


def lua_state(c):
    return c.run_lua(r"""
local ui = df.global.ui
print('justice_active', ui.justice_active)
print('tick', df.global.cur_year_tick)
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u) then
    local pos = dfhack.units.getNoblePositions(u)
    local names = {}
    if pos then for _, p in ipairs(pos) do
      names[#names+1] = tostring(p.position.code) end end
    print('citizen', u.id, u.name.first_name,
          'hf', u.hist_figure_id, 'positions',
          table.concat(names, ','))
  end
end
""").strip()


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    assert actions.get_paused(c) is True
    j, st = justice(c)
    result["baseline"] = {"justice": j, "status_date": st.get("date"),
                          "citizens": st.get("citizens")}
    result["baseline_lua"] = lua_state(c)
    log(f"baseline active={j.get('justice_active')} "
        f"officers={j.get('officers')}")
    log(result["baseline_lua"])

    # Pick a citizen who is not the expedition leader: parse lua.
    citizens = []
    for line in result["baseline_lua"].splitlines():
        parts = line.split()
        if parts and parts[0] == "citizen":
            citizens.append((int(parts[1]), line))
    sheriff = citizens[1][0] if len(citizens) > 1 else citizens[0][0]
    result["sheriff_unit"] = sheriff
    log(f"appointing sheriff unit {sheriff} via nobles screen")
    try:
        r = actions.appoint_noble(c, "sheriff", sheriff,
                                  display=":201", timeout=120.0)
        result["appoint"] = {"ok": r.ok, "reason": r.reason,
                             "after": r.after, "detail": r.detail}
    except Exception as exc:  # noqa: BLE001 - recorded as result
        result["appoint"] = {"ok": False, "error": repr(exc)}
    log(f"appoint result {result['appoint']}")

    j, st = justice(c)
    result["after_appoint"] = {"justice": j}
    result["after_appoint_lua"] = lua_state(c)
    log(f"after appoint active={j.get('justice_active')} "
        f"officers={j.get('officers')}")
    log(result["after_appoint_lua"])

    # Run ~4000 ticks, polling the flag.
    actions.set_paused(c, False)
    polls = []
    deadline = time.monotonic() + 900
    start_tick = None
    while time.monotonic() < deadline:
        out = c.run_lua(
            "print(df.global.cur_year_tick, "
            "df.global.ui.justice_active)").strip().split()
        tick, active = int(out[0]), out[1]
        if start_tick is None:
            start_tick = tick
        polls.append([tick, active])
        log(f"tick={tick} active={active}")
        if active == "true" or tick - start_tick >= 4000:
            break
        time.sleep(10)
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["polls"] = polls
    j, st = justice(c)
    result["final"] = {"justice": j}
    result["final_lua"] = lua_state(c)
    log(f"final active={j.get('justice_active')}")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
