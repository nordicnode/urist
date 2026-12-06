#!/usr/bin/env python
"""Probe the scratch daemon's quicksave: request it, poll status,
report whether the save landed on disk. Read-only except the
quicksave request itself (game is paused; a save is the point)."""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8790"
TOKEN = Path("/tmp/year-tier-state/token").read_text().strip()
SAVE = Path("/home/mikey/urist/scratch/year-tier-scoping/df/data/save"
            "/region2-00125-04-01/world.sav")


def call(path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"content-type": "application/json",
                 "authorization": f"Bearer {TOKEN}"},
        method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, json.loads(resp.read().decode())


print("world.sav mtime before:", SAVE.stat().st_mtime)
print("quicksave POST:", call("/v1/control/quicksave", {}))
for i in range(12):
    time.sleep(10)
    status, body = call("/v1/control/daemon")
    qs = body.get("quicksave") if isinstance(body, dict) else None
    print(f"t+{(i + 1) * 10}s quicksave status:", qs,
          "world.sav mtime:", SAVE.stat().st_mtime)
    if isinstance(qs, dict) and qs.get("state") in ("done", "error", "idle"):
        break
print("world.sav mtime after:", SAVE.stat().st_mtime)
