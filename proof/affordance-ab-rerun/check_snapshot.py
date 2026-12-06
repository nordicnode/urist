"""Fetch /v1/snapshot from a scratch daemon and report the Affordances section.

Usage: check_snapshot.py <http-port> <state-dir> [out-json]
Reads the bearer token from <state-dir>/token. The route serves the
cached tick snapshot, or falls through to a fresh collect (~30-40 s)
when no tick has completed yet, so the timeout is 180 s.
Prints whether the Affordances section is present and, when it is,
the farm line. Optionally saves the full snapshot JSON.
"""
import json, sys, urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
out_path = sys.argv[3] if len(sys.argv) > 3 else None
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
    for line in sections["affordances"].splitlines():
        if "farm" in line.lower():
            print(f"FARM LINE: {line}")
else:
    print("--- no affordances section ---")
if out_path:
    with open(out_path, "w") as f:
        json.dump(snap, f)
    print(f"saved {out_path}")
