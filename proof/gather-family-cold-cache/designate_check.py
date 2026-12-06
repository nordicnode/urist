"""Bonus end-to-end check: designate_gather the AFTER snapshot's box
via the daemon HTTP API, then re-fetch the snapshot to show the
family refreshes (per-fetch derivation: the box moves, the count
drops once the shrubs are marked/jobbed).

Usage: designate_check.py <http-port> <state-dir> <snap-out-json>
Box/count are read from proof/gather-family-cold-cache/snap_after.json.
"""
import json
import re
import sys
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
out_path = sys.argv[3]
token = open(f"{state_dir}/token").read().strip()
snap = json.load(open(
    "/home/mikey/urist-worktrees/gather-family-cold-cache/"
    "proof/gather-family-cold-cache/snap_after.json"))
m = re.search(r"Gather: gather plants at \[([0-9, ]+)\]",
              snap.get("text", ""))
assert m, "no Gather line in snap_after.json"
box = [int(v) for v in m.group(1).split(",")]
print(f"box from AFTER snapshot: {box}")

req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/actions/designate_gather",
    data=json.dumps({"box": box}).encode(),
    headers={"Authorization": f"Bearer {token}",
             "Content-Type": "application/json"},
    method="POST")
with urllib.request.urlopen(req, timeout=120) as resp:
    result = json.loads(resp.read())
print("designate_gather result:")
print(json.dumps(result, indent=2)[:2000])

# Re-fetch: the family should still render, with a new box/count.
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/snapshot",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=180) as resp:
    snap2 = json.loads(resp.read())
for line in snap2.get("text", "").splitlines():
    if re.match(r"\s*Gather\s*:", line):
        print(f"GATHER LINE after designate: {line}")
    if "gather" in line.lower() and "Affordances" in line:
        print(f"affordances header: {line}")
sec = (snap2.get("sections") or {}).get("affordances", "")
for line in sec.splitlines():
    if "gather" in line.lower():
        print(f"GATHER FAMILY LINE after designate: {line}")
with open(out_path, "w") as f:
    json.dump(snap2, f)
print(f"saved {out_path}")
