#!/usr/bin/env python3
"""R2-16 phase 6: production-mandate violation expiry.

Force the Make mandate (bolts, amount_remaining 1) to expire
unfulfilled (counter=limit-3, manufacture as before), poll
justice+mandates+jobs every 2 s, justice_event on each
transition. Expect: MANDATE_ENDS, a violation crime, auto
sentence, ui.punishments entry (punishment event firing live),
captain delivers beating, entry clears. Scratch RPC 5001 only.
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
result: dict = {"polls": [], "events": [], "announcements": []}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def snapshot(c):
    st = observe.collect(
        c, sections=("status", "justice", "reports", "units",
                     "buildings", "jobs"), timeout=120.0)
    st["mandates"] = events.collect_mandates(c)
    return st


def main():
    c = DFHackClient("127.0.0.1", 5001, timeout=300.0)
    actions.set_paused(c, True)
    prev = snapshot(c)
    result["before_mandates"] = prev["mandates"]
    assert prev["mandates"] and prev["mandates"][0]["mode"] == 1
    result["force"] = c.run_lua(r"""
local m = df.global.world.mandates[0]
print('mode', m.mode, 'remaining', m.amount_remaining,
      'counter', m.timeout_counter, 'limit', m.timeout_limit)
m.timeout_counter = m.timeout_limit - 3
print('forced', m.timeout_counter)
""").strip()
    log(result["force"])
    seen = {a.get("id") for a in
            (prev.get("reports") or {}).get("announcements") or []}
    deadline = time.monotonic() + 900
    saw_crime = saw_punishment = False
    clear_polls = 0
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
        for ann in (st.get("reports") or {}).get("announcements") or []:
            if ann.get("id") not in seen:
                seen.add(ann.get("id"))
                result["announcements"].append(
                    {k: ann.get(k) for k in
                     ("id", "announcement_type", "text", "time")})
                log(f"ann {ann.get('announcement_type')}: {ann.get('text')}")
        j = st.get("justice") or {}
        crimes = j.get("crimes") or []
        puns = j.get("punishments") or []
        jobs = [jb for jb in (st.get("jobs") or {}).get("list") or []
                if "Beat" in str(jb.get("type"))
                or "beat" in str(jb.get("type")).lower()
                or "Interrogat" in str(jb.get("type"))]
        result["polls"].append(
            {"tick": tick, "mandates": st["mandates"],
             "crimes": crimes, "punishments": puns,
             "justice_active": j.get("justice_active"),
             "guard": j.get("guard"), "beat_jobs": jobs})
        log(f"tick={tick} mandates={len(st['mandates'])} "
            f"crimes={len(crimes)} punish={len(puns)} "
            f"active={j.get('justice_active')} beatjobs={len(jobs)}")
        if crimes:
            saw_crime = True
        if puns:
            saw_punishment = True
        prev = st
        if saw_crime and saw_punishment and not puns:
            clear_polls += 1
            if clear_polls >= 3:
                break
        if actions.get_paused(c):
            actions.set_paused(c, False)
    actions.set_paused(c, True)
    final = snapshot(c)
    result["final_justice"] = final.get("justice")
    result["final_mandates"] = final["mandates"]
    result["final_status"] = final.get("status")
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
    result["citizens"] = [{k: u.get(k) for k in
                           ("id", "name", "pos", "mood_name", "wounds")}
                          for u in citizens]
    result["verdict"] = (
        "VIOLATION_PUNISHMENT" if saw_crime and saw_punishment
        else "CRIME_ONLY" if saw_crime else "NO_CRIME")
    OUT.write_text(json.dumps(result, indent=1, default=str))
    print(result["verdict"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
