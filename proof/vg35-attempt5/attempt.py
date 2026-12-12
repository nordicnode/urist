#!/usr/bin/env python3
"""VG-35 attempt 5 live chain on scratch (:98/5001/8770).

Setup through shipped actions only:
 1. create_stockpile wood (95,82,176) 5x5 — proves the
    sub-vector fix: haul jobs must spawn with no manual Lua.
 2. Resume planner loop (survival budget 2, other 0, 1s
    interval). Wait until Rakust (5408, sole MECHANIC) is on a
    StoreItemInStockpile haul job.
 3. build_workshop mechanic (94,100,175), build_timeout=1 so
    placement returns while ConstructBuilding is pending.
 4. Watch journal + state: rule 1e2 construction-suspend,
    re-suspend on Rakust's next haul, resume-all once pending
    clears (CB claimed), mechanic stage 3, no second mechanic
    workshop, no prune.
Evaluation is by journal decision id after the recorded
baseline, never tick range alone.
"""
from __future__ import annotations

import time

from common import (act, buildings, citizens, client, http,
                    journal_baseline, journal_since, jobs, state,
                    summary, tick)

RAKUST = 5408


def rakust_job(st):
    for u in citizens(st):
        if u.get("id") == RAKUST:
            return u, u.get("job") or {}
    return None, {}


def main():
    c = client()
    st = state(c)
    summary(st, "fresh")
    print("baseline", journal_baseline(), flush=True)

    code, body = act("create_stockpile", category="wood",
                     pos=[95, 82, 176], width=5, height=5)
    print("stockpile detail", body.get("detail"), flush=True)
    if not body.get("ok"):
        return 2

    print(http("POST", "/v1/control/daemon/resume", {}), flush=True)
    deadline = time.monotonic() + 600
    placed = False
    base_d = base_e = None
    seen_decisions = set()
    mech_id = None
    while time.monotonic() < deadline:
        st = state(c)
        u, j = rakust_job(st)
        haul_jobs = [x for x in jobs(st)
                     if x.get("type") == "StoreItemInStockpile"]
        mech = [b for b in buildings(st)
                if b.get("type") == "Workshop"
                and b.get("subtype") == "Mechanics"]
        if mech:
            mech_id = mech[0].get("id")
        print(f"tick={tick(c)} rakust={j.get('type')}#{j.get('id')} "
              f"pos={u.get('pos') if u else None} "
              f"haul_jobs={len(haul_jobs)} "
              f"mech={[(b.get('id'), b.get('construction_stage')) for b in mech]}",
              flush=True)
        if not placed and j.get("type") == "StoreItemInStockpile" \
                and haul_jobs:
            base_d, base_e = journal_baseline()
            print(f"BASELINE decisions>{base_d} events>{base_e} "
                  f"rakust haul#{j.get('id')}", flush=True)
            code, body = act("build_workshop", kind="mechanic",
                             pos=[94, 100, 175], build_timeout=1.0)
            print("mechanic detail", body.get("detail"), flush=True)
            placed = True
            continue
        if placed:
            rows, evts = journal_since(base_d, base_e)
            for r in rows:
                if r["id"] in seen_decisions:
                    continue
                seen_decisions.add(r["id"])
                key = str(r.get("goal_key") or "")
                if "construction" in key or "eat-resume" in key:
                    print(f"DECISION id={r['id']} key={key} "
                          f"ok={r.get('ok')} tick={r.get('tick')} "
                          f"reason={r.get('reason')}", flush=True)
            for e in evts:
                print(f"EVENT id={e['id']} kind={e.get('kind')} "
                      f"tick={e.get('tick')} {e.get('detail')}",
                      flush=True)
                base_e = max(base_e, e["id"])
            if mech and mech[0].get("construction_stage") == 3:
                # Give resume-all a few planner ticks to journal.
                time.sleep(20)
                rows, evts = journal_since(base_d, 0)
                print("FINAL journal construction decisions:",
                      flush=True)
                for r in rows:
                    key = str(r.get("goal_key")
                              or r.get("decision_key") or "")
                    if "construction" in key:
                        print(f"  id={r['id']} key={key} "
                              f"ok={r.get('ok')} tick={r.get('tick')} "
                              f"reason={r.get('reason')}", flush=True)
                st = state(c)
                summary(st, "final")
                print(f"RESULT mechanic#{mech_id} stage=3 "
                      f"mech_count={len(mech)}", flush=True)
                return 0
        time.sleep(5)
    print("RESULT timeout", flush=True)
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
