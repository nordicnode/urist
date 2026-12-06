"""Fetch /v1/snapshot from the scratch daemon and report the gather
family + Gather line. Adapted from proof/affordance-ab-rerun/
check_snapshot.py (same route, same bearer-token read), plus the
gather verdict this track needs.

Usage: snap_check.py <http-port> <state-dir> <out-json>
Prints tick/date/fresh, whether the Affordances section is present,
the gather line(s) in it, and the Gather line in the snapshot text.
Saves the full snapshot JSON to <out-json>.
"""
import json
import re
import sys
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
out_path = sys.argv[3]
token = open(f"{state_dir}/token").read().strip()
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/snapshot",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=180) as resp:
    snap = json.loads(resp.read())
text = snap.get("text", "")
sections = snap.get("sections", {})
print(f"tick={snap.get('tick')} date={snap.get('date')} "
      f"fresh={snap.get('fresh')}")
print(f"affordances in sections: {'affordances' in sections}")
print(f"'Affordances' in text: {'Affordances' in text}")
if "affordances" in sections:
    print("--- affordances section ---")
    print(sections["affordances"])
    print("--- end affordances ---")
    for line in sections["affordances"].splitlines():
        if "gather" in line.lower():
            print(f"GATHER FAMILY LINE: {line}")
else:
    print("--- no affordances section ---")
found = False
for line in text.splitlines():
    if re.match(r"\s*Gather\s*:", line):
        print(f"GATHER LINE (text): {line}")
        found = True
print(f"Gather line in text: {found}")
with open(out_path, "w") as f:
    json.dump(snap, f)
print(f"saved {out_path}")
