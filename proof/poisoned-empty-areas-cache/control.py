"""POST a daemon control action (pause/resume).

Usage: control.py <http-port> <state-dir> <pause|resume>
Prints the response. Used to resume the loop without the
automatic re-pause of tick_check.py, so a snapshot can be
fetched WHILE RUNNING — the loop-paused dig-site refresh does
not run then, and the snapshot's Dig section reads the tick's
own _dig_site, not a route derivation.
"""
import json
import sys
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
action = sys.argv[3]
token = open(f"{state_dir}/token").read().strip()
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/control/daemon/{action}",
    method="POST", data=b"",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=60) as resp:
    print(f"{action} -> {resp.status} {resp.read().decode()[:200]}")
