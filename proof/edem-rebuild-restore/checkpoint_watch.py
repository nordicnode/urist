#!/usr/bin/env python3
"""Watch for a fed gatherer, then pause + snapshot + checkpoint.

The staged batch (173 GatherPlants jobs) is being worked by the
gatherers (Mestthos #5412, Ber #1709). A gatherer is fed for
~9000 ticks after a meal (hunger resets to ~1019, resume line
10000). The checkpoint must catch a gatherer fed while batch
jobs still exist: that is the rewind target whose later suspend
is a phantom ticket (job exists unsuspended, dwarf fed).

Polls snapshot.py every 60 s (the probe.py cadence). On trigger
(a gatherer hunger < 10000 and >= 20 GatherPlants jobs):
pause the daemon loop (freezes the game), snapshot the frozen
state, then run checkpoint.py (quicksave + copy the dated
backup). Exits 0 on a checkpoint, 1 if the checkpoint fails
(the batch persists; retry at the next fed window).

Usage (on Mikey's machine, from the proof dir):
  /home/mikey/urist/.venv/bin/python \\
    proof/edem-rebuild-restore/checkpoint_watch.py \\
    STATE_DIR CHECKPOINT_DIR SNAPSHOT_PATH [GATHERER_IDS...]
Defaults: gatherers 5412 1709.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = "/home/mikey/urist/.venv/bin/python"
SCRATCH = Path("/home/mikey/urist/scratch/edem-rebuild-restore")


def _run(cmd, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(cmd, capture_output=True, text=True, env=e)


def _snapshot(out_path):
    r = _run([VENV, str(HERE / "snapshot.py"), str(out_path)])
    if r.returncode != 0:
        print(f"snapshot failed: {r.stdout[-500:]} {r.stderr[-500:]}",
              flush=True)
        return None
    return json.loads(Path(out_path).read_text())


def main(argv) -> int:
    state_dir = Path(argv[0])
    checkpoint_dir = Path(argv[1])
    snap_path = Path(argv[2])
    gatherers = [int(x) for x in argv[3:]] or [5412, 1709]
    env = {"EDEM_STATE_DIR": str(state_dir)}
    tmp = SCRATCH / "snap-watch-tmp.json"
    print(f"watching gatherers {gatherers} for hunger < 10000 "
          f"(state {state_dir})", flush=True)
    while True:
        data = _snapshot(tmp)
        if data is None:
            time.sleep(60)
            continue
        tick = data.get("tick")
        gathers = [j for j in data.get("jobs", [])
                   if j.get("type") == "GatherPlants"]
        fed = [c for c in data.get("citizens", [])
               if c.get("id") in gatherers
               and isinstance(c.get("hunger"), int)
               and c["hunger"] < 10000]
        by_id = {c["id"]: c for c in data.get("citizens", [])}
        print(f"tick={tick} gathers={len(gathers)} " +
              " ".join(
                  f"#{g}={by_id.get(g, {}).get('hunger')}"
                  for g in gatherers), flush=True)
        if fed and len(gathers) >= 20:
            who = fed[0]
            print(f"TRIGGER: gatherer #{who['id']} {who['name']} "
                  f"fed (hunger {who['hunger']}) at tick {tick}, "
                  f"{len(gathers)} gather jobs — pausing loop",
                  flush=True)
            r = _run([VENV, str(HERE / "scratch_client.py"),
                      "pause"], env=env)
            print(f"pause: {r.stdout.strip()}", flush=True)
            data2 = _snapshot(snap_path)
            if data2 is None:
                return 1
            print(f"frozen snapshot -> {snap_path} "
                  f"(tick {data2.get('tick')}, "
                  f"paused={data2.get('paused')})", flush=True)
            r = _run([VENV, str(HERE / "checkpoint.py"),
                      str(state_dir), str(checkpoint_dir)], env=env)
            print(r.stdout, flush=True)
            if r.returncode != 0:
                print(f"checkpoint FAILED: {r.stderr}", flush=True)
                return 1
            print(f"CHECKPOINT OK -> {checkpoint_dir}", flush=True)
            return 0
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
