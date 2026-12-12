#!/usr/bin/env python3
"""R2-16 phase 4: mandate expiry + next mandate (scratch 5001).

Manufacture: export-ban timeout_counter set to limit-3 (the
natural limit is ~198k ticks). Poll justice+mandates every 3 s,
run justice_event on each transition, capture announcements.
After the mandate ends, set mayor mandate_timeout=1 to prompt
the next mandate and keep polling until one appears.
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
result: dict = {"polls": [], "events": [], "announcements": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c):
    st = observe.collect(c, sections=("status", "justice", "reports"),
                         timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    actions.set_paused(c, True)
    prev = snapshot(c)
    result["before"] = {"mandates": prev["mandates"],
                        "justice": prev.get("justice")}
    result["force_expiry"] = c.run_lua(r"""
local m = df.global.world.mandates[0]
print('counter', m.timeout_counter, 'limit', m.timeout_limit)
m.timeout_counter = m.timeout_limit - 3
print('forced counter', m.timeout_counter)
""").strip()
    log(result["force_expiry"])
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    stage = "expiry"
    deadline = time.monotonic() + 900
    actions.set_paused(c, False)
    while time.monotonic() < deadline:
        time.sleep(3)
        try:
            st = snapshot(c)
        except Exception as exc:  # noqa: BLE001
            log(f"collect failed {exc!r}")
            continue
        tick = (st.get("status") or {}).get("year_tick")
        ev = justice.justice_event(prev, st, tick=tick)
        if ev:
            result["events"].append({"tick": tick, "events": ev})
            log(f"EVENTS tick={tick}: {ev}")
        for ann in (st.get("reports") or {}).get("announcements") or []:
            if ann.get("id") not in seen:
                seen.add(ann.get("id"))
                result["announcements"].append(
                    {k: ann.get(k) for k in
                     ("id", "announcement_type", "text", "time")})
                log(f"ann {ann.get('announcement_type')}: {ann.get('text')}")
        j = st.get("justice") or {}
        result["polls"].append(
            {"tick": tick, "stage": stage,
             "mandates": st["mandates"],
             "crimes": j.get("crimes"),
             "punishments": j.get("punishments"),
             "justice_active": j.get("justice_active")})
        log(f"[{stage}] tick={tick} mandates={len(st['mandates'])} "
            f"crimes={len(j.get('crimes') or [])} "
            f"punish={len(j.get('punishments') or [])}")
        prev = st
        if stage == "expiry" and not st["mandates"]:
            result["expiry_tick"] = tick
            stage = "next"
            actions.set_paused(c, True)
            result["nudge_next"] = c.run_lua(r"""
local u = df.unit.find(5410)
print('mandate_timeout', u.status.mandate_timeout)
u.status.mandate_timeout = 1
print('set to 1')
""").strip()
            log(result["nudge_next"])
            prev = snapshot(c)
            actions.set_paused(c, False)
        elif stage == "next" and st["mandates"]:
            result["next_mandate"] = st["mandates"]
            result["next_watch"] = justice.mandate_watch(st["mandates"])
            break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    result["verdict"] = ("EXPIRY_AND_NEXT" if result.get("next_mandate")
                         else "EXPIRY_ONLY" if result.get("expiry_tick")
                         else "NO_EXPIRY")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
