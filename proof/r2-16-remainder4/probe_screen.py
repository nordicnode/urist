#!/usr/bin/env python3
"""Phase B: open the justice screen (j) with sheriff seated;
does justice_active flip? Also dump viewscreen_justicest fields.
Scratch RPC 5101 / display :201 only."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, ui  # noqa: E402

OUT = Path(sys.argv[1])
result: dict = {}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def state(c, label):
    out = c.run_lua(r"""
print('active', df.global.ui.justice_active)
print('focus', dfhack.gui.getCurFocus())
local scr = dfhack.gui.getCurViewscreen()
print('screen_type', scr and scr._type or 'nil')
if scr then
  local keys = {}
  for k, _ in pairs(scr) do keys[#keys+1] = tostring(k) end
  table.sort(keys)
  print('screen_keys', table.concat(keys, ','))
end
""").strip()
    result[label] = out
    log(f"{label}:\n{out}")
    return out


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    assert actions.get_paused(c) is True
    wid = ui.df_window_id(":201")
    result["wid"] = wid
    log(f"wid={wid}")
    state(c, "before")
    ui._keys(wid, ":201", sys.argv[2] if len(sys.argv)>2 else "j")
    time.sleep(1.5)
    state(c, "after_j")
    # Let it render a few frames unpaused? Screen pauses game.
    time.sleep(2)
    state(c, "after_j_wait")
    ui._keys(wid, ":201", "Escape")
    time.sleep(1.0)
    state(c, "after_escape")
    # Run 2000 ticks, check again.
    actions.set_paused(c, False)
    t0 = int(c.run_lua("print(df.global.cur_year_tick)").split()[-1])
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        out = c.run_lua("print(df.global.cur_year_tick, "
                        "df.global.ui.justice_active)").split()
        if out[1] == "true" or int(out[0]) - t0 >= 2000:
            break
        time.sleep(5)
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    state(c, "after_run")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
