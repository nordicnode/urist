"""Fetch /v1/snapshot from the scratch daemon and report the Dig
section + Dig line.

Usage: snap_check.py <http-port> <state-dir> <out-json>
Prints tick/date/fresh, whether the Dig section is present, the
Dig section text, and the Dig line in the snapshot text. Saves the
full snapshot JSON to <out-json>.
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
print(f"dig in sections: {'dig' in sections}")
if "dig" in sections:
    print("--- dig section ---")
    print(sections["dig"])
    print("--- end dig ---")
else:
    print("--- no dig section ---")
found = False
for line in text.splitlines():
    if re.match(r"\s*Dig\s*:", line):
        print(f"DIG LINE (text): {line}")
        found = True
print(f"Dig line in text: {found}")
with open(out_path, "w") as f:
    json.dump(snap, f)
print(f"saved {out_path}")
