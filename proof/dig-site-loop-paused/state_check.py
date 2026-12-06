"""State checks: journal counts + loop_paused.

No dig-site diag journal rows exist (_derive_dig_site journals
nothing — unlike _derive_gather_box's gather_box_diag), so the
evidence for "no derivation ran" in BEFORE is the snapshot's
fail-closed Dig line itself, plus loop_paused confirming the
tick path could not have warmed the cache.
"""
import json
import sqlite3
import urllib.request

STATE = "/home/mikey/.config/df-agent-harness-scratch-dslp"
con = sqlite3.connect(f"file:{STATE}/journal.db?mode=ro", uri=True,
                      timeout=5.0)
print("daemon_events:",
      con.execute("SELECT COUNT(*) FROM daemon_events").fetchone()[0])
print("decisions:",
      con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0])
con.close()

token = open(f"{STATE}/token").read().strip()
req = urllib.request.Request(
    "http://127.0.0.1:8777/v1/control/daemon",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=30) as resp:
    body = json.loads(resp.read())
print("control daemon loop_paused:", body.get("loop_paused"))
