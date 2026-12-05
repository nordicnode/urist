"""Thread reachability from the loom (clothing-weave-reachability).

Stocks counts every THREAD item in the fort, including thread in
the caverns the weaver cannot walk to — the clothing-chain
finding (2,345 thread, all at z=27-43, zero at the fort level)
while the snapshot said "chain clear". This module measures what
stocks cannot: how much of that thread is actually reachable
from the loom, via ``probe_thread_reach.lua`` (one item pass +
up to 4 ``canWalkBetween`` samples per z-level; 0.45 s live on
Udibendok for 14 levels, so it runs every planner tick, not on a
slow cadence).

Semantics (deliberate, see the Lua header): a z-level counts
as reachable when ANY sample is reachable, so ``reachable_units``
is the sum of units on reachable levels. The overcount direction
(a level with mixed pockets counts all its units) cannot fake
weaveability — the weaver takes a thread from the reachable
pocket. The undercount direction (a level whose sampled items
all sit on tree tiles) reads pessimistic: the chain line names
the strand and the planner may dig unnecessarily, but it never
claims a weave is possible when it is not.

``measure_thread_reach`` never raises: a failed probe returns
None and the callers render "unknown", never a guessed count.
"""
from __future__ import annotations

from typing import Any, Optional

from .observe import DFHackClient


def loom_position(state: dict[str, Any]) -> Optional[tuple[int, int, int]]:
    """The first Loom workshop's centre (x, y, z), or None.

    The probe walks from where the weaver works; with no loom
    there is nothing to measure from (the loom-build rule, not
    this probe, is the next step then).
    """
    buildings = state.get("buildings")
    entries = buildings.get("list") if isinstance(buildings, dict) else None
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") != "Workshop":
            continue
        if entry.get("subtype") != "Loom":
            continue
        centre = entry.get("center")
        if (isinstance(centre, list) and len(centre) >= 3
                and all(isinstance(v, int) and not isinstance(v, bool)
                        for v in centre[:3])):
            return (centre[0], centre[1], centre[2])
    return None


def measure_thread_reach(
        client: DFHackClient, loom: tuple[int, int, int]
) -> Optional[dict[str, Any]]:
    """Run the reach probe from ``loom``; None when it fails.

    Returns the probe result dict (``reachable_units``,
    ``total_units``, ``levels`` — each ``{z, units, tested,
    reachable}``) on success, None on any failure. Never raises.
    """
    try:
        from .actions import _run_helper
        out = _run_helper(client, "probe_thread_reach.lua",
                          {"lx": loom[0], "ly": loom[1], "lz": loom[2]},
                          timeout=60)
    except Exception:  # noqa: BLE001 - probe failure is "unknown"
        return None
    if not isinstance(out, dict) or not out.get("ok"):
        return None
    if not isinstance(out.get("reachable_units"), int):
        return None
    return out
