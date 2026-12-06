#!/usr/bin/env python
"""Inspect pilot logs: snapshot tick progression, run boundaries,
model failure, clock rates. Read-only; prints JSON."""
from __future__ import annotations

import json
from pathlib import Path

for f in ["logs/m1-year-pilot.jsonl", "logs/m1-year-pilot-cont.jsonl"]:
    recs = [json.loads(line) for line in Path(f).read_text().splitlines()
            if line.strip()]
    snaps = [r for r in recs if r.get("kind") == "snapshot"]
    print("==", f)
    print(" snap keys:", sorted(snaps[0].keys()))
    print(" snap ticks:", [(s.get("tick_no"), s.get("tick")) for s in snaps])
    print(" run_start:", [{k: r.get(k) for k in ("ts", "days", "model")}
                          for r in recs if r.get("kind") == "run_start"])
    print(" run_end:", [{k: r.get(k) for k in ("ts", "tick", "end_tick",
                                               "reason")}
                        for r in recs if r.get("kind") == "run_end"])
    print(" model_failure:", [r for r in recs
                              if r.get("kind") == "model_failure"])
    print(" stale_tick:", [r for r in recs
                           if r.get("kind") == "stale_tick"])
    print(" clock_advance:", [{k: r.get(k) for k in
                               ("tick_before", "tick_after", "advanced",
                                "rate", "slices")}
                              for r in recs
                              if r.get("kind") == "clock_advance"])
    # End stocks: last snapshot text tail (drink/food lines).
    last = snaps[-1].get("text", "") if snaps else ""
    for line in last.splitlines():
        low = line.lower()
        if "drink" in low or "food" in low or "citizen" in low:
            print(" end-snap:", line.strip()[:200])
