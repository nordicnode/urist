#!/usr/bin/env python3
"""Decision-cadence leg: resume scratch daemon loop (rule decider,
advance_target 50, planner_interval 1), count planner decisions
while the game advances >=1200 ticks, then pause the loop.

Decisions are journal.db `decisions` rows; game tick via the
scratch RPC clock. Prints one JSON line.
"""
import json
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/game-tick-waits")
STATE = Path("/home/hatch/workspace/df-agent-harness/scratch/"
             "game-tick-waits/state")
sys.path.insert(0, str(WT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness.announcement_popup import read_game_date  # noqa: E402

c = DFHackClient("127.0.0.1", 5084, timeout=30)


def abs_tick():
    date = read_game_date(c)
    return None if date is None else date[0] * 403200 + date[1]


def decisions():
    db = sqlite3.connect(f"file:{STATE / 'journal.db'}?mode=ro",
                         uri=True)
    try:
        rows = db.execute(
            "SELECT COUNT(*) FROM decisions").fetchone()
        windows = db.execute(
            "SELECT COUNT(*) FROM daemon_events "
            "WHERE kind='advance_window'").fetchone()
        return rows[0], windows[0]
    finally:
        db.close()


def post(path):
    req = urllib.request.Request(
        f"http://127.0.0.1:8814{path}", data=b"{}",
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


start_tick = abs_tick()
start_count, start_windows = decisions()
print(f"start tick={start_tick} decisions={start_count} "
      f"windows={start_windows}", flush=True)
print("resume:", post("/v1/control/daemon/resume"), flush=True)
t0 = time.monotonic()
deadline = t0 + 900
end_tick = start_tick
while time.monotonic() < deadline:
    time.sleep(10)
    tick = abs_tick()
    if tick is not None:
        end_tick = tick
    count, windows = decisions()
    print(f"+{time.monotonic() - t0:.0f}s tick={end_tick} "
          f"advanced={end_tick - start_tick} "
          f"decisions={count - start_count} "
          f"windows={windows - start_windows}", flush=True)
    if end_tick - start_tick >= 1200:
        break
print("pause:", post("/v1/control/daemon/pause"), flush=True)
count, windows = decisions()
advanced = end_tick - start_tick
made = count - start_count
ticks_made = windows - start_windows
print(json.dumps({
    "leg": "cadence", "advanced_ticks": advanced,
    "decisions": made, "decision_ticks": ticks_made,
    "decisions_per_1200_ticks": (
        round(ticks_made * 1200 / advanced, 2) if advanced else None),
    "wall_s": round(time.monotonic() - t0, 1),
    "start_tick": start_tick, "end_tick": end_tick,
}, sort_keys=True), flush=True)
