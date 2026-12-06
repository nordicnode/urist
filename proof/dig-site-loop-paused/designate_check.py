"""Freshness check: designate the AFTER snapshot's derived dig
site via the daemon HTTP API (designate_dig with no box — the
route maps the daemon's _dig_site, the same site the snapshot
rendered), let a miner dig the down-stair with the game unpaused,
re-pause, re-fetch the snapshot: the derivation must re-run from
the live tile classes, so the Dig section must advance from its
AFTER stage (a designated-but-undug stair still reads "floor",
so designation alone cannot move it — only a real dig can).

Usage: designate_check.py <http-port> <state-dir> <rpc-port>
       <snap-out-json>
The stair tile comes from the designate_dig response box (the
AFTER snapshot's deep rendering names only "(92,93)", no z).
Polls the stair tile class up to 10 min; a dug stair reads
"passage".
No dig-now, no keystrokes: the designation goes through the
gated route, the digging is done by the game itself.
"""
import json
import sys
import time
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
rpc_port = int(sys.argv[3])
out_path = sys.argv[4]
sys.path.insert(0, "/home/mikey/urist-worktrees/dig-site-loop-paused/src")
from dfhack_rpc import DFHackClient
from dfagent_harness import digging
from dfagent_harness.actions import set_paused, get_paused

token = open(f"{state_dir}/token").read().strip()

req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/actions/designate_dig",
    data=json.dumps({}).encode(),
    headers={"Authorization": f"Bearer {token}",
             "Content-Type": "application/json"},
    method="POST")
with urllib.request.urlopen(req, timeout=120) as resp:
    result = json.loads(resp.read())
print("designate_dig result:")
print(json.dumps(result, indent=2)[:2000], flush=True)
assert result.get("ok"), f"designate_dig failed: {result}"


def _find_box(obj):
    if isinstance(obj, dict):
        for key in ("box", "designation", "designated"):
            val = obj.get(key)
            if (isinstance(val, (list, tuple)) and len(val) == 6
                    and all(isinstance(v, int) for v in val)):
                return list(val)
        for val in obj.values():
            found = _find_box(val)
            if found is not None:
                return found
    return None


box = _find_box(result)
assert box, f"no box in designate_dig result: {result}"
sx, sy, sz = box[0], box[1], box[2]
print(f"stair tile from designation box: ({sx},{sy},{sz})", flush=True)

# Re-fetch while still paused: designation alone must NOT move
# the stage (tile still reads "floor").
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/snapshot",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=180) as resp:
    snap2 = json.loads(resp.read())
print("Dig section after designate, still paused:")
print(snap2.get("sections", {}).get("dig", ""), flush=True)

# Unpause the game (daemon loop stays paused — no ticks run) and
# wait for a miner to dig the stair.
client = DFHackClient("127.0.0.1", rpc_port, timeout=10.0)
set_paused(client, False)
print(f"game unpaused: paused={get_paused(client)}", flush=True)
dug = False
deadline = time.time() + 600
while time.time() < deadline:
    try:
        cls = digging.column_classes_at(client, sx, sy, [sz]).get(sz)
    except Exception as exc:  # noqa: BLE001 - retry
        print(f"column read failed: {exc}", flush=True)
        cls = None
    print(f"stair class at ({sx},{sy},{sz}): {cls}", flush=True)
    if cls == "passage":
        dug = True
        break
    time.sleep(10)
set_paused(client, True)
print(f"game re-paused: paused={get_paused(client)} dug={dug}",
      flush=True)
if not dug:
    print("FRESHNESS CHECK INCONCLUSIVE: stair not dug in 10 min",
          flush=True)
    sys.exit(2)

# Re-fetch: the derivation must now report the advanced stage.
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/snapshot",
    headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(req, timeout=180) as resp:
    snap3 = json.loads(resp.read())
print("Dig section after the stair was dug:")
print(snap3.get("sections", {}).get("dig", ""), flush=True)
with open(out_path, "w") as f:
    json.dump(snap3, f)
print(f"saved {out_path}")
