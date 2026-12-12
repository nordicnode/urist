#!/usr/bin/env python3
"""R2-16 phase 7: sheriff in place, mandate cycle + violation.

Phase 6: production mandate expired unfulfilled with only a
captain (pop 16) — no crime, justice_active False. Sheriff now
appointed (+link). This phase: nudge next mandate, if Make force
expiry, poll justice_event transitions fast; repeat up to 6
mandate cycles until a crime/punishment appears or cycles end.
Scratch RPC 5001 only.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import (  # noqa: E402
    actions, attention, events, justice, observe)

OUT = Path(sys.argv[1])
result: dict = {"cycles": [], "events": [], "announcements": [],
                "polls": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c):
    st = observe.collect(
        c, sections=("status", "justice", "reports"), timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    prev = snapshot(c)
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    saw_crime = saw_pun = False

    def poll_until(pred, budget=600):
        nonlocal prev, saw_crime, saw_pun
        deadline = time.monotonic() + budget
        actions.set_paused(c, False)
        while time.monotonic() < deadline:
            time.sleep(2)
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
            for ann in (st.get("reports") or {}).get(
                    "announcements") or []:
                if ann.get("id") not in seen:
                    seen.add(ann.get("id"))
                    result["announcements"].append(
                        {k: ann.get(k) for k in
                         ("id", "announcement_type", "text", "time")})
                    log(f"ann {ann.get('announcement_type')}: "
                        f"{ann.get('text')}")
            j = st.get("justice") or {}
            if j.get("crimes"):
                saw_crime = True
            if j.get("punishments"):
                saw_pun = True
            result["polls"].append(
                {"tick": tick, "mandates": st["mandates"],
                 "crimes": j.get("crimes"),
                 "punishments": j.get("punishments"),
                 "justice_active": j.get("justice_active"),
                 "guard": j.get("guard")})
            prev = st
            if pred(st):
                return st
            if actions.get_paused(c):
                actions.set_paused(c, False)
        return prev

    for cycle in range(6):
        # ensure a mandate exists
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua("df.unit.find(5410).status.mandate_timeout = 1")
            prev = snapshot(c)
            poll_until(lambda s: bool(s["mandates"]))
        mandates = events.collect_mandates(c)
        log(f"cycle {cycle} mandate={mandates}")
        result["cycles"].append({"cycle": cycle,
                                 "mandate": mandates})
        if not mandates:
            break
        # force expiry (violation if Make + unfulfilled)
        actions.set_paused(c, True)
        c.run_lua(r"""
local m = df.global.world.mandates[0]
m.timeout_counter = m.timeout_limit - 3
""")
        prev = snapshot(c)
        poll_until(
            lambda s: not s["mandates"]
            and ((s.get("justice") or {}).get("crimes")
                 or True))
        # give sentencing/punishment time to land + clear
        if mandates[0].get("mode") == 1:
            poll_until(
                lambda s: saw_crime and saw_pun
                and not (s.get("justice") or {}).get("punishments"),
                budget=300)
        if saw_crime:
            break
    actions.set_paused(c, True)
    final = observe.collect(
        c, sections=("status", "justice", "reports", "units",
                     "buildings"), timeout=120.0)
    final["mandates"] = events.collect_mandates(c)
    result["final_justice"] = final.get("justice")
    result["final_mandates"] = final["mandates"]
    section = justice.parse_justice_probe(final.get("justice") or {})
    citizens = (final.get("units") or {}).get("citizens") or []
    result["summaries"] = [justice.summarize_case(
        cr, section["incidents"], citizens)
        for cr in section["crimes"]]
    result["snapshot_lines"] = justice.justice_snapshot_lines(final)
    result["attention"] = [
        a for a in attention.build_attention(final, None)
        if a.get("kind") in ("crime", "punishment_downgrade",
                             "no_sheriff", "jail_short",
                             "mandate_expiring")]
    result["verdict"] = (
        "VIOLATION_PUNISHMENT" if saw_crime and saw_pun
        else "CRIME_ONLY" if saw_crime else "NO_CRIME")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
