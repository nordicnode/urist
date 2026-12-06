"""Fetch /v1/snapshot?fresh=1 from the scratch daemon.

Usage: fresh_check.py <http-port> <state-dir> <out-json>
Forces the fresh-collect assembly path (the route's dig-site
refresh block only runs here — the default fetch serves the
tick's recorded snapshot). Prints tick/date/fresh, the Areas
line, the Dig section, and the fetch time. Saves the JSON.
"""
import json
import re
import sys
import time
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
out_path = sys.argv[3]
token = open(f"{state_dir}/token").read().strip()
t0 = time.monotonic()
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/snapshot?fresh=1",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=300) as resp:
    snap = json.loads(resp.read())
elapsed = time.monotonic() - t0
text = snap.get("text", "")
sections = snap.get("sections", {})
print(f"tick={snap.get('tick')} date={snap.get('date')} "
      f"fresh={snap.get('fresh')} fetch_seconds={elapsed:.1f}")
m = re.search(r"Areas \((\d+)\)", text)
print(f"Areas line: {m.group(0) if m else 'ABSENT'}")
print(f"dig in sections: {'dig' in sections}")
if "dig" in sections:
    print("--- dig section ---")
    print(sections["dig"])
    print("--- end dig ---")
place = sections.get("placement") or {}
print(f"placement section: {str(place)[:400]}")
with open(out_path, "w") as f:
    json.dump(snap, f)
print(f"saved {out_path}")
