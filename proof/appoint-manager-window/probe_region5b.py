#!/usr/bin/env python3
"""probe_region5b.py — read-only: full buildings, citizen labors,
kitchen construction labor, free-site hints for the proof run."""
import json
import sys

sys.path.insert(0, "/home/mikey/urist-worktrees/appoint-manager-window/src")

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.actions import WORKSHOP_CONSTRUCTION_LABORS  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

print("kitchen construction labors:",
      WORKSHOP_CONSTRUCTION_LABORS.get("kitchen"))
client = DFHackClient("127.0.0.1", 5001, timeout=30.0)
client.connect()
state = observe.collect(client, sections=("units", "buildings", "jobs"))
for b in (state.get("buildings") or {}).get("list") or []:
    print(f"  bldg id={b.get('id')} type={b.get('type')} "
          f"sub={b.get('subtype')} x={b.get('x1')}..{b.get('x2')} "
          f"y={b.get('y1')}..{b.get('y2')} z={b.get('z')}")
for c in (state.get("units") or {}).get("citizens") or []:
    print(f"  citizen id={c.get('id')} name={c.get('name')} "
          f"pos={c.get('pos')} labors={c.get('labors')}")
jobs = state.get("jobs") or {}
print("manager_orders:", json.dumps(jobs.get("manager_orders"))[:500])
print("jobs count:", jobs.get("job_count"),
      "list sample:", json.dumps((jobs.get("list") or [])[:3])[:600])
