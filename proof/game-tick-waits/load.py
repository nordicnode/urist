#!/usr/bin/env python3
"""Load a named save on the scratch DF (RPC 5084), pause, report."""
import sys
import time
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/game-tick-waits")
sys.path.insert(0, str(WT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402

name = sys.argv[1] if len(sys.argv) > 1 else "gtw-base"
c = DFHackClient("127.0.0.1", 5084, timeout=30)
c.run_command("load-save", name)
dl = time.monotonic() + 300
while time.monotonic() < dl:
    try:
        st = collect(c)
        cit = (st.get("units") or {}).get("citizens") or []
        if cit:
            print(f"loaded {name} tick="
                  f"{(st.get('status') or {}).get('year_tick')} date="
                  f"{(st.get('status') or {}).get('date')} citizens="
                  f"{len(cit)} stocks="
                  f"{ {k: (st.get('stocks') or {}).get(k) for k in ('drink_units', 'food_units', 'empty_barrels', 'cookable_stacks', 'brewable_stacks')} }",
                  flush=True)
            break
    except Exception as e:
        print(f"collect wait {type(e).__name__}", flush=True)
    time.sleep(3)
else:
    raise SystemExit("save never loaded")
if not actions.get_paused(c):
    actions.set_paused(c, True)
print(f"paused={actions.get_paused(c)}", flush=True)
