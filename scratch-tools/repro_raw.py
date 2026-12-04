#!/usr/bin/env python3
"""Replicate probe3's raw path: act_build + unpause + watch.

Places one furnace/workshop via the raw Lua helpers (no
build_workshop), dumps the ConstructBuilding job's job_items,
unpauses, and polls until the building constructs or vanishes.
Usage: repro_raw.py <Furnace|Workshop> <Subtype> <x,y,z>
  <mat_type> <mat_index> [wait_s]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402

BTYPE, SUBTYPE = sys.argv[1], sys.argv[2]
POS = tuple(int(v) for v in sys.argv[3].split(","))
MAT_TYPE, MAT_INDEX = int(sys.argv[4]), int(sys.argv[5])
WAIT = float(sys.argv[6]) if len(sys.argv) > 6 else 180.0

def _run_scratch(client, name, params, timeout=60.0):
    """Run a scratch-tools Lua probe (json.lua prelude + PARAMS)."""
    from dfagent_harness.actions import _lua_literal
    prelude = (WORKTREE / "src" / "dfagent_harness" / "lua"
               / "json.lua").read_text()
    helper = (WORKTREE / "scratch-tools" / name).read_text()
    code = prelude + "\nPARAMS = " + _lua_literal(params) \
        + "\n" + helper
    return client.run_lua_json(code, timeout=timeout)


with DFHackClient("127.0.0.1", 5006, timeout=30.0) as client:
    site = actions._run_helper(
        client, "probe_site.lua",
        {"x": POS[0], "y": POS[1], "z": POS[2], "width": 3,
         "height": 3, "from_x": 93, "from_y": 105, "from_z": 175})
    print("site free:", site.get("free"), "reachable:",
          site.get("reachable"), "problems:", site.get("problems"))
    if not site.get("free"):
        sys.exit(2)
    out = actions._run_helper(
        client, "act_build.lua",
        {"type": BTYPE, "subtype": SUBTYPE, "x": POS[0],
         "y": POS[1], "z": POS[2], "width": 3, "height": 3,
         "mat_type": MAT_TYPE, "mat_index": MAT_INDEX})
    print("placed:", out)
    bid = out["id"]
    ji = _run_scratch(client, "probe_job_items.lua",
                      {"job_type": "ConstructBuilding"})
    print("job_items at placement:",
          json.dumps(ji.get("jobs"), indent=1)[:2000])
    actions.set_paused(client, False)
    print(f"unpaused; polling up to {WAIT:.0f}s ...")
    t0 = time.time()
    verdict = "timeout"
    while time.time() - t0 < WAIT:
        time.sleep(10)
        try:
            st = collect(client)
        except Exception as exc:  # noqa: BLE001 - poll hiccup
            print(f"  t+{time.time()-t0:.0f}s collect failed: {exc}")
            continue
        blist = (st.get("buildings") or {}).get("list") or []
        b = next((x for x in blist if x.get("id") == bid), None)
        jlist = (st.get("jobs") or {}).get("list") or []
        cb = [j for j in jlist if j.get("type") == "ConstructBuilding"]
        elapsed = time.time() - t0
        if b is None:
            print(f"  t+{elapsed:.0f}s BUILDING #{bid} GONE "
                  f"(cancelled); jobs now: {len(cb)}")
            verdict = "cancelled"
            break
        stage = b.get("construction_stage")
        print(f"  t+{elapsed:.0f}s stage={stage} "
              f"cb_jobs={len(cb)} worker="
              f"{cb[0].get('worker') if cb else None}")
        if stage == 3 and not cb:
            verdict = "built"
            print(f"  t+{elapsed:.0f}s BUILT stage 3")
            break
    print("VERDICT:", verdict)
    try:
        st = collect(client)
        reps = st.get("reports") or {}
        items = reps.get("list") or reps if isinstance(reps, list) else []
        print("reports tail:",
              json.dumps(items[-6:], indent=0)[-2000:])
    except Exception as exc:  # noqa: BLE001
        print("reports read failed:", exc)
    actions.set_paused(client, True)
    print("re-paused")
