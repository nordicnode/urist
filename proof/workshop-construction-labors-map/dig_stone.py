#!/usr/bin/env python3
"""Dig stone for workshop-construction-labors-map.

The pristine fort has 0 loose stone (stone_units 0); z=65/64 are all
soil. The first stone is at z=63, a wall column at x=91, y=93-96
right beside the stairwell up-stairs at (92,94)/(92,95). Dig those 4
stone tiles with the harness dig action (real designations, no
dig-now) to produce 4 boulders: mason + forge + magmaforge (1 each)
+ 1 for rock blocks (ashery, via the mason's workshop).

Usage (on Mikey's machine):
  /home/mikey/urist/.venv/bin/python \\
    proof/workshop-construction-labors-map/dig_stone.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient, collect  # noqa: E402

RPC_PORT = 5002
BOX = (91, 93, 63, 91, 96, 63)


def connect() -> DFHackClient:
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            return client
        except Exception as exc:
            print(f"RPC attempt {attempt + 1} failed: {exc}", flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=RPC_PORT, timeout=60.0)
            time.sleep(10)
    raise SystemExit("RPC never answered")


def stone(client) -> int:
    st = collect(client, timeout=120.0)
    return (st.get("stocks") or {}).get("stone_units") or 0


def main() -> int:
    client = connect()
    before = stone(client)
    print(f"stone before: {before}", flush=True)
    t0 = time.monotonic()
    res = actions.dig_to_completion(
        client, BOX, mode="dig", complete_timeout=900.0,
        surface_z=65)
    wall = round(time.monotonic() - t0, 1)
    after = stone(client)
    print(f"dig: ok={res.ok} reason={res.reason} wall_s={wall} "
          f"stone before={before} after={after}", flush=True)
    print(f"paused at end: {actions.get_paused(client)}", flush=True)
    (HERE / "dig-stone.json").write_text(json.dumps({
        "box": list(BOX), "ok": res.ok, "reason": res.reason,
        "wall_s": wall, "stone_before": before,
        "stone_after": after,
    }, indent=2) + "\n")
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
