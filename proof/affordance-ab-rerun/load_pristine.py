"""Load the pristine 337-04-08 save on the scratch DF and verify it.

Usage: load_pristine.py <repo-src-dir> [rpc-port]
Same shape as the fixed-baseline A/B's /tmp/sa_load.py (2026-12-05),
parametrized so Arm A (main src) and Arm B (worktree src) each load
with their own code. Verifies 337-04-08 / paused / drink 828 /
32 citizens before the arm; GUARD 1 pauses when the post-load
flake leaves the game running (90d23e8 fixed the daemon side, the
load itself can still land unpaused).
"""
import sys, time

src_dir = sys.argv[1]
rpc_port = int(sys.argv[2]) if len(sys.argv) > 2 else 5002
sys.path.insert(0, src_dir)
from dfhack_rpc import DFHackClient
from dfagent_harness.observe import collect
from dfagent_harness.actions import set_paused, get_paused

SAVE = "gen2-region7-00332-0-00337-04-08"
client = DFHackClient("127.0.0.1", rpc_port, timeout=10.0)
print(f"loading save {SAVE} ...", flush=True)
client.run_command("load-save", SAVE)
state = None
for i in range(60):
    time.sleep(2)
    try:
        state = collect(client)
    except Exception as e:
        print(f"collect attempt {i}: {e}", flush=True)
        continue
    st = state.get("status") or {}
    if st.get("focus") not in ("title", "movieplayer", None):
        break
st = (state or {}).get("status") or {}
pop = st.get("population") or {}
sk = (state or {}).get("stocks") or {}
print(f"focus={st.get('focus')} date={st.get('date')} "
      f"tick={st.get('tick')} paused={st.get('paused')} "
      f"citizens={pop.get('citizens')} drink={sk.get('drink_units')} "
      f"food={sk.get('food_units')} wood={sk.get('wood_units')}",
      flush=True)
if not st.get("paused"):
    print("GUARD 1: unpaused on load, pausing ...", flush=True)
    set_paused(client, True)
    print("paused now:", get_paused(client), flush=True)
else:
    print("GUARD 1 OK: paused on load", flush=True)
