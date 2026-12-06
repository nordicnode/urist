#!/usr/bin/env python3
"""Labor census on the pristine scratch fort for
rule-1e2-per-kind-able-check.

For every mapped kind in WORKSHOP_CONSTRUCTION_LABORS, lists
the sane citizens holding one of its labors — the cast the
verify script picks its two-kind pair from (two kinds whose
holders are disjoint, so the cross-holder case is real).
Also prints every citizen's id, name, job and labors, and
the workshop-site pool from the scratch daemon. Writes
census.json next to this script.

Usage (on Mikey's machine, from the worktree, scratch DF up):
  /home/mikey/urist/.venv/bin/python \
    proof/rule-1e2-per-kind-able-check/census.py
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import observe  # noqa: E402
from dfagent_harness.actions import WORKSHOP_CONSTRUCTION_LABORS  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402
from dfagent_harness.planner import _is_mood_insane, state_summary  # noqa: E402

RPC_PORT = 5007
DAEMON = "http://127.0.0.1:8792"
STATE_DIR = Path(
    "/home/mikey/urist/scratch/rule-1e2-per-kind-able-check/state")
OUT = HERE / "census.json"


def main() -> int:
    token = (STATE_DIR / "token").read_text().strip()
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
    client.run_lua("dfh_print('hi')")
    state = observe.collect(client, timeout=120.0)
    s = state_summary(state)
    citizens = s["citizen_list"]
    print(f"citizens={len(citizens)} tick={s.get('tick')} "
          f"paused={s.get('paused')}")
    holders: dict[str, list] = {}
    for kind, labors in sorted(WORKSHOP_CONSTRUCTION_LABORS.items()):
        hs = []
        for c in citizens:
            if _is_mood_insane(c):
                continue
            has = [lab for lab in labors
                   if lab in (c.get("labors") or [])]
            if has:
                job = c.get("job")
                hs.append({"id": c.get("id"), "name": c.get("name"),
                           "labors": has,
                           "job": job.get("type")
                           if isinstance(job, dict) else None})
        holders[kind] = hs
        print(f"{kind}: {labors} -> {len(hs)} sane holders: "
              + ", ".join(f"{h['name']} #{h['id']} {h['labors']} "
                          f"job={h['job']}" for h in hs))
    req = urllib.request.Request(
        DAEMON + "/v1/sites?kind=workshop",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=120.0) as resp:
        sites = json.loads(resp.read())
    slist = sites.get("sites") or []
    print(f"workshop sites: {len(slist)}")
    for st in slist[:20]:
        print("  site:", st.get("pos"), st.get("score"))
    doc = {"citizens": len(citizens), "tick": s.get("tick"),
           "holders": holders,
           "sites": slist,
           "cast": [{"id": c.get("id"), "name": c.get("name"),
                     "job": (c.get("job") or {}).get("type")
                     if isinstance(c.get("job"), dict) else None,
                     "mood": c.get("mood"),
                     "labors": sorted(c.get("labors") or [])}
                    for c in citizens]}
    OUT.write_text(json.dumps(doc, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
