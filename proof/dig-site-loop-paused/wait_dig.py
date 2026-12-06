"""Freshness wait, part 2 (follows designate_check.py, which
designated the derived deep stair and found it undug after
10 min): re-fetch while still paused (designation alone must not
move the stage), unpause the game, poll the stair tile class up
to 30 min, re-pause, re-fetch. The game runs ~2.5 ticks/s on
this box, so 10 min was only ~1471 ticks and the 3 miners were
asleep/eating; the CarveDownwardStaircase job (id 13284) is
queued at the right tile (92,93,64).

Usage: wait_dig.py <http-port> <state-dir> <rpc-port>
Saves the still-paused fetch to snap_fresh_designated.json and
the post-dig fetch to snap_fresh.json. Exits 2 if the stair is
still undug after 30 min (inconclusive, not a failure of the
fix — the derivation re-runs per fetch regardless).
"""
import json
import sys
import time
import urllib.request

port = int(sys.argv[1])
state_dir = sys.argv[2]
rpc_port = int(sys.argv[3])
sys.path.insert(0, "/home/mikey/urist-worktrees/dig-site-loop-paused/src")
from dfhack_rpc import DFHackClient
from dfagent_harness import digging
from dfagent_harness.actions import set_paused, get_paused

SX, SY, SZ = 92, 93, 64
PROOF = "/home/mikey/urist-worktrees/dig-site-loop-paused/proof/dig-site-loop-paused"
token = open(f"{state_dir}/token").read().strip()


def fetch(out_path):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/snapshot",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        snap = json.loads(resp.read())
    print(f"tick={snap.get('tick')} date={snap.get('date')}", flush=True)
    print("Dig section:")
    print(snap.get("sections", {}).get("dig", ""), flush=True)
    with open(out_path, "w") as f:
        json.dump(snap, f)
    print(f"saved {out_path}", flush=True)
    return snap


print("== still-paused fetch after designate ==", flush=True)
fetch(f"{PROOF}/snap_fresh_designated.json")

client = DFHackClient("127.0.0.1", rpc_port, timeout=10.0)
set_paused(client, False)
print(f"game unpaused: paused={get_paused(client)}", flush=True)
dug = False
deadline = time.time() + 1800
while time.time() < deadline:
    try:
        cls = digging.column_classes_at(client, SX, SY, [SZ]).get(SZ)
    except Exception as exc:  # noqa: BLE001 - retry
        print(f"column read failed: {exc}", flush=True)
        cls = None
    print(f"stair class at ({SX},{SY},{SZ}): {cls}", flush=True)
    if cls == "passage":
        dug = True
        break
    time.sleep(30)
set_paused(client, True)
print(f"game re-paused: paused={get_paused(client)} dug={dug}",
      flush=True)
if not dug:
    print("FRESHNESS WAIT INCONCLUSIVE: stair not dug in 30 min",
          flush=True)
    sys.exit(2)

print("== fetch after the stair was dug ==", flush=True)
fetch(f"{PROOF}/snap_fresh.json")
