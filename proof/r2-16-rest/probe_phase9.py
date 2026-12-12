#!/usr/bin/env python3
"""R2-16 phase 9: punishment-event live firing (post-fix).

Cycle mandates to Make, force expiry unfulfilled, poll
justice_event transitions at 2 s recording raw punishments.
Phase 8 saw the punishment entry but no event: live p.beating
is int 0/1 and the validator dropped the section. This run
verifies the fix live. Scratch RPC 5001 only.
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
result: dict = {"events": [], "announcements": [], "cycles": [],
                "polls": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c, full=False):
    sections = ("status", "justice", "reports", "units",
                "buildings") if full else (
                    "status", "justice", "reports")
    st = observe.collect(c, sections=sections, timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    prev = snapshot(c)
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    saw_pun_event = False

    def poll_until(pred, budget=600):
        nonlocal prev, saw_pun_event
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
                if any(e.get("kind") == "punishment" for e in ev):
                    saw_pun_event = True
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
            if j.get("punishments") or j.get("crimes"):
                result["polls"].append(
                    {"tick": tick, "crimes": j.get("crimes"),
                     "punishments": j.get("punishments")})
            prev = st
            if pred(st):
                return st
            if actions.get_paused(c):
                actions.set_paused(c, False)
        return prev

    for cycle in range(8):
        if not events.collect_mandates(c):
            actions.set_paused(c, True)
            c.run_lua("df.unit.find(5410).status.mandate_timeout = 1")
            prev = snapshot(c)
            poll_until(lambda s: bool(s["mandates"]))
        mandates = events.collect_mandates(c)
        result["cycles"].append({"cycle": cycle, "mandate": mandates})
        log(f"cycle {cycle}: {mandates}")
        if not mandates:
            break
        actions.set_paused(c, True)
        c.run_lua("local m=df.global.world.mandates[0] "
                  "m.timeout_counter = m.timeout_limit - 3")
        prev = snapshot(c)
        poll_until(lambda s: not s["mandates"])
        if mandates[0].get("mode") == 1:
            poll_until(
                lambda s: saw_pun_event and not
                (s.get("justice") or {}).get("punishments"),
                budget=420)
            break
    actions.set_paused(c, True)
    final = snapshot(c, full=True)
    result["final_justice"] = final.get("justice")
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
    result["verdict"] = ("PUNISHMENT_EVENT_FIRED" if saw_pun_event
                         else "NO_PUNISHMENT_EVENT")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
