#!/usr/bin/env python3
"""Probe: suspended GatherPlants vanish timing (scratch only).

Direct-suspend Mestthos's current GatherPlants job (probe setup,
not the planner chain), then poll the jobs list with game ticks
until it disappears or 6000 ticks pass. Loop must be resumed so
the game advances between planner ticks.
"""
from __future__ import annotations

import time

from common import act, citizens, client, http, jobs, state, tick


def main():
    c = client()
    print(http("POST", "/v1/control/daemon/resume", {}))
    target = None
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline and target is None:
        st = state(c, sections=("status", "units", "jobs"))
        for u in citizens(st):
            j = u.get("job") or {}
            if u.get("id") == 5412 and j.get("type") == "GatherPlants":
                target = (u, j, (st.get("status") or {}).get("year_tick"))
        if target is None:
            time.sleep(3)
    if target is None:
        print("Mestthos never on GatherPlants")
        return 1
    u, j, t0 = target
    print(f"target Mestthos job {j} at tick {t0} pos {u.get('pos')}")
    code, body = act("suspend_job", job_id=j["id"], unit=5412)
    print("suspend", code, body.get("ok"), body.get("reason"))
    if not body.get("ok"):
        return 2
    start = tick(c)
    print(f"watch start tick {start}")
    last = None
    while tick(c) - start < 6000:
        st = state(c, sections=("status", "units", "jobs"))
        t = (st.get("status") or {}).get("year_tick")
        rec = next((x for x in jobs(st) if x.get("id") == j["id"]), None)
        cur = None if rec is None else (rec.get("worker"),
                                         rec.get("suspend"))
        mest = next((x for x in citizens(st) if x.get("id") == 5412),
                    {})
        mj = mest.get("job") or {}
        sig = (cur, mj.get("type"), mj.get("id"))
        if sig != last:
            print(f"tick {t} (+{t - start}) job={cur} "
                  f"mestthos={mj.get('type')}#{mj.get('id')} "
                  f"pos={mest.get('pos')}", flush=True)
            last = sig
        if rec is None:
            print(f"RESULT gather#{j['id']} GONE +{t - start} ticks")
            return 0
        time.sleep(2)
    print(f"RESULT gather#{j['id']} still present after 6000 ticks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
