#!/usr/bin/env python3
"""Census on the running scratch DF (build-workshop-tick-budget).

Assumes start_scratch.py has loaded the pristine save and the
game is paused. Prints: citizens, CLOTHESMAKER holders, forge
labor holders (FORGE_WEAPON / FORGE_ARMOR / FORGE_FURNITURE /
METAL_CRAFT), Bembul's position/job, stocks, and any anvil
mention in the items/stocks reads (forge feasibility).

Scratch only. Read-only (no labor toggles, no designations).

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/build-workshop-tick-budget/census.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

RPC_PORT = 5007
FORGE_LABORS = ("FORGE_WEAPON", "FORGE_ARMOR", "FORGE_FURNITURE",
                "METAL_CRAFT")


def main() -> int:
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    client.run_lua("dfh_print('hi')")
    full = observe.collect(client, timeout=120.0)
    print("collect keys:", sorted(full.keys()))
    fs = state_summary(full)
    cits = fs["citizen_list"]
    print(f"citizens: {len(cits)} tick={fs.get('tick')} "
          f"paused={fs.get('paused')}")
    clothes = [c for c in cits
               if "CLOTHESMAKER" in (c.get("labors") or [])]
    print("CLOTHESMAKER holders:",
          [(c.get("name"), c.get("id"), c.get("mood"),
            c.get("pos")) for c in clothes])
    forge = [c for c in cits
             if set(c.get("labors") or []) & set(FORGE_LABORS)]
    print("forge-labor holders:",
          [(c.get("name"), c.get("id"), c.get("mood"),
            [l for l in (c.get("labors") or [])
             if l in FORGE_LABORS], c.get("pos")) for c in forge])
    bembul = next((c for c in cits if c.get("id") == 13525), None)
    print("Bembul:", json.dumps(bembul, default=str)[:600]
          if bembul else "NOT FOUND")
    print("stocks:", json.dumps(fs.get("stocks"), default=str))
    # Anvil hunt: dump whatever the items read carries.
    try:
        items = observe.collect(client, sections=("items",),
                                timeout=120.0)
        blob = json.dumps(items, default=str)
        print("items keys:", sorted(items.keys()))
        print("items blob chars:", len(blob))
        low = blob.lower()
        print("anvil mentions in items blob:",
              low.count("anvil"))
        for key in ("anvil", "ANVIL"):
            i = blob.find(key)
            while i != -1:
                print("  ...", blob[max(0, i - 120):i + 120])
                i = blob.find(key, i + 1)
                if i > 0 and blob.count(key, 0, i) > 4:
                    break
    except Exception as exc:  # noqa: BLE001 - report, don't fail
        print("items read failed:", repr(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
