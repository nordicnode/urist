"""GET /v1/sites for workshop 3x3 from the scratch daemon.

Usage: sites_check.py <http-port> <state-dir> <out-json>
Prints the site count and the reason when empty. Exercises
Daemon.get_placement's on-demand areas warm directly (the
same warm the tick path uses), without resuming the loop.
"""
import json
import sys
import time
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
out_path = sys.argv[3]
token = open(f"{state_dir}/token").read().strip()
t0 = time.monotonic()
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/sites?kind=workshop&w=3&h=3",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=300) as resp:
    out = json.loads(resp.read())
elapsed = time.monotonic() - t0
sites = out.get("sites") or []
print(f"sites={len(sites)} reason={out.get('reason')!r} "
      f"fetch_seconds={elapsed:.1f}")
for s in sites[:3]:
    print(f"  site: {s}")
with open(out_path, "w") as f:
    json.dump(out, f)
print(f"saved {out_path}")
