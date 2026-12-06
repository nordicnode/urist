#!/usr/bin/env python3
"""Extract the worker-readable facts from a hal_diary feed JSON:
the head (day, events, decisions, ledger, counts) and the
FEATURED dwarf lines only (relations stripped — dozens of
deities per dwarf, background not news)."""
import json
import sys

path = sys.argv[1]
d = json.load(open(path))
user = d["messages"][1]["content"]
print("date:", d.get("date"), "writable:", d.get("writable"))
print("gap_reason:", repr(d.get("gap_reason")))
head_end = user.find("The dwarves:")
print(user[:head_end])
sec = user[head_end:user.find("Open threads:")]
for line in sec.splitlines():
    if not line.startswith("[FEATURED]"):
        continue
    bits = [b.strip() for b in line.split(";")]
    kept = [b for b in bits
            if not b.startswith("close to")
            and "long-standing" not in b]
    print("\nFEATURED: " + "; ".join(kept))
print("\n--- recent entries ---")
i = user.find("Recent entries")
print(user[i:i + 3000] if i != -1 else "(none)")
