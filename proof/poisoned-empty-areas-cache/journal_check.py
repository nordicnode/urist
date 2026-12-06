"""Journal evidence for the poisoned-cache arms.

Usage: journal_check.py <state-dir>
Prints every areas_warmed row (the start-time warm's verdict),
every daemon_error row mentioning areas, the daemon_error count,
and the decisions count.
"""
import sqlite3
import sys

state_dir = sys.argv[1]
con = sqlite3.connect(f"file:{state_dir}/journal.db?mode=ro",
                      uri=True, timeout=5.0)
print("areas_warmed rows:")
for at, detail in con.execute(
        "SELECT datetime(at, 'unixepoch'), detail FROM daemon_events "
        "WHERE kind='areas_warmed' ORDER BY at"):
    print(f"  {at} | {detail}")
print("areas daemon_error rows:")
for at, detail in con.execute(
        "SELECT datetime(at, 'unixepoch'), detail FROM daemon_events "
        "WHERE kind='daemon_error' AND detail LIKE '%areas%' "
        "ORDER BY at"):
    print(f"  {at} | {detail}")
print("daemon_error count:",
      con.execute("SELECT COUNT(*) FROM daemon_events "
                  "WHERE kind='daemon_error'").fetchone()[0])
print("decisions:",
      con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0])
con.close()
