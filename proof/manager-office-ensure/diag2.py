#!/usr/bin/env python3
"""diag2.py — read-only diagnosis: Kib's job, the cooks, the 10 jobs,
the kitchen. Then a 120 s CONTINUOUS unpause to see whether the
order dispatches when the game runs without burst pauses."""
import sys
import time
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/manager-office-ensure")
sys.path.insert(0, str(WORKTREE / "src"))
from dfagent_harness import actions, observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5001, timeout=10.0)
c.connect()


def _citizens():
    u = observe.collect(c, sections=("units",))
    return (u.get("units") or {}).get("citizens") or []


def _show(tag):
    jobs = observe.collect(c, sections=("jobs",))
    jl = jobs.get("jobs") or {}
    orders = jl.get("manager_orders") or []
    o192 = [o for o in orders if o.get("id") == 192]
    pm = [j for j in (jl.get("list") or [])
          if isinstance(j, dict)]
    print(f"{tag}: orders192={[(o.get('amount_left'), o.get('amount_total')) for o in o192]} "
          f"jobs={[ (j.get('job_type'), j.get('id'), j.get('unit_id') if isinstance(j, dict) else None) for j in pm ]}")
    for uid in (13524, 8709, 12520):
        who = [x for x in _citizens() if x.get("id") == uid]
        if who:
            w = who[0]
            print(f"  {w.get('name')} ({uid}) prof={w.get('profession')} "
                  f"pos={w.get('pos')} job={w.get('job')} "
                  f"mood={w.get('mood_name')} idle={w.get('idle')}")


b = observe.collect(c, sections=("buildings",))
for x in (b.get("buildings") or {}).get("list") or []:
    if isinstance(x, dict) and x.get("subtype") == "Kitchen":
        print("kitchen:", x)
print("paused:", actions.get_paused(c))
_show("BEFORE")
actions.set_paused(c, False)
t0 = time.monotonic()
last = 0
while time.monotonic() - t0 < 120:
    time.sleep(20)
    el = round(time.monotonic() - t0)
    _show(f"t+{el}s")
    left = None
    jobs = observe.collect(c, sections=("jobs",))
    for o in (jobs.get("jobs") or {}).get("manager_orders") or []:
        if o.get("id") == 192:
            left = o.get("amount_left")
    if left is not None and left < 10:
        print(f"ORDER 192 DISPATCHED at t+{el}s, left={left}")
        break
actions.set_paused(c, True)
print("paused again:", actions.get_paused(c))
_show("AFTER")
