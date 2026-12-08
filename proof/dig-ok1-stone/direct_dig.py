#!/usr/bin/env python3
"""Direct (no daemon, no HTTP) dig probe for dig-ok1-stone.

Calls actions.act() in-process against the scratch DF (RPC 5020)
so the ActionResult is observable even when the HTTP response
serialization would crash on verify_dig's tuple-keyed "shapes".

Steps:
  1. paused? + stone before (stocks.lua) + job 6513 dump
  2. act(dig_to_completion, box=[92,96,64], mode=down-stair,
     surface_z=65, entrance=[95,95])
  3. stone after + tile shape after + designations/jobs after

Usage:
  direct_dig.py            — the deep down-stair at (92,96,64)
  direct_dig.py up         — the deep up-stair at (92,96,63)
  direct_dig.py room       — the deep room (derive box live)
  direct_dig.py stone      — stone + tile state only, no dig
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent
                       / "src"))
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness import actions, digging  # noqa: E402
from dfagent_harness.actions import _run_helper  # noqa: E402

CLIENT = DFHackClient(port=5020)


def _sanitize(obj):
    if isinstance(obj, dict):
        return {str(k): _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v) for v in obj]
    return obj


def stone_now() -> object:
    out = _run_helper(CLIENT, "stocks.lua", {})
    sk = out.get("stocks") or out
    return sk.get("stone_units", sk)


def tile_state() -> dict:
    shapes = digging.tile_shapes(
        CLIENT, [(92, 96, 64), (92, 96, 63), (95, 95, 64)])
    des = _run_helper(
        CLIENT, "probe_dig.lua",
        {"x0": 92, "y0": 96, "z0": 64,
         "x1": 92, "y1": 96, "z1": 64})
    jobs = _run_helper(
        CLIENT, "probe_jobs_at.lua",
        {"tiles": [[92, 96, 64], [92, 96, 63]],
         "types": ["CarveDownwardStaircase",
                   "CarveUpwardStaircase", "Dig"]})
    return {"shapes": {str(k): v for k, v in shapes.items()},
            "dig_total_92_96_64": des.get("dig_total"),
            "jobs": jobs.get("jobs")}


def job_dump(job_id: int) -> dict:
    return _run_helper(CLIENT, "probe_job_dump.lua",
                       {"job_ids": [job_id]})


def run_dig(box, mode, **kw) -> None:
    print(f"stone before: {stone_now()}", flush=True)
    print(f"tile state before: {json.dumps(tile_state())}",
          flush=True)
    print(f"paused before: {actions.get_paused(CLIENT)}", flush=True)
    t0 = time.time()
    res = actions.act(CLIENT, "dig_to_completion", box=tuple(box),
                      mode=mode, **kw)
    print(f"took {time.time() - t0:.1f}s", flush=True)
    print("RESULT:", json.dumps(_sanitize(res.__dict__),
                                indent=1, default=str), flush=True)
    print(f"stone after: {stone_now()}", flush=True)
    print(f"tile state after: {json.dumps(tile_state())}",
          flush=True)
    print(f"paused after: {actions.get_paused(CLIENT)}", flush=True)


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "down"
    if cmd == "stone":
        print(f"stone: {stone_now()}")
        print(f"tile state: {json.dumps(tile_state())}")
        print(f"paused: {actions.get_paused(CLIENT)}")
        print("job 6513:", json.dumps(
            _sanitize(job_dump(6513)))[:1500])
        return 0
    if cmd == "down":
        run_dig([92, 96, 64, 92, 96, 64], "down-stair",
                surface_z=65, entrance=[95, 95])
        return 0
    if cmd == "up":
        run_dig([92, 96, 63, 92, 96, 63], "up-stair",
                surface_z=65, entrance=[95, 95])
        return 0
    if cmd == "room":
        # Deep room: derive_room_box off the (92,96,64) stair,
        # one level below the dug room (z63).
        box = digging.derive_room_box(
            CLIENT, (92, 96, 64), 65, entrance=(95, 95))
        print(f"deep room box: {box}", flush=True)
        if box is None:
            return 1
        run_dig(list(box), "dig", surface_z=65,
                entrance=[95, 95])
        return 0
    print(f"unknown {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
