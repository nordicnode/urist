#!/usr/bin/env python3
"""Print the newest scratch journal decisions + HAL failure events."""
import sqlite3
import sys

DB = "/home/mikey/urist/scratch/hal-decider-bridge/state/journal.db"
con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
print("-- newest decisions --")
for r in con.execute(
        "SELECT id, tick, decider, fallback_reason, domain, "
        "action, status, ok FROM decisions "
        "ORDER BY id DESC LIMIT ?", (n,)):
    print(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7])
print("-- hal/model failure events --")
for r in con.execute(
        "SELECT tick, kind, detail FROM daemon_events "
        "WHERE kind IN ('hal_decision_stale', 'model_failure') "
        "ORDER BY id DESC LIMIT 8"):
    print(r[0], r[1], str(r[2])[:200])
print("-- decider counts --")
for r in con.execute(
        "SELECT decider, fallback_reason, COUNT(*) FROM decisions "
        "GROUP BY decider, fallback_reason ORDER BY 1, 2"):
    print(r[0], r[1], r[2])
