"""Textile reachability from the fort (RR3-1).

Stocks counts every usable THREAD/CLOTH item in the fort,
including cavern webs no dwarf can walk to — the live census
(thread headline 1164u, all cavern webs z2-42) while the
snapshot read as weaveable stock, and the earlier
clothing-chain finding (2,345 thread at z=27-43, zero at the
fort level) while the snapshot said "chain clear". The weave
rule was gated on this probe; every other consumer (snapshot
gloss, attention, hospital, moods, trading, materials
preconditions, affordances, suspended-job diagnosis) still
read the headline. This module is the one place that turns
the probe into stock semantics: **usable thread/cloth is
reachable thread/cloth when the probe has run**; unknown
reach falls back to the headline (transient — the probe runs
every planner tick), never to a guessed zero.

The probe (``probe_thread_reach.lua``) walks from an anchor:
the loom when one stands (where the weaver works), else the
clothier's, else any fort building, else a citizen — so the
reach is known even before a loom exists and the loom-build
rule cannot fire for cavern thread. Its population matches
stocks.lua (IN_PLAY, usable, not trader/wagon-held), so its
totals agree with the headlines and
``headline - reachable`` is exactly the unreachable stock
the snapshot names separately.

Semantics (deliberate, see the Lua header): a z-level counts
as reachable when ANY sample is reachable, so
``reachable_units`` is the sum of units on reachable levels.
The overcount direction (a level with mixed pockets counts
all its units) cannot fake weaveability — the weaver takes a
thread from the reachable pocket. The undercount direction
(a level whose sampled items all sit on tree tiles) reads
pessimistic: the chain line names the strand and the planner
may dig unnecessarily, but it never claims a weave is
possible when it is not.

``measure_thread_reach`` never raises: a failed probe returns
None and the callers render "unknown", never a guessed count.
"""
from __future__ import annotations

from typing import Any, Optional

from .observe import DFHackClient

#: Stocks headline key -> (reachable units key, known key).
REACH_KEYS: dict[str, tuple[str, str]] = {
    "thread_units": ("thread_reachable_units",
                     "thread_reachable_known"),
    "cloth_units": ("cloth_reachable_units",
                    "cloth_reachable_known"),
}


def _pos3(value: Any) -> Optional[tuple[int, int, int]]:
    if (isinstance(value, (list, tuple)) and len(value) >= 3
            and all(isinstance(v, int) and not isinstance(v, bool)
                    for v in value[:3])):
        return (value[0], value[1], value[2])
    return None


def _building_centres(
        state: dict[str, Any]) -> list[tuple[Any, Any,
                                              tuple[int, int, int]]]:
    buildings = state.get("buildings")
    entries = buildings.get("list") if isinstance(buildings, dict) \
        else None
    out = []
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            centre = _pos3(entry.get("center"))
            if centre is not None:
                out.append((entry.get("type"),
                            entry.get("subtype"), centre))
    return out


def loom_position(state: dict[str, Any]) -> Optional[tuple[int, int, int]]:
    """The first Loom workshop's centre (x, y, z), or None."""
    for btype, subtype, centre in _building_centres(state):
        if btype == "Workshop" and subtype == "Loom":
            return centre
    return None


def anchor_position(
        state: dict[str, Any]) -> Optional[tuple[int, int, int]]:
    """Where the reach probe walks from, or None.

    Loom first (the weaver's workplace), then the clothier's,
    then any non-farm-plot building centre, then a citizen's
    position. The pre-loom anchors are what make the reach
    known before a loom stands (RR3-1): without them the
    loom-build rule and the snapshot had only the headline,
    cavern webs included.
    """
    centres = _building_centres(state)
    for want in ("Loom", "Clothiers"):
        for btype, subtype, centre in centres:
            if btype == "Workshop" and subtype == want:
                return centre
    for btype, _subtype, centre in centres:
        if btype != "FarmPlot":
            return centre
    units = state.get("units")
    citizens = units.get("citizens") if isinstance(units, dict) \
        else None
    if isinstance(citizens, list):
        for citizen in citizens:
            if isinstance(citizen, dict):
                pos = _pos3(citizen.get("pos"))
                if pos is not None:
                    return pos
    return None


def measure_thread_reach(
        client: DFHackClient, anchor: tuple[int, int, int]
) -> Optional[dict[str, Any]]:
    """Run the reach probe from ``anchor``; None when it fails.

    Returns the probe result dict (thread ``reachable_units`` /
    ``total_units`` / ``levels``, cloth ``cloth_*`` alongside)
    on success, None on any failure. Never raises. A malformed
    cloth half degrades to cloth-unknown, never to a failed
    thread read.
    """
    try:
        from .actions import _run_helper
        out = _run_helper(client, "probe_thread_reach.lua",
                          {"lx": anchor[0], "ly": anchor[1],
                           "lz": anchor[2]},
                          timeout=60)
    except Exception:  # noqa: BLE001 - probe failure is "unknown"
        return None
    if not isinstance(out, dict) or not out.get("ok"):
        return None
    reach = out.get("reachable_units")
    if not isinstance(reach, int) or isinstance(reach, bool) \
            or reach < 0:
        return None
    cloth = out.get("cloth_reachable_units")
    if not isinstance(cloth, int) or isinstance(cloth, bool) \
            or cloth < 0:
        out.pop("cloth_reachable_units", None)
        out.pop("cloth_levels", None)
    return out


def apply_to_stocks(stocks: Any, probe: Any) -> None:
    """Ride one probe result on a stocks dict (in place).

    The single injection every reader shares (daemon tick,
    snapshot route, clothing route): thread and cloth
    reachable units + known flags + per-level evidence. A
    malformed probe leaves the keys absent (unknown), never a
    guessed count.
    """
    if not isinstance(stocks, dict) or not isinstance(probe, dict):
        return
    reach = probe.get("reachable_units")
    if isinstance(reach, int) and not isinstance(reach, bool):
        stocks["thread_reachable_units"] = reach
        stocks["thread_reachable_known"] = True
        levels = probe.get("levels")
        stocks["thread_reach_levels"] = \
            levels if isinstance(levels, list) else []
    cloth = probe.get("cloth_reachable_units")
    if isinstance(cloth, int) and not isinstance(cloth, bool):
        stocks["cloth_reachable_units"] = cloth
        stocks["cloth_reachable_known"] = True
        levels = probe.get("cloth_levels")
        stocks["cloth_reach_levels"] = \
            levels if isinstance(levels, list) else []


def reachable_stock(stocks: Any, headline_key: str) -> Optional[int]:
    """Usable units of a textile headline: reachable when known.

    ``headline_key`` is ``thread_units`` or ``cloth_units``.
    Returns the probe's reachable count when the reach is
    known (cavern stock excluded — RR3-1), else the headline,
    else None when neither is readable (unknown, never zero).
    Reachable is clamped to the headline when both are known:
    the probe and the collect are two reads, and a weave
    landing between them must not read as more reachable
    thread than the fort holds.
    """
    if not isinstance(stocks, dict):
        return None
    headline = stocks.get(headline_key)
    if not isinstance(headline, int) or isinstance(headline, bool):
        headline = None
    keys = REACH_KEYS.get(headline_key)
    if keys is not None and stocks.get(keys[1]) is True:
        reach = stocks.get(keys[0])
        if isinstance(reach, int) and not isinstance(reach, bool) \
                and reach >= 0:
            if headline is not None:
                return min(reach, headline)
            return reach
    return headline
