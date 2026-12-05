#!/usr/bin/env python3
"""glm-cavern-diag.py — is there a revealed cavern anywhere on the
scratch fort's map? The T3 gate needs a MERGED "cavern space" run
(a tall open run below the surface). Counts revealed vs unrevealed
cavern-space runs on a step-8 column grid and prints locations.

Read-only (column reads on a paused game). Usage:
    /home/mikey/urist/.venv/bin/python glm-cavern-diag.py \
        --repo ... --df-port 5020 --surface-z 50
"""
import argparse
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--surface-z", type=int, default=50)
    args = ap.parse_args()
    sys.path.insert(0, str(Path(args.repo) / "src"))
    from dfagent_harness import column as column_mod
    from dfagent_harness.column import merge_strata
    from dfhack_rpc import DFHackClient

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()
    revealed = []
    unrevealed = []
    n = 0
    for gx in range(0, 192, 8):
        for gy in range(0, 192, 8):
            n += 1
            try:
                col = column_mod.read_column(client, gx, gy)
                runs = merge_strata(col.get("strata") or [],
                                    args.surface_z)
            except Exception as exc:  # noqa: BLE001
                print(f"col ({gx},{gy}) error: {exc}")
                continue
            for run in runs:
                if run.get("class") != "cavern space":
                    continue
                item = {"x": gx, "y": gy,
                        "z0": run.get("z0"), "z1": run.get("z1"),
                        "levels": run.get("levels")}
                if run.get("unrevealed"):
                    unrevealed.append(item)
                else:
                    revealed.append(item)
    print(f"columns read: {n}")
    print(f"revealed cavern-space runs: {len(revealed)}")
    for item in revealed[:10]:
        print("  revealed:", item)
    print(f"unrevealed cavern-space runs: {len(unrevealed)}")
    for item in unrevealed[:10]:
        print("  unrevealed:", item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
