#!/usr/bin/env python3
"""Fixed-API proof: build fresh Chain, designate_jail (both bits
via harness), jail_inventory, mandate sentence jailed in it."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from probe_dungeon import (  # noqa: E402
    DFHackClient, actions, log, mandate_cycle)
from dfagent_harness import justice, observe  # noqa: E402

c = DFHackClient("127.0.0.1", 5074, timeout=300.0)
actions.set_paused(c, True)
result = {}
chain = actions.build_furniture(c, "Chain", (97, 104, 175),
                                build_timeout=900)
result["build_chain"] = {"ok": chain.ok, "reason": chain.reason}
log(f"chain {chain.ok} {chain.reason}")
actions.set_paused(c, True)
st = observe.collect(c, sections=("buildings", "units"),
                     timeout=120.0)
bids = [b["id"] for b in st["buildings"]["list"]
        if b.get("type") == "Chain"
        and b.get("center") == [97, 104, 175]]
assert len(bids) == 1, bids
bid = bids[0]
before = [b for b in st["buildings"]["list"] if b["id"] == bid][0]
result["before"] = {k: before.get(k) for k in
                    ("id", "type", "is_room", "justice", "is_metal")}
log(f"before {result['before']}")
r = actions.designate_jail(c, bid)
result["designate"] = {"ok": r.ok, "reason": r.reason,
                       "detail": r.detail}
log(f"designate_jail #{bid}: {r.ok} {r.reason}")
st = observe.collect(c, sections=("buildings", "units", "justice"),
                     timeout=120.0)
after = [b for b in st["buildings"]["list"] if b["id"] == bid][0]
result["after"] = {k: after.get(k) for k in
                   ("id", "type", "is_room", "justice", "is_metal")}
log(f"after {result['after']}")
result["jail_inventory"] = justice.jail_inventory(
    st["buildings"]["list"],
    citizens=st["units"]["citizens"],
    occupied=justice.occupied_from_punishments(
        st["justice"]["punishments"]))
log(f"jail_inventory designated="
    f"{result['jail_inventory']['designated_cells']} "
    f"undesignated={result['jail_inventory']['undesignated']} "
    f"ineligible={result['jail_inventory']['ineligible']} "
    f"free={result['jail_inventory']['free_restraints']} "
    f"missing={result['jail_inventory']['missing']}")
verdict, samples = mandate_cycle(c, "API(fixed designate_jail)")
result["verdict"] = verdict
result["samples"] = samples
result["new_chain_id"] = bid
actions.set_paused(c, True)
Path(sys.argv[1]).write_text(json.dumps(result, indent=2,
                                        default=str))
log(f"API-PROOF {verdict} chain={bid}")
