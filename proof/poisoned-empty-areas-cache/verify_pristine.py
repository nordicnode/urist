"""Verify the pristine 337-04-08 state is loaded on the scratch DF.

Usage: verify_pristine.py <repo-src-dir> [rpc-port]
Polls collect() until the game is on dwarfmode/Default at 337-04-08
(the load screen reads focus=loadgame first — that is not the
loaded state), then prints the verification line and pauses when
the post-load flake left the game running. Does NOT issue load-save.
"""
import sys, time

src_dir = sys.argv[1]
rpc_port = int(sys.argv[2]) if len(sys.argv) > 2 else 5005
sys.path.insert(0, src_dir)
from dfhack_rpc import DFHackClient
from dfagent_harness.observe import collect
from dfagent_harness.actions import set_paused, get_paused

client = DFHackClient("127.0.0.1", rpc_port, timeout=10.0)
state = None
for i in range(60):
    time.sleep(2)
    try:
        state = collect(client)
    except Exception as e:
        print(f"collect attempt {i}: {e}", flush=True)
        continue
    st = state.get("status") or {}
    if st.get("focus") == "dwarfmode/Default" \
            and st.get("date") == "337-04-08":
        break
st = (state or {}).get("status") or {}
pop = st.get("population") or {}
sk = (state or {}).get("stocks") or {}
print(f"VERIFY focus={st.get('focus')} date={st.get('date')} "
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
