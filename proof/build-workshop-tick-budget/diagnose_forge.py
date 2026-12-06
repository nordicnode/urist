#!/usr/bin/env python3
"""Diagnose the forge placement failure (F-NEAR).

Fresh pristine reload, census, enable FORGE_WEAPON on Bembul
(the pristine fort has no forge-labor holder), then call
build_workshop for a forge at (110,82,65) directly (short wall
timeout so a successful placement returns quickly) and print
the full outcome: ok / error / reason. If placement raises,
the exception is the diagnosis. Also probes the site and the
BOULDER material first, and prints the buildings list after,
so a silent non-placement is visible.

Scratch only (:107 / RPC 5007, own tree).

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/build-workshop-tick-budget/diagnose_forge.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

RPC_PORT = 5007


def main() -> int:
    r = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         str(HERE / "start_scratch.py")],
        capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    print(r.stderr, file=sys.stderr, flush=True)
    if r.returncode != 0:
        return 3
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    site = (110, 82, 65)
    probe = actions._run_helper(
        client, "probe_site.lua",
        {"x": site[0], "y": site[1], "z": site[2],
         "width": 3, "height": 3,
         "from_x": None, "from_y": None, "from_z": None},
        timeout=30.0)
    print("site probe:", json.dumps(probe, default=str), flush=True)
    mat = actions._run_helper(
        client, "probe_material.lua", {"item_type": "BOULDER"},
        timeout=30.0)
    print("boulder probe:", json.dumps(mat, default=str), flush=True)
    tog = actions.labor_toggle(client, 13525, "FORGE_WEAPON", True)
    print("forge toggle:", tog.ok, tog.reason, flush=True)
    try:
        res = actions.build_workshop(
            client, "forge", site,
            build_timeout=30.0, build_tick_budget=15000.0)
        print("build_workshop:", json.dumps(
            {"ok": res.ok, "error_kind": res.error_kind,
             "reason": res.reason, "detail": res.detail},
            default=str), flush=True)
    except Exception as exc:  # noqa: BLE001 - the diagnosis
        print("build_workshop RAISED:", repr(exc), flush=True)
    b = actions._read_section(client, "buildings", timeout=30.0)
    ws = [x for x in (b.get("list") or [])
          if x.get("type") == "Workshop"]
    print("workshops now:",
          [(x.get("subtype"), x.get("id"), x.get("center"),
            x.get("construction_stage")) for x in ws], flush=True)
    try:
        actions.set_paused(client, True, send_space=False)
    except Exception:  # noqa: BLE001 - best effort
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
