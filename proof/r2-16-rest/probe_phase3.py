#!/usr/bin/env python3
"""R2-16 phase 3: mandate generation nudge + readback (scratch 5001).

Phase 2 ran ~20k+ ticks with mayor+captain appointed and no
mandate, no guard squad, justice_active False; every citizen's
mandate_timeout sat at 1000. Manufacture: set mayor (5410)
mandate_timeout=1 and demand_timeout=1, unpause, poll mandates /
justice / announcements. On mandate: pause, dump raw struct +
collect_mandates + mandate_watch.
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
BUDGET_S = float(sys.argv[2]) if len(sys.argv) > 2 else 600.0
result: dict = {"polls": [], "announcements": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    actions.set_paused(c, True)
    result["nudge"] = c.run_lua(r"""
local u = df.unit.find(5410)
print('before', u.status.mandate_timeout, u.status.demand_timeout)
u.status.mandate_timeout = 1
u.status.demand_timeout = 1
print('after', u.status.mandate_timeout, u.status.demand_timeout)
""").strip()
    log(result["nudge"])
    seen = set()
    deadline = time.monotonic() + BUDGET_S
    actions.set_paused(c, False)
    found = None
    while time.monotonic() < deadline:
        time.sleep(5)
        try:
            st = observe.collect(
                c, sections=("status", "justice", "reports"),
                timeout=120.0)
            st["mandates"] = events.collect_mandates(c)
        except Exception as exc:  # noqa: BLE001
            log(f"collect failed {exc!r}")
            continue
        tick = (st.get("status") or {}).get("year_tick")
        timeouts = c.run_lua(
            "local u=df.unit.find(5410) print(u.status.mandate_timeout,"
            " u.status.demand_timeout, #u.status.demands)").strip()
        result["polls"].append(
            {"tick": tick, "timeouts": timeouts,
             "mandates": st["mandates"],
             "justice_active": (st.get("justice") or {}).get(
                 "justice_active"),
             "guard": (st.get("justice") or {}).get("guard")})
        for ann in (st.get("reports") or {}).get("announcements") or []:
            if ann.get("id") not in seen:
                seen.add(ann.get("id"))
                result["announcements"].append(
                    {k: ann.get(k) for k in
                     ("id", "announcement_type", "text", "time")})
                log(f"ann {ann.get('announcement_type')}: {ann.get('text')}")
        log(f"tick={tick} timeouts={timeouts} mandates={len(st['mandates'])}")
        if st["mandates"]:
            found = st
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    if found is not None:
        result["verdict"] = "MANDATE"
        result["mandates"] = found["mandates"]
        result["mandate_watch"] = justice.mandate_watch(found["mandates"])
        result["justice"] = found.get("justice")
        result["status"] = found.get("status")
        result["raw_lua"] = c.run_lua(r"""
for i, m in ipairs(df.global.world.mandates) do
  print('mandate', i)
  for k, v in pairs(m) do print(' ', k, tostring(v)) end
  print(' punishment:')
  for k, v in pairs(m.punishment) do print('  ', k, tostring(v)) end
  print(' flags:')
  for k, v in pairs(m.flags) do print('  ', k, tostring(v)) end
end
""").strip()
        log(f"watch={result['mandate_watch']}")
        log(result["raw_lua"])
    else:
        result["verdict"] = "NO_MANDATE"
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0 if found is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
