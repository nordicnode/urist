#!/usr/bin/env python3
"""R2-16 phase 2: run the fort, poll mandates / guard / justice.

Scratch RPC 5001 only. Mayor + captain already appointed (phase 1).
Polls mandates (collect_mandates), justice section, reports; runs
justice_event on each transition; stops on first mandate (paused,
full dump) or after the budget.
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
BUDGET_S = float(sys.argv[2]) if len(sys.argv) > 2 else 900.0
result: dict = {"polls": [], "events": [], "announcements": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    prev = None
    seen_ann = set()
    deadline = time.monotonic() + BUDGET_S
    actions.set_paused(c, False)
    found = None
    while time.monotonic() < deadline:
        time.sleep(10)
        try:
            st = observe.collect(
                c, sections=("status", "justice", "reports"),
                timeout=120.0)
            st["mandates"] = events.collect_mandates(c)
        except Exception as exc:  # noqa: BLE001
            log(f"collect failed {exc!r}")
            continue
        tick = (st.get("status") or {}).get("year_tick")
        j = st.get("justice") or {}
        poll = {"tick": tick, "justice_active": j.get("justice_active"),
                "guard": j.get("guard"), "officers": j.get("officers"),
                "crimes": len(j.get("crimes") or []),
                "punishments": j.get("punishments"),
                "mandates": st["mandates"]}
        result["polls"].append(poll)
        if prev is not None:
            ev = justice.justice_event(prev, st, tick=tick)
            if ev:
                result["events"].append({"tick": tick, "events": ev})
                log(f"EVENTS tick={tick}: {ev}")
        prev = st
        for ann in (st.get("reports") or {}).get("announcements") or []:
            if ann.get("id") not in seen_ann:
                seen_ann.add(ann.get("id"))
                result["announcements"].append(
                    {k: ann.get(k) for k in
                     ("id", "announcement_type", "text", "time")})
                log(f"ann {ann.get('announcement_type')}: {ann.get('text')}")
        log(f"tick={tick} active={j.get('justice_active')} "
            f"guard={j.get('guard')} mandates={len(st['mandates'])} "
            f"crimes={poll['crimes']}")
        if st["mandates"]:
            found = st
            break
        if actions.get_paused(c):
            log("auto-paused, re-unpausing")
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    if found is not None:
        result["verdict"] = "MANDATE"
        result["mandate_state"] = {
            "status": found.get("status"),
            "justice": found.get("justice"),
            "mandates": found["mandates"],
        }
        result["mandate_watch"] = justice.mandate_watch(found["mandates"])
        # Raw struct dump via lua pairs (field names live).
        result["mandate_raw_lua"] = c.run_lua(r"""
for i, m in ipairs(df.global.world.mandates) do
  print('mandate', i)
  for k, v in pairs(m) do print(' ', k, tostring(v)) end
  local ok, u = pcall(function() return m.unit end)
  print(' unit ok', ok, tostring(u))
  if ok and u then print(' unit id', u.id) end
end
""").strip()
        log(f"MANDATE watch={result['mandate_watch']}")
        log(result["mandate_raw_lua"])
    else:
        result["verdict"] = "NO_MANDATE"
        st = observe.collect(c, sections=("status", "justice"),
                             timeout=120.0)
        result["final"] = {"status": st.get("status"),
                           "justice": st.get("justice"),
                           "mandates": events.collect_mandates(c)}
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0 if found is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
