#!/usr/bin/env python3
"""scan2.py — find control targets on the scratch fort (RPC 5040):
(a) other isolated pillar tiles' neighbourhoods;
(b) any CONNECTED wall mass at z=50 (WALL with WALL neighbour);
(c) dug rooms at z=49 near the fort centre (for an underground
horizontal-dig control).
"""
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness.digging import tile_class_at, tile_shapes  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

PORT = 5040


def main():
    client = DFHackClient("127.0.0.1", PORT, timeout=30.0)
    client.connect()
    print("=== (a) other pillar tiles: 3x3 shapes z=50/51 ===")
    for (px, py) in [(15, 95), (14, 100), (5, 101), (15, 101)]:
        for z in (50, 51):
            tiles = [(x, y, z) for x in range(px - 1, px + 2)
                     for y in range(py - 1, py + 2)]
            sh = tile_shapes(client, tiles)
            rows = []
            for y in range(py - 1, py + 2):
                rows.append(" ".join(
                    f"{sh.get((x, y, z), ('?',))[0][:4]:>4}"
                    for x in range(px - 1, px + 2)))
            print(f"  ({px},{py}) z={z}:")
            for r in rows:
                print(f"    {r}")
    print("=== (b) WALL tiles at z=50, x=0..95, y=50..140 ===")
    tiles = [(x, y, 50) for y in range(50, 141) for x in range(0, 96)]
    sh = tile_shapes(client, tiles)
    walls = [(x, y) for (x, y, _z), (s, _d) in sh.items() if s == "WALL"]
    print(f"  {len(walls)} WALL tiles at z=50 in the scan region")
    for (x, y) in walls:
        nbs = [(x + dx, y + dy) for dx, dy in
               ((1, 0), (-1, 0), (0, 1), (0, -1))]
        wn = sum(1 for (nx, ny) in nbs
                 if sh.get((nx, ny, 50), ("?",))[0] == "WALL")
        print(f"  WALL ({x},{y},50) wall-neighbours={wn} "
              f"class={tile_class_at(client, x, y, 50)}")
    print("=== (c) z=49 map x=0..24, y=78..102 ===")
    tiles49 = [(x, y, 49) for y in range(78, 103) for x in range(0, 25)]
    sh49 = tile_shapes(client, tiles49)
    sym = {"WALL": "W", "FLOOR": "F", "RAMP": "R", "RAMP_TOP": "r",
           "STAIR_UP": "S", "STAIR_DOWN": "s", "STAIR_UPDOWN": "U"}
    for y in range(78, 103):
        row = "".join(sym.get(sh49.get((x, y, 49), ("?",))[0], "?")
                      for x in range(0, 25))
        print(f"  y={y:3d} {row}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
