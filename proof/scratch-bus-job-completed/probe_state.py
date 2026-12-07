"""Tiny RPC probe for the scratch-bus stack: status, stills, drink, brewables."""
import json
import sys

sys.path.insert(0, "/home/hatch/workspace/df-agent-harness-worktrees"
                   "/scratch-bus-job-completed/src")

from dfhack_rpc import DFHackClient
from dfagent_harness.observe import collect

c = DFHackClient("127.0.0.1", 5010, timeout=30.0)
c.connect()
st = collect(c, sections=("status", "buildings", "stocks"))
status = (st or {}).get("status") or {}
print("status:", {k: status.get(k) for k in
                  ("tick", "date", "drink", "citizens", "paused",
                   "focus", "food")})
blds = (st or {}).get("buildings") or []
print("buildings:", [(b.get("type"), b.get("id")) for b in blds])
stocks = (st or {}).get("stocks") or {}
if isinstance(stocks, dict):
    print("stocks keys:", list(stocks.keys())[:20])
    for key in ("drink", "food", "plants"):
        if key in stocks:
            print(key, "=", json.dumps(stocks[key])[:500])
else:
    print("stocks:", json.dumps(stocks)[:1000])
