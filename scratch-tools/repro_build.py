#!/usr/bin/env python3
"""Reproduce the R2-20 reachability defect via build_workshop('loom').

Calls the harness's own build_workshop (same path the design track
used) on the scratch fort, then dumps the gamelog announcements
around the build. Prints the ActionResult.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions  # noqa: E402

KIND = sys.argv[1] if len(sys.argv) > 1 else "loom"
POS = tuple(int(v) for v in (sys.argv[2].split(",")
                             if len(sys.argv) > 2 else (88, 100, 175)))
TIMEOUT = float(sys.argv[3]) if len(sys.argv) > 3 else 180.0

with DFHackClient("127.0.0.1", 5006, timeout=30.0) as client:
    site = actions._run_helper(
        client, "probe_site.lua",
        {"x": POS[0], "y": POS[1], "z": POS[2], "width": 3,
         "height": 3, "from_x": 93, "from_y": 105, "from_z": 175})
    print("site:", site)
    if not site.get("free"):
        sys.exit(2)
    t0 = time.time()
    res = actions.build_workshop(client, KIND, POS,
                                 build_timeout=TIMEOUT,
                                 from_pos=(93, 105, 175))
    print(f"build took {time.time() - t0:.1f}s")
    print("ok:", res.ok)
    print("reason:", res.reason)
    print("error_kind:", res.error_kind)
    print("detail:", res.detail)
    print("after:", res.after)
    # Announcements: what did the game say?
    try:
        reps = actions._read_section(client, "reports", timeout=30.0)
        items = reps.get("list") or reps.get("reports") or []
        print("reports tail:", str(items)[-2000:])
    except Exception as exc:  # noqa: BLE001
        print("reports read failed:", exc)
