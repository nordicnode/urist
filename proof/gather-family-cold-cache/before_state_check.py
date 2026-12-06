"""BEFORE-state checks: journal gather_box_diag count + loop_paused."""
import json
import sqlite3
import urllib.request

STATE = "/home/mikey/.config/df-agent-harness-scratch-gfcc"
con = sqlite3.connect(f"file:{STATE}/journal.db?mode=ro", uri=True,
                      timeout=5.0)
print("daemon_events:",
      con.execute("SELECT COUNT(*) FROM daemon_events").fetchone()[0])
print("gather_box_diag:",
      con.execute("SELECT COUNT(*) FROM daemon_events "
                  "WHERE kind='gather_box_diag'").fetchone()[0])
print("decisions:",
      con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0])
for r in con.execute(
        "SELECT kind, detail FROM daemon_events "
        "WHERE kind LIKE '%loop%' OR kind LIKE '%daemon%'").fetchall():
    print(" ", r)
con.close()

token = open(f"{STATE}/token").read().strip()
req = urllib.request.Request(
    "http://127.0.0.1:8776/v1/control/daemon",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=30) as resp:
    body = json.loads(resp.read())
print("control daemon loop_paused:", body.get("loop_paused"))
print("control daemon keys:", sorted(body.keys()))
