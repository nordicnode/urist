#!/usr/bin/env python3
"""Phase E: isolate justice_active flip on a FRESH fort.
Steps, checking the flag after each: baseline (no officer),
z status open, Right x4 (Justice tab highlight), Enter
(justice screen), Escape x2; then sheriff via nobles screen,
check; z, check; Right x4, check; Enter, check; Escape x2.
Scratch RPC 5101 / display :201 only. No manufacture."""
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
result: dict = {"steps": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check(c, label):
    out = c.run_lua(
        "print(dfhack.gui.getCurFocus(), "
        "df.global.ui.justice_active, df.global.cur_year_tick)"
    ).strip()
    result["steps"].append([label, out])
    log(f"{label}: {out}")
    return out


def keys(c, wid, label, *ks):
    for k in ks:
        ui._keys(wid, ":201", k)
        time.sleep(0.7)
    return check(c, label)


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    assert actions.get_paused(c) is True
    wid = ui.df_window_id(":201")
    check(c, "baseline_no_officer")
    keys(c, wid, "z_open_no_officer", "z")
    keys(c, wid, "right1_no_officer", "Right")
    keys(c, wid, "right4_no_officer", "Right", "Right", "Right")
    keys(c, wid, "enter_justice_no_officer", "Return")
    keys(c, wid, "escape1_no_officer", "Escape")
    keys(c, wid, "escape2_no_officer", "Escape")

    r = actions.appoint_noble(c, "sheriff", 5408, display=":201",
                              timeout=120.0)
    result["appoint"] = {"ok": r.ok, "reason": r.reason}
    log(f"appoint {result['appoint']}")
    check(c, "after_sheriff_appoint")
    keys(c, wid, "z_open_sheriff", "z")
    keys(c, wid, "right1_sheriff", "Right")
    keys(c, wid, "right4_sheriff", "Right", "Right", "Right")
    keys(c, wid, "enter_justice_sheriff", "Return")
    # Dump justice screen fields while open.
    result["justice_screen"] = c.run_lua(r"""
local s = dfhack.gui.getCurViewscreen()
print('type', s and s._type)
if s and s.jails_present ~= nil then
  print('jails', s.jails_present, s.jails_needed,
        'cases', #s.cases, 'convictions', #s.convictions,
        'convicts', #s.convicts, 'cur_column', s.cur_column,
        'count_recent', s.count_recent, 'count_cold', s.count_cold)
end
""").strip()
    log(result["justice_screen"])
    keys(c, wid, "escape1_sheriff", "Escape")
    keys(c, wid, "escape2_sheriff", "Escape")
    actions.set_paused(c, True)
    OUT.write_text(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
