#!/usr/bin/env python3
"""diag_order.py — read-only diagnosis of the stuck order #192."""
import sys
from pathlib import Path

WORKTREE = Path("/home/mikey/urist-worktrees/manager-office-ensure")
sys.path.insert(0, str(WORKTREE / "src"))
from dfagent_harness import actions, observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

c = DFHackClient("127.0.0.1", 5001, timeout=10.0)
c.connect()
st = observe.collect(c, sections=("status",))
print("status:", (st.get("status") or {}))
print("paused:", actions.get_paused(c))
jobs = observe.collect(c, sections=("jobs",))
jl = (jobs.get("jobs") or {})
print("manager_orders:", jl.get("manager_orders"))
pm = [j for j in (jl.get("list") or [])
      if isinstance(j, dict) and "Prepare" in str(j.get("job_type") or "")]
print("PrepareMeal jobs:", pm[:5], "count:", len(pm))
print("jobs total:", len(jl.get("list") or []))
units = observe.collect(c, sections=("units",))
cit = (units.get("units") or {}).get("citizens") or []
print("citizens:", len(cit))
cooks = []
for u in cit:
    labs = u.get("labors") or []
    if "COOK" in labs or 115 in labs:
        cooks.append((u.get("id"), u.get("name"), u.get("profession")))
print("COOK holders:", cooks)
kib = [u for u in cit if u.get("id") == 13524]
print("Kib:", kib)
rooms = actions._run_helper(c, "rooms.lua", {}, timeout=30.0)
print("Kib office:",
      [r for r in (rooms.get("rooms") or [])
       if r.get("owner_id") == 13524])
