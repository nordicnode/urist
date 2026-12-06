"""Fetch /v1/snapshot from the scratch daemon and report it.

Usage: snap_check.py <http-port> <state-dir> <out-json>
Prints tick/date/fresh, the Areas (N) line, whether the Dig
section and Dig line are present, the Dig section text, and
whether the placement/sites sections carry sites. Saves the
full snapshot JSON to <out-json>. Times the fetch: a first
AFTER fetch pays the one ~19 s re-scan; later fetches are fast.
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
    f"http://127.0.0.1:{port}/v1/snapshot",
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
print(f"sections: {sorted(sections.keys())}")
print(f"dig in sections: {'dig' in sections}")
if "dig" in sections:
    print("--- dig section ---")
    print(sections["dig"])
    print("--- end dig ---")
found = False
for line in text.splitlines():
    if re.match(r"\s*Dig\s*:", line) or re.match(
            r"\s*Dig \(deep\):", line):
        print(f"DIG LINE (text): {line}")
        found = True
print(f"Dig line in text: {found}")
place = sections.get("placement") or {}
print(f"placement section: {str(place)[:400]}")
with open(out_path, "w") as f:
    json.dump(snap, f)
print(f"saved {out_path}")
