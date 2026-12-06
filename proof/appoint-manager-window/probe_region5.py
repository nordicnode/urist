#!/usr/bin/env python3
"""probe_region5.py — read-only state probe of the scratch fort.

Usage: probe_region5.py
Connects to RPC 5001 (scratch :98) and prints: citizens (adult,
sane), current nobles (manager seat?), kitchens, stocks. Used to
pick the appoint target and to check the cook chain is provable.
"""
import json
import sys

sys.path.insert(0, "/home/mikey/urist-worktrees/appoint-manager-window/src")

from dfagent_harness import actions, observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

client = DFHackClient("127.0.0.1", 5001, timeout=30.0)
client.connect()
state = observe.collect(client, sections=("units", "buildings", "stocks"))
units = (state.get("units") or {}).get("citizens") or []
print(f"citizens={len(units)}")
for c in units:
    print(f"  id={c.get('id')} name={c.get('name')} prof={c.get('profession')} "
          f"mood={c.get('mood_name')}")
probe = actions.nobles(client)
print("nobles probe ok:", probe.get("ok"))
print(json.dumps(probe.get("nobles"), indent=1)[:2000])
kitchens = [b for b in (state.get("buildings") or {}).get("list") or []
            if "Kitchen" in str(b.get("type"))]
print(f"kitchens={len(kitchens)} {kitchens[:3]}")
st = state.get("stocks") or {}
print(f"stocks: food={st.get('food_units')} drink={st.get('drink_units')} "
      f"wood={st.get('wood_units')}")
print(f"focus/status: {json.dumps(state.get('status'))[:400]}")
