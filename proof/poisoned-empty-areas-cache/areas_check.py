"""GET /v1/areas from the scratch daemon and report the count.

Usage: areas_check.py <http-port> <state-dir> <out-json>
Prints the areas count, surface_z, fort_loaded stamp and the
fetch time. The fetch time discriminates cached (fast, ~1 s)
from a re-scan (~19 s). Saves the full areas JSON to <out-json>.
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
    f"http://127.0.0.1:{port}/v1/areas",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=180) as resp:
    areas = json.loads(resp.read())
elapsed = time.monotonic() - t0
listed = areas.get("areas") or []
print(f"areas={len(listed)} surface_z={areas.get('surface_z')} "
      f"fort_loaded={areas.get('fort_loaded')} "
      f"fort_centre={areas.get('fort_centre')} "
      f"fetch_seconds={elapsed:.1f}")
print("area kinds:", sorted({a.get("kind") for a in listed}))
with open(out_path, "w") as f:
    json.dump(areas, f)
print(f"saved {out_path}")
