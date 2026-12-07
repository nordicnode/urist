#!/usr/bin/env python3
"""diag3.py — read-only: full job 15825, Aban/Catten/Kib detail,
reports mentioning Prepare Meal, and a 60 s position watch."""
import sys
import time
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/manager-office-ensure")
sys.path.insert(0, str(WORKTREE / "src"))
from dfagent_harness import actions, observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5001, timeout=10.0)
c.connect()

jobs = observe.collect(c, sections=("jobs",))
jl = jobs.get("jobs") or {}
for j in jl.get("list") or []:
    if isinstance(j, dict) and j.get("id") == 15825:
        print("job 15825 full:", j)
print("orders 192:", [o for o in (jl.get("manager_orders") or [])
                       if o.get("id") == 192])
print("n orders:", len(jl.get("manager_orders") or []))

units = observe.collect(c, sections=("units",))
cit = {u.get("id"): u for u in
       (units.get("units") or {}).get("citizens") or []}
for uid in (13524, 8709, 12520):
    u = cit.get(uid) or {}
    keys = {k: u.get(k) for k in
            ("id", "name", "profession", "pos", "job", "idle",
             "mood_name", "labors", "counters")}
    print(uid, keys)

reps = observe.collect(c, sections=("reports",))
for r in (reps.get("reports") or {}).get("reports") or []:
    t = str(r.get("text") or "")
    if "repare" in t.lower() or "ancel" in t.lower():
        print("report:", r.get("time"), t[:200])
print("--- 60s watch: Aban pos + job 15825 + order 192 ---")
actions.set_paused(c, False)
for i in range(4):
    time.sleep(15)
    u = observe.collect(c, sections=("units",))
    ab = [x for x in (u.get("units") or {}).get("citizens") or []
          if x.get("id") == 12520]
    j = observe.collect(c, sections=("jobs",))
    jl2 = j.get("jobs") or {}
    o192 = [o for o in (jl2.get("manager_orders") or [])
            if o.get("id") == 192]
    j15825 = [x for x in (jl2.get("list") or [])
              if isinstance(x, dict) and x.get("id") == 15825]
    kib = [x for x in (u.get("units") or {}).get("citizens") or []
           if x.get("id") == 13524]
    print(f"t+{15*(i+1)}s Aban pos={(ab[0].get('pos') if ab else None)} "
          f"job={(ab[0].get('job') if ab else None)} "
          f"15825={'present' if j15825 else 'GONE'} "
          f"192left={(o192[0].get('amount_left') if o192 else None)} "
          f"Kib pos={(kib[0].get('pos') if kib else None)} "
          f"Kib job={(kib[0].get('job') if kib else None)}")
actions.set_paused(c, True)
print("paused again:", actions.get_paused(c))
