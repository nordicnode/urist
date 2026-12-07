#!/usr/bin/env python3
"""probe_fort.py — one-shot live read of the clean-base scratch fort.

Connects to the already-running scratch DF (RPC 5010, paused) and
prints buildings, stocks, citizens/labors, and a still site from
the harness's own placement search. Read-only except the collect.
"""

import json
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))
sys.path.insert(0, str(WORKTREE / "scripts"))

from dfagent_harness import observe  # noqa: E402
from dfhack_rpc import DFHackClient  # noqa: E402

client = DFHackClient("127.0.0.1", 5010, timeout=30.0)
client.connect()
state = observe.collect(
    client, sections=("status", "jobs", "units", "buildings", "stocks")
)
st = state.get("status") or {}
print(
    f"tick={st.get('year_tick')} date={st.get('date')} "
    f"paused={st.get('paused')} citizens="
    f"{(st.get('population') or {}).get('citizens')}"
)
print("BUILDINGS:")
for b in (state.get("buildings") or {}).get("list") or []:
    print(
        f"  id={b.get('id')} subtype={b.get('subtype')} "
        f"rect=({b.get('x1')},{b.get('y1')},{b.get('x2')},"
        f"{b.get('y2')},z{b.get('z')}) stage={b.get('stage')}"
    )
print("STOCKS:")
for k, v in (state.get("stocks") or {}).items():
    print(f"  {k}={v}")
print("CITIZENS:")
for c in (state.get("units") or {}).get("citizens") or []:
    print(
        f"  id={c.get('id')} name={c.get('name')} "
        f"idle={c.get('idle')} job={c.get('job')} "
        f"labors={c.get('labors')} pos={c.get('pos')}"
    )
print("JOBS:")
for j in (state.get("jobs") or {}).get("list") or []:
    print(
        f"  id={j.get('id')} type={j.get('type')} "
        f"reaction={j.get('reaction')} worker={j.get('worker')} "
        f"pos={j.get('pos')} suspend={j.get('suspend')}"
    )

# Still site via the harness's own placement search, centred on
# the existing buildings' centroid.
from dfagent_harness import placement  # noqa: E402

blds = (state.get("buildings") or {}).get("list") or []
cits = (state.get("units") or {}).get("citizens") or []
if blds and cits:
    cx = sum((b.get("x1") + b.get("x2")) // 2 for b in blds) // len(blds)
    cy = sum((b.get("y1") + b.get("y2")) // 2 for b in blds) // len(blds)
    cz = blds[0].get("z")
    from_pos = tuple(cits[0].get("pos"))
    print(f"centre=({cx},{cy}) z={cz} from={from_pos}")
    try:
        found = placement.find_sites(
            client, "workshop", 3, 3, (cx, cy), cz, from_pos, limit=3, search_radius=20
        )
        print("SITES:", json.dumps(found, default=str)[:1500])
    except Exception as exc:  # noqa: BLE001 - probe only
        print(f"find_sites failed: {exc!r}")
