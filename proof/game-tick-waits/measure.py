#!/usr/bin/env python3
"""Before/after measurements on the scratch fort (RPC 5084).

Legs:
  advance <interval> <target>  one _advance_window, game unpaused
  wait <cook|brew> <timeout>   never-true predicate in the task's
                               collect shape, _wait_for_paused
  task <name> <wait>           real task via scratch daemon HTTP
                               8814, ticks/wall around it
Prints one JSON line per leg: ticks advanced, wall, iterations.
"""
import json
import sys
import time
import urllib.request
from pathlib import Path

WT = Path("/home/hatch/workspace/urist-worktrees/game-tick-waits")
SCR = Path("/home/hatch/workspace/df-agent-harness/scratch/"
           "game-tick-waits")
sys.path.insert(0, str(WT / "src"))
from dfhack_rpc import DFHackClient  # noqa: E402
from dfagent_harness import actions, observe  # noqa: E402
from dfagent_harness.announcement_popup import read_game_date  # noqa: E402

c = DFHackClient("127.0.0.1", 5084, timeout=60)


def abs_tick():
    date = read_game_date(c)
    return None if date is None else date[0] * 403200 + date[1]


def emit(leg, **kw):
    print(json.dumps({"leg": leg, **kw}, sort_keys=True), flush=True)


leg = sys.argv[1]
if leg == "advance":
    interval, target = float(sys.argv[2]), int(sys.argv[3])
    from dfagent_harness.daemon import Daemon, DaemonConfig
    cfg = DaemonConfig(planner_interval=interval,
                       advance_target_ticks=target,
                       advance_max_seconds=60.0,
                       advance_poll_seconds=0.25,
                       diary_enabled=False)
    daemon = Daemon(state_dir=SCR / "measure-state", config=cfg)
    daemon.client = c
    if actions.get_paused(c):
        actions.unpause_with_guard(c)
    t0 = time.monotonic()
    stats = daemon._advance_window()
    wall = time.monotonic() - t0
    actions.set_paused(c, True, send_space=False)
    emit("advance", interval=interval, target=target, wall_s=round(wall, 2),
         advanced=stats.get("advanced"), reason=stats.get("reason"))
elif leg == "wait":
    shape, timeout = sys.argv[2], float(sys.argv[3])
    sections = (("jobs", "items") if shape == "cook" else ("jobs",))
    iters = [0]

    def pred():
        iters[0] += 1
        observe.collect(c, sections=sections)
        return None

    start = abs_tick()
    t0 = time.monotonic()
    result = actions._wait_for_paused(c, pred, timeout)
    wall = time.monotonic() - t0
    end = abs_tick()
    emit("wait", shape=shape, timeout=timeout, wall_s=round(wall, 2),
         ticks=(None if start is None or end is None else end - start),
         iterations=iters[0], result=result,
         paused=actions.get_paused(c))
elif leg == "task":
    name, wait = sys.argv[2], float(sys.argv[3])
    count = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    start = abs_tick()
    t0 = time.monotonic()
    req = urllib.request.Request(
        f"http://127.0.0.1:8814/v1/tasks/{name}",
        data=json.dumps({"wait": wait, "count": count}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=900) as resp:
        out = json.loads(resp.read())
    wall = time.monotonic() - t0
    end = abs_tick()
    emit("task", name=name, wait=wait, count=count,
         wall_s=round(wall, 2),
         ticks=(None if start is None or end is None else end - start),
         ok=out.get("ok"), reason=out.get("reason"))
else:
    raise SystemExit(f"unknown leg {leg}")
