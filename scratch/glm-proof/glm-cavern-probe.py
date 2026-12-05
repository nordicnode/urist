#!/usr/bin/env python3
"""glm-cavern-probe.py — why did the dig-proof cavern scan find nothing?

Reads the known cavern columns (x16-24, y152-184, cavern z24-34),
prints the merged runs, the ceiling tile's raw class at z35, and the
check_dig_box verdicts (allow_cavern False vs True) for a down-stair
on the ceiling tile — using the SAME defaults the dig-proof survey
uses (no surface_z / entrance passed). No daemon needed.
"""

import argparse
import json
import sys
from pathlib import Path

COLUMNS = [(16, 152), (16, 160), (16, 168), (24, 176), (24, 184),
           (20, 160), (20, 168)]


def raw_class_at(col, z):
    for s in col.get("strata") or []:
        if isinstance(s, dict) and s.get("z0", 0) <= z <= s.get("z1", 0):
            return s.get("class"), s.get("unrevealed")
    return None, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--surface-z", type=int, default=50)
    args = ap.parse_args()
    sys.path.insert(0, str(Path(args.repo) / "src"))
    from dfagent_harness.column import merge_strata
    from dfagent_harness import column as column_mod
    from dfagent_harness.digging import check_dig_box
    from dfhack_rpc import DFHackClient

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()
    for (gx, gy) in COLUMNS:
        col = column_mod.read_column(client, gx, gy)
        runs = merge_strata(col.get("strata") or [], args.surface_z)
        cavern_runs = [r for r in runs if r.get("class") == "cavern space"]
        entry = {"x": gx, "y": gy,
                 "cavern_runs": cavern_runs,
                 "all_runs": [(r.get("class"), r.get("z0"),
                               r.get("z1"), r.get("unrevealed"))
                              for r in runs]}
        for run in cavern_runs:
            cz = run["z1"] + 1
            cls, unrev = raw_class_at(col, cz)
            box = (gx, gy, cz, gx, gy, cz)
            closed = check_dig_box(client, box, "down-stair",
                                   allow_cavern=False)
            open_v = check_dig_box(client, box, "down-stair",
                                   allow_cavern=True)
            entry["ceiling"] = {"z": cz, "raw_class": cls,
                                "unrevealed": unrev}
            entry["box"] = list(box)
            entry["closed"] = closed
            entry["open"] = open_v
        print(json.dumps(entry, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
