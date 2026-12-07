"""Probe the tile class/material at the slab dig site (read-only).

Reads the raw column at the deep down-stair tile (92,96) and the
stair column (95,95) from the scratch DF RPC (5019) BEFORE the
slab dig executes, to settle wrong-material vs verification-lag
for the dig-ok1-stone observation.
"""
import json
import sys

sys.path.insert(0, "/home/mikey/urist-worktrees/ghost-slab-stone-zero/src")
from dfagent_harness.column import read_column  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402


def main() -> int:
    client = DFHackClient("127.0.0.1", 5019)
    for x, y in ((92, 96), (95, 95)):
        col = read_column(client, x, y)
        strata = col.get("strata") or []
        print(f"column ({x},{y}):")
        for s in strata:
            if 60 <= s.get("z0", 0) <= 68 or 60 <= s.get("z1", 0) <= 68:
                print("  ", json.dumps(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
