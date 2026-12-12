#!/usr/bin/env python3
"""R2-16 phase 5: cycle mandates looking for a production mandate.

Each cycle: force current mandate expiry (counter=limit-3),
nudge mayor mandate_timeout=1, poll for next mandate, record
mode/item. Stop on mode != 0 (non-export) or after 8 cycles.
Scratch RPC 5001 only; manufacture as phase 4.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, events, justice, observe  # noqa: E402

OUT = Path(sys.argv[1])
result: dict = {"cycles": [], "events": [], "announcements": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c):
    st = observe.collect(c, sections=("status", "justice", "reports"),
                         timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    prev = snapshot(c)
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    found = None
    for cycle in range(8):
        mandates = events.collect_mandates(c)
        if mandates and mandates[0].get("mode") != 0:
            found = mandates
            break
        actions.set_paused(c, True)
        c.run_lua(r"""
if #df.global.world.mandates > 0 then
  local m = df.global.world.mandates[0]
  m.timeout_counter = m.timeout_limit - 3
end
""")
        actions.set_paused(c, False)
        # wait for mandate to end, then nudge + wait for next
        deadline = time.monotonic() + 300
        nudged = False
        while time.monotonic() < deadline:
            time.sleep(3)
            st = snapshot(c)
            tick = (st.get("status") or {}).get("year_tick")
            ev = justice.justice_event(prev, st, tick=tick)
            if ev:
                result["events"].append({"tick": tick, "events": ev})
                log(f"EVENTS {ev}")
            prev = st
            for ann in (st.get("reports") or {}).get(
                    "announcements") or []:
                if ann.get("id") not in seen:
                    seen.add(ann.get("id"))
                    result["announcements"].append(
                        {k: ann.get(k) for k in
                         ("id", "announcement_type", "text", "time")})
                    log(f"ann {ann.get('announcement_type')}: "
                        f"{ann.get('text')}")
            if not st["mandates"] and not nudged:
                actions.set_paused(c, True)
                c.run_lua("df.unit.find(5410).status.mandate_timeout = 1")
                prev = snapshot(c)
                actions.set_paused(c, False)
                nudged = True
            elif nudged and st["mandates"]:
                break
            if actions.get_paused(c):
                actions.set_paused(c, False)
        mandates = events.collect_mandates(c)
        result["cycles"].append({"cycle": cycle, "mandates": mandates})
        log(f"cycle {cycle}: {mandates}")
        if mandates and mandates[0].get("mode") != 0:
            found = mandates
            break
    actions.set_paused(c, True)
    if found:
        result["verdict"] = "NON_EXPORT_MANDATE"
        result["mandate"] = found
        result["watch"] = justice.mandate_watch(found)
    else:
        result["verdict"] = "EXPORT_ONLY"
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
