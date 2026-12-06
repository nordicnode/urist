#!/usr/bin/env python3
"""Check writability of several pending days via hal_diary feed."""
import json
import subprocess
import sys

DAYS = sys.argv[1:]
for day in DAYS:
    out = f"/tmp/hal-diary-feed-{day[4:]}.json"
    r = subprocess.run(
        ["/home/mikey/urist/.venv/bin/python",
         "scripts/hal_diary.py", "feed", "--date", day,
         "--daemon-url", "http://127.0.0.1:8796",
         "--state-dir", "/home/mikey/urist/scratch/hal-diary-writer/state"],
        cwd="/home/mikey/urist-worktrees/hal-diary-writer",
        capture_output=True, text=True)
    if r.returncode != 0:
        print(day, "FEED-FAILED", r.stderr.strip()[:200])
        continue
    open(out, "w").write(r.stdout)
    d = json.load(open(out))
    print(day, "writable:", d.get("writable"),
          "reason:", repr(d.get("gap_reason"))[:160])
