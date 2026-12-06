#!/usr/bin/env python3
"""Wide site + stone scan for workshop-construction-labors-map.

Takes slice.lua terrain renders of z=65 and z=64 over a wide window
around the fort, finds 3x3 floor rects on z=65, verifies each with
probe_site.lua (the same check the build action uses), and reports
loose boulders ('o'), wall tiles ('#') and the z=64 layout (soil vs
rock is NOT visible in the slice — wall material needs a dig test).

Saves scan.json (verified free sites + slice summaries) next to this
script. Game stays paused; read-only.

Usage (on Mikey's machine):
  /home/mikey/urist/.venv/bin/python \\
    proof/workshop-construction-labors-map/scan.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5002
X0, Y0, X1, Y1 = 60, 60, 140, 130


def connect() -> DFHackClient:
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            return client
        except Exception as exc:
            print(f"RPC attempt {attempt + 1} failed: {exc}", flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=RPC_PORT, timeout=60.0)
            time.sleep(10)
    raise SystemExit("RPC never answered")


def slice_grid(client, z: int) -> list[str]:
    out = actions._run_helper(
        client, "slice.lua",
        {"x0": X0, "y0": Y0, "z": z, "x1": X1, "y1": Y1,
         "layer": "terrain"}, timeout=120.0)
    assert out.get("ok"), f"slice z={z} failed: {out}"
    sl = out["slice"]
    grid = sl["grid"]
    print(f"z={z} slice {len(grid)} rows x {len(grid[0])} cols; "
          f"counts: {sl.get('counts')} above: {sl.get('above')} "
          f"below: {sl.get('below')}", flush=True)
    return grid


def floor_rects(grid: list[str]) -> list[tuple[int, int]]:
    found = []
    for y in range(len(grid) - 2):
        for x in range(len(grid[0]) - 2):
            ok = True
            for dy in range(3):
                for dx in range(3):
                    if grid[y + dy][x + dx] not in (".", ","):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                found.append((X0 + x, Y0 + y))
    return found


def main() -> int:
    client = connect()
    g65 = slice_grid(client, 65)
    g64 = slice_grid(client, 64)
    for z, g in ((65, g65), (64, g64)):
        counts: dict[str, int] = {}
        for row in g:
            for ch in row:
                counts[ch] = counts.get(ch, 0) + 1
        print(f"z={z} char counts: {dict(sorted(counts.items()))}",
              flush=True)
    boulders = [(X0 + x, Y0 + y) for y, row in enumerate(g65)
                for x, ch in enumerate(row) if ch == "o"]
    print(f"z=65 loose boulders ('o'): {len(boulders)} {boulders[:20]}",
          flush=True)
    rects = floor_rects(g65)
    print(f"z=65 3x3 floor rects: {len(rects)}", flush=True)
    # Score by distance to the fort centre (95, 95) and verify.
    rects.sort(key=lambda p: (p[0] - 95) ** 2 + (p[1] - 95) ** 2)
    verified = []
    for (x, y) in rects:
        try:
            site = actions._run_helper(
                client, "probe_site.lua",
                {"x": x, "y": y, "z": 65, "width": 3, "height": 3,
                 "from_x": None, "from_y": None, "from_z": None},
                timeout=60.0)
        except Exception as exc:
            print(f"  probe ({x},{y}) error: {exc}", flush=True)
            continue
        if site.get("free"):
            verified.append([x, y, 65])
            print(f"  FREE ({x},{y},65)", flush=True)
        if len(verified) >= 40:
            break
    print(f"verified free sites: {len(verified)}", flush=True)
    (HERE / "scan.json").write_text(json.dumps({
        "window": [X0, Y0, X1, Y1],
        "boulders_z65": boulders,
        "verified_free_sites": verified,
        "z65_counts": {ch: sum(r.count(ch) for r in g65)
                       for ch in sorted(set("".join(g65)))},
        "z64_counts": {ch: sum(r.count(ch) for r in g64)
                       for ch in sorted(set("".join(g64)))},
    }, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
