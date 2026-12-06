#!/usr/bin/env python3
"""Zero-provider-traffic evidence for hal-decider-bridge."""
import re
import sqlite3
from pathlib import Path

pid = int(Path("/tmp/hal-decider-daemon.pid").read_text().strip())
print("daemon pid:", pid)
env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
for line in env:
    s = line.decode("utf-8", "replace")
    if re.search(r"HOME|FREE|TOKEN|JWT|API_KEY", s, re.I):
        print("env:", s)
print("nohome contents:",
      [p.name for p in Path("/tmp/hal-nohome").iterdir()])
log = Path("/tmp/hal-decider-daemon.log").read_text(errors="replace")
hits = [ln for ln in log.splitlines()
        if re.search(r"freeinference|free-pi|freepi|deepseek|"
                     r"api_key|jwt|chat_once", ln, re.I)]
print("provider markers in daemon log:", len(hits))
for ln in hits[:5]:
    print("  ", ln[:200])
con = sqlite3.connect(
    "file:/home/mikey/urist/scratch/hal-decider-bridge/state/"
    "journal.db?mode=ro", uri=True)
print("model_failure details:")
for (detail,) in con.execute(
        "SELECT DISTINCT detail FROM daemon_events "
        "WHERE kind = 'model_failure'"):
    print(" -", str(detail)[:120])
print("hal tick count:",
      con.execute("SELECT COUNT(*) FROM decisions "
                  "WHERE decider = 'hal'").fetchone()[0])
print("ticks by decider/fallback:")
for r in con.execute(
        "SELECT tick, decider, fallback_reason, COUNT(*) "
        "FROM decisions GROUP BY tick, decider, fallback_reason "
        "ORDER BY tick"):
    print(" ", r[0], r[1], r[2], r[3])
