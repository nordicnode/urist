#!/usr/bin/env python
"""Events journal summary for the pilot state dir. Read-only."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

evs = [json.loads(line) for line in
       Path("/tmp/year-tier-state/events.jsonl").read_text()
       .splitlines() if line.strip()]
print("events:", len(evs))
print(Counter(e.get("type") for e in evs))
for e in evs:
    print(e.get("type"), e.get("tick"),
          str(e.get("data"))[:120] if e.get("data") else "")
