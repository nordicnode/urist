#!/usr/bin/env python3
"""Probe: do suspended StoreItemInStockpile / GatherPlants jobs persist?

Setup (scratch only): resume daemon loop (survival budget only,
other=0), create a wood stockpile near the carpenter's workshop,
wait for a citizen on StoreItemInStockpile, suspend it directly
(not via planner), then watch the job list across game ticks.
Same for a GatherPlants job if Mestthos (sole HERBALIST) takes one
after a gather designation. Direct suspends are probe setup, not
the VG-35 journal chain.
"""
from __future__ import annotations

import time

from common import (act, actions, citizens, client, http,
                    jobs, state, summary, tick)


def find_job(st, jid):
    return next((j for j in jobs(st) if j.get("id") == jid), None)


def watch(c, jid, label, max_ticks=6000):
    start = tick(c)
    seen = []
    while tick(c) - start < max_ticks:
        st = state(c, sections=("status", "units", "jobs"))
        j = find_job(st, jid)
        t = (st.get("status") or {}).get("year_tick")
        rec = (t, None if j is None else
               (j.get("worker"), j.get("suspend")))
        if not seen or seen[-1][1] != rec[1]:
            seen.append(rec)
            print(f"  watch {label}#{jid} tick={t} -> {rec[1]}",
                  flush=True)
        if j is None:
            print(f"  {label}#{jid} GONE at tick {t} "
                  f"(+{t - start} ticks after suspend watch start)",
                  flush=True)
            return False, t - start
        time.sleep(3)
    print(f"  {label}#{jid} still present after {max_ticks} ticks",
          flush=True)
    return True, max_ticks


def main():
    c = client()
    print("baseline tick", tick(c), "paused", actions.get_paused(c))
    code, body = http("POST", "/v1/control/daemon/resume", {})
    print("loop resume", code, body)
    # Wood stockpile west/south of carpenter (93,105,175); try a few
    # sites, the action refuses non-free sites naming alternatives.
    placed = None
    for pos in [(97, 94, 175), (95, 82, 176), (96, 82, 176)]:
        code, body = act("create_stockpile", category="wood",
                         pos=list(pos), width=5, height=5)
        if body.get("ok"):
            placed = (pos, body)
            break
    print("stockpile placed:", placed)
    if not placed:
        return 1
    # Wait for haul jobs / a hauler.
    deadline = time.monotonic() + 600
    hauler = None
    while time.monotonic() < deadline:
        st = state(c)
        summary(st, "haul-wait")
        for u in citizens(st):
            j = u.get("job") or {}
            if j.get("type") == "StoreItemInStockpile":
                hauler = (u, j)
                break
        if hauler:
            break
        time.sleep(5)
    if not hauler:
        print("no hauler appeared")
        return 2
    u, j = hauler
    print(f"HAULER {u['id']} {u['name']} job {j} tick {tick(c)}")
    code, body = act("suspend_job", job_id=j["id"], unit=u["id"])
    if not body.get("ok"):
        print("suspend failed", body)
        return 3
    alive, dt = watch(c, j["id"], "StoreItemInStockpile")
    print(f"RESULT haul persist={alive} dt>={dt}")
    if alive:
        code, body = act("resume_job", job_id=j["id"], unit=u["id"])
        print("resume haul", code, body.get("ok"), body.get("reason"))
    summary(state(c), "after-haul")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
