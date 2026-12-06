#!/usr/bin/env python3
"""Quick check: partial collect (status/units/jobs/buildings)
speed + state_summary tolerance for missing sections."""

from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

client = DFHackClient(port=5006)
t0 = time.monotonic()
state = observe.collect(
    client, sections=("status", "units", "jobs", "buildings"),
    timeout=120.0)
print(f"partial collect: {time.monotonic() - t0:.1f}s "
      f"keys={sorted(state.keys())} errors={state.get('errors')}")
s = state_summary(state)
print(f"summary: citizens={len(s['citizen_list'])} "
      f"jobs={len(s['jobs'])} buildings={len(s['buildings'])} "
      f"tick={s.get('tick')} paused={s.get('paused')}")
