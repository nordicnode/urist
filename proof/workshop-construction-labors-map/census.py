#!/usr/bin/env python3
"""Census of the pristine scratch fort for workshop-construction-labors-map.

Full collect over direct RPC (5002): sane holders per candidate labor,
stocks (stone/wood/blocks/barrels/buckets), citizens count, mood split.
Also pulls /v1/sites?kind=workshop from the scratch daemon (8787) for
the free-site pool. Saves state-baseline.json next to this script.

Usage (on Mikey's machine):
  /home/mikey/urist/.venv/bin/python \\
    proof/workshop-construction-labors-map/census.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parent.parent
sys.path.insert(0, str(WORKTREE / "src"))

from dfagent_harness import observe  # noqa: E402
from dfagent_harness.observe import DFHackClient  # noqa: E402

RPC_PORT = 5002
BASE = "http://127.0.0.1:8787"
STATE_DIR = Path(
    "/home/mikey/urist/scratch/workshop-construction-labors-map/state")
CANDIDATES = {
    "carpenter": ("CARPENTER",),
    "mason": ("MASON",),
    "still": ("BREWER",),
    "kitchen": ("COOK",),
    "craftsdwarf": ("WOOD_CRAFT", "STONE_CRAFT", "BONE_CARVE",
                    "GLASSMAKER"),
    "jeweler": ("CUT_GEM", "ENCRUST_GEM"),
    "magmaforge": ("FORGE_WEAPON", "FORGE_ARMOR", "FORGE_FURNITURE",
                   "METAL_CRAFT"),
    "loom": ("WEAVER",),
    "farmers": ("PROCESS_PLANT", "MILLER"),
    "ashery": ("POTASH_MAKING",),
    "butcher": ("BUTCHER",),
    "tanner": ("TANNER",),
    "bowyer": ("BOWYER",),
    "mechanic": ("MECHANIC",),
    "leatherworks": ("LEATHER",),
    "dyer": ("DYER",),
}


def main() -> int:
    token = (STATE_DIR / "token").read_text().strip()
    client = DFHackClient(port=RPC_PORT, timeout=60.0)
    for attempt in range(6):
        try:
            client.run_lua("dfh_print('hi')")
            break
        except Exception as exc:
            print(f'RPC handshake attempt {attempt + 1} failed: {exc}', flush=True)
            try:
                client.close()
            except Exception:
                pass
            client = DFHackClient(port=RPC_PORT, timeout=60.0)
            time.sleep(10)
    else:
        raise SystemExit('RPC never answered')
    state = observe.collect(client, timeout=120.0)
    (HERE / "state-baseline.json").write_text(
        json.dumps(state, indent=2) + "\n")
    citizens = (state.get("units") or {}).get("citizens") or []
    # Sane = the fail-fast gate's exact rule: mood in (5, 6, 7) is
    # insane (VG-14); mood -1 is no mood, mood 8 is 'Baby'.
    sane = [c for c in citizens
            if isinstance(c, dict)
            and c.get("mood") not in (5, 6, 7)]
    print(f"citizens={len(citizens)} sane={len(sane)} "
          f"insane={[c.get('name') for c in citizens if isinstance(c, dict) and c.get('mood')]}")
    for kind, labors in CANDIDATES.items():
        holders = []
        for c in sane:
            has = [lab for lab in labors
                   if lab in (c.get("labors") or [])]
            if has:
                holders.append((c.get("name"), c.get("id"), tuple(has)))
        print(f"{kind}: {labors} -> {len(holders)} sane holders: {holders}")
    stocks = state.get("stocks") or {}
    print("stocks: " + json.dumps({
        k: stocks.get(k) for k in (
            "stone_units", "wood_units", "drink_units", "food_units",
            "blocks_units", "barrels_empty", "buckets_empty",
            "mechanisms_units", "quern_units", "millstone_units")
    }, default=str))
    req = urllib.request.Request(
        BASE + "/v1/sites?kind=workshop",
        headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=120.0) as resp:
        sites = json.loads(resp.read())
    slist = sites.get("sites") or []
    print(f"workshop sites: {len(slist)}")
    for s in slist[:40]:
        print("  site:", s.get("pos"), s.get("score"))
    (HERE / "sites-baseline.json").write_text(
        json.dumps(slist, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
