#!/usr/bin/env python3
"""Probe 2: suspended GatherPlants vanish, loop paused.

Probe 1 was invalidated by eat-rule re-adoption resuming the
direct-suspended job (decision 136). Here the loop is paused
(no planner ticks, no eat resume) and the game is advanced in
short direct unpause bursts, reading the job list while paused
between bursts. Direct suspend is probe setup only.
"""
from __future__ import annotations

import time

from common import (act, actions, citizens, client, http, jobs, state,
                    tick)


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
                target = (u, j)
        if target is None:
            time.sleep(3)
    if target is None:
        print("Mestthos never on GatherPlants")
        return 1
    u, j = target
    print(f"target job {j} pos {u.get('pos')} tick {tick(c)}")
    print(http("POST", "/v1/control/daemon/pause", {}))
    time.sleep(4)  # let any in-flight tick finish / guard pause game
    actions.set_paused(c, True)
    # Mestthos may have moved on during the pause wait; re-check.
    st = state(c, sections=("status", "units", "jobs"))
    mest = next(x for x in citizens(st) if x.get("id") == 5412)
    mj = mest.get("job") or {}
    print(f"paused tick {(st.get('status') or {}).get('year_tick')} "
          f"mestthos {mj.get('type')}#{mj.get('id')} pos {mest.get('pos')}")
    if mj.get("type") != "GatherPlants":
        print("moved on; rerun")
        return 2
    jid = mj["id"]
    code, body = act("suspend_job", job_id=jid, unit=5412)
    print("suspend", code, body.get("ok"), body.get("reason"))
    if not body.get("ok"):
        return 3
    start = tick(c)
    print(f"watch start tick {start}")
    last = None
    while tick(c) - start < 8000:
        actions.set_paused(c, False)
        time.sleep(0.7)
        actions.set_paused(c, True)
        st = state(c, sections=("status", "units", "jobs"))
        t = (st.get("status") or {}).get("year_tick")
        rec = next((x for x in jobs(st) if x.get("id") == jid), None)
        cur = None if rec is None else (rec.get("worker"),
                                         rec.get("suspend"))
        mest = next((x for x in citizens(st) if x.get("id") == 5412), {})
        mj = mest.get("job") or {}
        sig = (cur, mj.get("type"), mj.get("id"))
        if sig != last:
            print(f"tick {t} (+{t - start}) job={cur} "
                  f"mestthos={mj.get('type')}#{mj.get('id')} "
                  f"pos={mest.get('pos')}", flush=True)
            last = sig
        if rec is None:
            print(f"RESULT gather#{jid} GONE +{t - start} ticks")
            return 0
    print(f"RESULT gather#{jid} still present after 8000 ticks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
