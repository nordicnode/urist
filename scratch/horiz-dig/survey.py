#!/usr/bin/env python3
"""survey.py — map the surface stone outcrop around (3,95,50) on the
scratch Udibendok fort (RPC 5040, no daemon): tile shapes + column
classes at z=49/50/51, the outcrop extent, and the in-process
check_dig_box verdict for the vanishing box vs controls.
"""
import json
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.actions import _run_helper  # noqa: E402
from dfagent_harness.digging import (  # noqa: E402
    check_dig_box, tile_class_at, tile_shapes)
from dfhack_rpc import DFHackClient  # noqa: E402

PORT = 5040


def main():
    client = DFHackClient("127.0.0.1", PORT, timeout=30.0)
    client.connect()
    cx, cy, cz = 3, 95, 50
    print("=== centre column (3,95) classes ===")
    for z in (48, 49, 50, 51, 52):
        print(f"  (3,95,{z}) class={tile_class_at(client, 3, 95, z)}")
    print("=== 3x3 neighbourhood shapes+classes, z=49/50/51 ===")
    tiles = [(x, y, z) for z in (49, 50, 51)
             for x in range(cx - 1, cx + 2)
             for y in range(cy - 1, cy + 2)]
    shapes = tile_shapes(client, tiles)
    for z in (49, 50, 51):
        print(f"  -- z={z} (shape/class) --")
        for y in range(cy - 1, cy + 2):
            row = []
            for x in range(cx - 1, cx + 2):
                sh, _d = shapes.get((x, y, z), ("?", -9))
                cl = tile_class_at(client, x, y, z)
                mark = "*" if (x, y) == (cx, cy) else " "
                row.append(f"{mark}{sh}/{cl}")
            print(f"    y={y}: " + " | ".join(row))
    print("=== outcrop map z=50, x=0..16, y=88..102 (shape initial) ===")
    grid = [(x, y, 50) for y in range(88, 103) for x in range(0, 17)]
    sh50 = tile_shapes(client, grid)
    grid49 = [(x, y, 49) for y in range(88, 103) for x in range(0, 17)]
    sh49 = tile_shapes(client, grid49)
    print("    x: 0........16  (W=wall/stone, F=floor, .=open/air, R=ramp, S=stair, T=tree?)")
    for y in range(88, 103):
        r50 = "".join(
            {"WALL": "W", "FLOOR": "F", "RAMP": "R", "RAMP_TOP": "r",
             "STAIR_UP": "S", "STAIR_DOWN": "s", "STAIR_UPDOWN": "U",
             "TREE": "T", "SHRUB": "t", "BOULDER": "B"}.get(
                sh50.get((x, y, 50), ("?",))[0], "?")
            if sh50.get((x, y, 50), ("?",))[0] not in
            ("OPEN", "AIR", "EMPTY") else "."
            for x in range(0, 17))
        r49 = "".join(
            {"WALL": "W", "FLOOR": "F", "RAMP": "R", "RAMP_TOP": "r",
             "STAIR_UP": "S", "STAIR_DOWN": "s", "STAIR_UPDOWN": "U",
             "TREE": "T", "SHRUB": "t", "BOULDER": "B"}.get(
                sh49.get((x, y, 49), ("?",))[0], "?")
            if sh49.get((x, y, 49), ("?",))[0] not in
            ("OPEN", "AIR", "EMPTY") else "."
            for x in range(0, 17))
        print(f"  y={y:3d} z50:{r50}  z49:{r49}")
    print("=== full shape values z=50 for stone tiles in map ===")
    for y in range(88, 103):
        for x in range(0, 17):
            s = sh50.get((x, y, 50), ("?",))[0]
            if s == "WALL":
                print(f"  WALL at ({x},{y},50) class="
                      f"{tile_class_at(client, x, y, 50)}")
    print("=== reference tiles ===")
    for (x, y, z) in [(2, 76, 50), (7, 87, 50), (7, 87, 49)]:
        print(f"  ({x},{y},{z}) shape={tile_shapes(client, [(x, y, z)]).get((x, y, z))} "
              f"class={tile_class_at(client, x, y, z)}")
    print("=== in-process check_dig_box (areas=None) ===")
    for box, mode in [((3, 95, 50, 3, 95, 50), "dig"),
                      ((2, 76, 50, 2, 76, 50), "down-stair"),
                      ((7, 87, 50, 7, 87, 50), "down-stair")]:
        v = check_dig_box(client, box, mode, areas=None, surface_z=50,
                          entrance=(7, 87))
        print(f"  {box} {mode}: ok={v['ok']} reachable={v['reachable']} "
              f"reason={v['reason']}")
    print("=== announcements tail (baseline) ===")
    try:
        rep = _run_helper(client, "reports.lua", {})
        print(json.dumps(rep)[:2000])
    except Exception as exc:  # noqa: BLE001
        print(f"  reports probe failed: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
