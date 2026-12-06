#!/usr/bin/env python3
"""Labor census on the scratch fort (game paused).

Counts, for each labor in the rule-relevant set, how many living
citizens hold it — the pool each work type can occupy when a
firing state is engineered. Also prints every citizen's id,
name, job type and labors (compact) so the verify script can
pick its cast. Writes census.json next to this script.

Usage (on Mikey's machine, from the worktree, scratch DF up):
  /home/mikey/urist/.venv/bin/python \\
    proof/rule-1e2-holder-first/census.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import state_summary  # noqa: E402

RPC_PORT = 5006
OUT = HERE / "census.json"

WANT = ("HERBALIST", "MINE", "CUTWOOD", "WOODCUTTING",
        "CLOTHESMAKER", "FORGE_WEAPON", "HAUL_STONE",
        "HAUL_WOOD", "HAUL_ITEM", "HAUL_FOOD", "HAUL_FURNITURE",
        "HAUL_BODY", "CARPENTER", "MASON", "BREWER", "COOK",
        "WEAVER", "PLANT", "FARMER")


def main() -> int:
    client = DFHackClient(port=RPC_PORT)
    client.run_lua("dfh_print('hi')")
    state = observe.collect(client, timeout=120.0)
    s = state_summary(state)
    citizens = s["citizen_list"]
    counts: Counter = Counter()
    for c in citizens:
        for lab in (c.get("labors") or []):
            if lab in WANT:
                counts[lab] += 1
    cast = [{"id": c.get("id"), "name": c.get("name"),
             "job": (c.get("job") or {}).get("type")
             if isinstance(c.get("job"), dict) else None,
             "mood": c.get("mood"),
             "labors": sorted(c.get("labors") or [])}
            for c in citizens]
    doc = {"citizens": len(citizens),
           "labor_counts": dict(sorted(counts.items())),
           "all_labors": sorted({lab for c in citizens
                                 for lab in (c.get("labors") or [])}),
           "cast": cast}
    OUT.write_text(json.dumps(doc, indent=2) + "\n")
    print(json.dumps({"citizens": len(citizens),
                      "labor_counts": dict(sorted(counts.items()))},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
