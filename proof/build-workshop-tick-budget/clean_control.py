#!/usr/bin/env python3
"""Clean-route control: one clothier build with NO poll loop.

Replicates the build-workshop-timeout verify_fix route as
closely as possible: fresh pristine reload, holder idle (no
gather pinning, no CBA execution, no concurrent polling), place
via the real `build_workshop` in the calling thread with a
40,000-tick budget / 1200 s wall backstop, and record the game
tick before placement and after return. The total is the
discriminator: if clean idle-holder builds land ~13-14k ticks
(verify_fix got 13,767) while the gather-pinned + CBA + polling
rig lands 17-23k, the difference is the holder's state / the
rig, and the PROOF must say which; if the clean total also
lands ~18-23k, the long totals are the game's own distribution.

Scratch only (:107 / RPC 5007, own tree). No polling loop at
all — the action's own wait is the only game driver.

Usage (on Mikey's machine, from the worktree):
  /home/mikey/urist/.venv/bin/python \\
    proof/build-workshop-tick-budget/clean_control.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

RPC_PORT = 5007
OUT = HERE / "clean-control-summary.json"


def tick(client) -> int | None:
    s = actions._read_section(client, "status", timeout=30.0)
    return s.get("year_tick")


def main() -> int:
    r = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         str(HERE / "start_scratch.py")],
        capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    print(r.stderr, file=sys.stderr, flush=True)
    if r.returncode != 0:
        print("start_scratch failed", file=sys.stderr)
        return 3
    client = DFHackClient(port=RPC_PORT, timeout=30.0)
    if not actions.get_paused(client):
        actions.set_paused(client, True, send_space=False)
    full = observe.collect(client, timeout=120.0)
    fs = state_summary(full)
    clothes = [c for c in fs["citizen_list"]
               if "CLOTHESMAKER" in (c.get("labors") or [])]
    bembul = next((c for c in fs["citizen_list"]
                   if c.get("id") == 13525), None)
    print("holders:", [(c.get("name"), c.get("id"), c.get("pos"))
                       for c in clothes], flush=True)
    print("bembul job:", (bembul or {}).get("job"),
          "pos:", (bembul or {}).get("pos"), flush=True)
    t_place = tick(client)
    t0 = time.monotonic()
    try:
        res = actions.build_workshop(
            client, "clothier", (100, 96, 65),
            build_timeout=1200.0, build_tick_budget=40000.0)
        outcome = {"ok": res.ok, "error_kind": res.error_kind,
                   "reason": res.reason, "detail": res.detail}
    except Exception as exc:  # noqa: BLE001 - recorded
        outcome = {"raised": repr(exc)}
    t_done = tick(client)
    summary = {
        "tag": "CLEAN-IDLE",
        "kind": "clothier",
        "site": [100, 96, 65],
        "tick_place": t_place,
        "tick_done": t_done,
        "total_ticks": (t_done - t_place
                       if t_done is not None and t_place is not None
                       else None),
        "wall_s": round(time.monotonic() - t0, 1),
        "holder_pos_at_place": (bembul or {}).get("pos"),
        "outcome": outcome,
    }
    try:
        actions.set_paused(client, True, send_space=False)
    except Exception:  # noqa: BLE001 - best effort
        pass
    with open(OUT, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    print("SUMMARY " + json.dumps(summary, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
