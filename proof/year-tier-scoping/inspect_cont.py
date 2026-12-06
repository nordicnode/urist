#!/usr/bin/env python
"""Continuation-log detail: clock moves, stale ticks, end snapshot
headline + stocks. Read-only; prints plain lines."""
from __future__ import annotations

import json
from pathlib import Path

recs = [json.loads(line)
        for line in Path("logs/m1-year-pilot-cont.jsonl").read_text()
        .splitlines() if line.strip()]
for r in recs:
    k = r.get("kind")
    if k in ("clock_advance", "clock_advance_slice", "stale_tick",
             "action_skipped", "action"):
        print(k, {kk: r.get(kk) for kk in
                  ("tick_before", "tick_after", "advanced", "rate",
                   "slices", "tick", "reason", "name", "ok")
                  if kk in r})
    if k == "snapshot":
        t = r.get("text", "")
        for line in t.splitlines():
            if line.startswith("Erushtathtat") or line.startswith("Stocks:"):
                print("snap", r.get("tick_no"), line[:200])
