#!/usr/bin/env python3
"""Phase F: justice screen with an open case; press i
(interrogate), dump choices/status, screenshot. Does not
confirm a target yet. Scratch RPC 5101 / :201 only."""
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


def dump(c, label):
    out = c.run_lua(r"""
local s = dfhack.gui.getCurViewscreen()
print('focus', dfhack.gui.getCurFocus(), 'type', s and s._type)
if s and s.jails_present ~= nil then
  print('jails', s.jails_present, s.jails_needed,
        'cases', #s.cases, 'convictions', #s.convictions,
        'convicts', #s.convicts, 'cur_column', s.cur_column,
        'cursor_right', s.cursor_right,
        'sel_current', s.sel_idx_current,
        'sel_recent', s.sel_idx_recent, 'sel_cold', s.sel_idx_cold,
        'count_recent', s.count_recent, 'count_cold', s.count_cold,
        'cold_cases', s.cold_cases)
  for i, cr in ipairs(s.cases) do
    print('case', i, cr.id, cr.mode, cr.criminal,
          cr.flags.discovered, cr.flags.needs_trial)
  end
  print('interrogate_choices', #s.interrogate_choices)
  for i, u in ipairs(s.interrogate_choices) do
    print('choice', i, u.id, u.name.first_name)
  end
  print('interrogate_status', #s.interrogate_status)
  for i, st in ipairs(s.interrogate_status) do
    print('status', i, type(st), tostring(st))
  end
  print('convict_choices', #s.convict_choices)
  for i, u in ipairs(s.convict_choices) do
    print('convict_choice', i, u.id, u.name.first_name)
  end
end
""").strip()
    result[label] = out
    log(f"{label}:\n{out}")
    return out


def open_justice(c, wid):
    ui._keys(wid, ":201", "z")
    time.sleep(1.0)
    for _ in range(8):
        out = c.run_lua(r"""
local s = dfhack.gui.getCurViewscreen()
local p = s and s.parent
print(dfhack.gui.getCurFocus(),
      p and p.page_cursor or -1,
      p and p.visible_pages[p.page_cursor] or -1)
""").strip()
        log(f"status nav: {out}")
        parts = out.split()
        if len(parts) >= 3 and parts[-1] == "7":
            break
        ui._keys(wid, ":201", "Right")
        time.sleep(0.6)
    ui._keys(wid, ":201", "Return")
    time.sleep(1.2)


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    assert actions.get_paused(c) is True
    wid = ui.df_window_id(":201")
    open_justice(c, wid)
    dump(c, "justice_open")
    ui._screenshot(":201", Path("/tmp/r216r4-justice-open-case.png"))
    ui._keys(wid, ":201", "i")
    time.sleep(1.2)
    dump(c, "after_i")
    ui._screenshot(":201", Path("/tmp/r216r4-interrogate-list.png"))
    OUT.write_text(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
