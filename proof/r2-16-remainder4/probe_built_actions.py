#!/usr/bin/env python3
"""Phase G: built actions on a fresh fort.
activate_justice refuses with no officer; appoint sheriff
(nobles screen); activate_justice flips; tantrum pin staging
(teleport/stress manufacture) creates an open case;
interrogate Olon with SHERIFF ONLY (captain route already
proven) and poll the sheriff's job. Scratch 5101/:201."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

OUT = Path(sys.argv[1])
result: dict = {}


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
        cr.flags.discovered, cr.flags.needs_trial, #cr.witnesses)
end
"""


def attempt(label, fn):
    try:
        r = fn()
        out = {"ok": r.ok, "reason": r.reason, "after": r.after}
    except Exception as exc:  # noqa: BLE001 - refusal is a result
        out = {"ok": False, "error": repr(exc)}
    result[label] = out
    log(f"{label}: {out}")
    return out


def main():
    c = DFHackClient("127.0.0.1", 5101, timeout=300.0)
    assert actions.get_paused(c) is True
    result["baseline_active"] = c.run_lua(
        "print(df.global.ui.justice_active)").strip()
    attempt("activate_no_officer",
            lambda: actions.activate_justice(c, display=":201"))
    attempt("appoint_sheriff",
            lambda: actions.appoint_noble(c, "sheriff", 5408,
                                          display=":201",
                                          timeout=120.0))
    result["active_after_appoint"] = c.run_lua(
        "print(df.global.ui.justice_active)").strip()
    attempt("activate_with_sheriff",
            lambda: actions.activate_justice(c, display=":201"))
    result["active_after_activate"] = c.run_lua(
        "print(dfhack.gui.getCurFocus(), "
        "df.global.ui.justice_active)").strip()
    log(f"active after activate: {result['active_after_activate']}")

    actions.set_paused(c, False)
    deadline = time.monotonic() + 420
    found = False
    while time.monotonic() < deadline:
        out = c.run_lua(PIN).strip()
        log(out.replace("\n", " | "))
        if "true\ttrue" in out:
            found = True
            break
        time.sleep(6)
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["open_case"] = found
    if not found:
        OUT.write_text(json.dumps(result, indent=1, default=str))
        print("NO_OPEN_CASE")
        return 1
    attempt("interrogate_sheriff_only",
            lambda: actions.interrogate(c, 5409, display=":201"))
    actions.set_paused(c, False)
    polls = []
    for _ in range(16):
        time.sleep(5)
        out = c.run_lua(r"""
local u = df.unit.find(5408)
local j = u and u.job.current_job
print(df.global.cur_year_tick, 'sheriff',
      u and u.name.first_name or 'gone',
      'job', j and df.job_type[j.job_type] or -1,
      u and u.pos.x or -1, u and u.pos.y or -1)
local o = df.unit.find(5409)
print('olon', o and o.pos.x or -1, o and o.pos.y or -1)
""").strip()
        polls.append(out)
        log(out.replace("\n", " | "))
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["sheriff_job_polls"] = polls
    result["sheriff_interrogated"] = any(
        "InterrogateSubject" in p for p in polls)
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print("SHERIFF_INTERROGATES" if result["sheriff_interrogated"]
          else "SHERIFF_NO_JOB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
