#!/usr/bin/env python3
"""Ground-truth probe for the dig-ok1-stone track: citizens + MINE
labor + picks + column classes at the deep dig column, read
directly from the scratch DF over RPC (port 5020).

Run between daemon ticks; retries while the daemon holds RPC.
Usage:
  ground_truth.py miners   — citizens with MINE labor, picks census
  ground_truth.py column   — column classes + shapes at (92,96) z63..66
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent
                       / "src"))
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness import digging  # noqa: E402
from dfagent_harness.actions import _run_helper  # noqa: E402

CLIENT = DFHackClient(port=5020)


def _run(name, params=None, tries=6):
    last = None
    for _ in range(tries):
        try:
            out = _run_helper(CLIENT, name, params or {})
            if isinstance(out, dict) and out.get("ok"):
                return out
            last = out
        except Exception as exc:  # noqa: BLE001 - retry on RPC busy
            last = str(exc)
        time.sleep(10)
    return last


def miners() -> None:
    units = _run("units.lua")
    if not isinstance(units, dict):
        print("units.lua failed:", json.dumps(units)[:500])
        return
    sec = units.get("units") or {}
    cits = sec.get("citizens") or units.get("citizens") or []
    if isinstance(cits, dict):
        cits = list(cits.values())
    print(f"citizens in dump: {len(cits)}")
    mine = []
    for c in cits:
        labors = c.get("labors") or []
        if "MINE" in labors:
            mine.append((c.get("id"), c.get("name"),
                         c.get("stress", {}).get("category")
                         if isinstance(c.get("stress"), dict)
                         else c.get("stress"),
                         c.get("pos")))
    print(f"MINE holders: {len(mine)}")
    for m in mine:
        print("  ", m)
    picks = _run("probe_picks.lua", {"pick_subtype": 7})
    print("picks:", json.dumps(picks)[:1200])


def column() -> None:
    classes = digging.column_classes_at(
        CLIENT, 92, 96, [66, 65, 64, 63, 62])
    print("column classes at (92,96):", classes)
    shapes = digging.tile_shapes(
        CLIENT, [(92, 96, 66), (92, 96, 65), (92, 96, 64),
                 (92, 96, 63), (92, 96, 62)])
    print("tile shapes at (92,96):", shapes)
    # The shallow column too: derived stairs were (95,95,64) in the
    # Dec 6 review — check what that tile is on this save.
    classes2 = digging.column_classes_at(
        CLIENT, 95, 95, [66, 65, 64, 63])
    print("column classes at (95,95):", classes2)
    shapes2 = digging.tile_shapes(
        CLIENT, [(95, 95, 65), (95, 95, 64), (95, 95, 63)])
    print("tile shapes at (95,95):", shapes2)


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "miners"
    if cmd == "miners":
        miners()
    elif cmd == "column":
        column()
    else:
        print(f"unknown {cmd}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
