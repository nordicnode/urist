"""Stock reachability from the fort (RR3-1 textiles, RR4-4 general).

Stocks counts every usable item in the fort, including cavern
stock no dwarf can walk to — the live census (thread headline
1164u, all cavern webs z2-42) while the snapshot read as
weaveable stock. RR3-1 wired reachable stock for thread/cloth
only; wood/stone/gems/corpses/garments stayed headline-counted
(the thread-reachability HANDOVER limit): a cavern log read as
carpenter stock and suppressed felling, a cavern boulder
suppressed the dig-for-stone route, rough gems in the caverns
read as jeweller stock, a stranded corpse ordered coffins
nobody could fill, a cavern shirt read as clothing on hand.
This module is the one place that turns the probe into stock
semantics for every probed kind: **usable stock is reachable
stock when the probe has run**; unknown reach falls back to
the headline (transient — the probe runs every planner tick),
never to a guessed zero.

The probe (``probe_thread_reach.lua``, name kept) walks from
an anchor: the loom when one stands, else the clothier's,
else any fort building, else a citizen — so the reach is
known even before a loom exists. Its population matches
stocks.lua per kind (IN_PLAY, usable, not trader/wagon-held;
stone = BOULDER+ROUGH+BLOCKS with blocks/boulder/rough-gem
subsets bucketed separately; corpses loose only; garments
loose only by slot, worn excluded), so its totals agree with
the headlines and ``headline - reachable`` is exactly the
unreachable stock the snapshot names separately. Garments
are the one shape difference: the headline includes worn
garments, so the probe reports loose totals/reachable per
slot and clothing reads reachable loose as on-hand.
``rough_gem_units`` / ``boulder_units`` have no stocks
headline; apply_to_stocks synthesises them from the probe
total so reachable_stock has a headline to clamp against —
absent probe, absent key, consumers keep their by_material
fallback.

Semantics (deliberate, see the Lua header): a z-level counts
as reachable when ANY sample is reachable, so
``reachable_units`` is the sum of units on reachable levels.
The overcount direction (a level with mixed pockets counts
all its units) cannot fake a >0 gate — the worker takes an
item from the reachable pocket. The undercount direction
(a level whose sampled items all sit on tree tiles) reads
pessimistic: the planner may chop/dig unnecessarily, but it
never claims stock is usable when it is not. Contained/held
items resolve their spot through container/holder, so stock
in a bin at the fort reads reachable.

``measure_thread_reach`` never raises: a failed probe returns
None and the callers render "unknown", never a guessed count.
A malformed kind half degrades to that kind unknown, never
to a failed whole read (the cloth rule, generalised).
"""
from __future__ import annotations

from typing import Any, Optional

from .observe import DFHackClient

#: Stocks headline key -> (reachable units key, known key).
#: Every probed kind; materials.stock_count routes these keys
#: through reachable_stock, so job preconditions, affordances
#: and suspended-job diagnosis inherit the semantics.
REACH_KEYS: dict[str, tuple[str, str]] = {
    "thread_units": ("thread_reachable_units",
                     "thread_reachable_known"),
    "cloth_units": ("cloth_reachable_units",
                    "cloth_reachable_known"),
    "wood_units": ("wood_reachable_units",
                   "wood_reachable_known"),
    "stone_units": ("stone_reachable_units",
                    "stone_reachable_known"),
    "blocks_units": ("blocks_reachable_units",
                     "blocks_reachable_known"),
    "boulder_units": ("boulder_reachable_units",
                      "boulder_reachable_known"),
    "rough_gem_units": ("rough_gem_reachable_units",
                        "rough_gem_reachable_known"),
    "corpse_units": ("corpse_reachable_units",
                     "corpse_reachable_known"),
}

#: Probe kind -> (headline key, probe reachable field,
#: probe total field, probe levels field, stocks levels key).
#: Thread keeps its original field names.
_PROBE_KINDS: dict[str, tuple[str, str, str, str, str]] = {
    "thread": ("thread_units", "reachable_units",
               "total_units", "levels", "thread_reach_levels"),
    "cloth": ("cloth_units", "cloth_reachable_units",
              "cloth_total_units", "cloth_levels",
              "cloth_reach_levels"),
    "wood": ("wood_units", "wood_reachable_units",
             "wood_total_units", "wood_levels",
             "wood_reach_levels"),
    "stone": ("stone_units", "stone_reachable_units",
              "stone_total_units", "stone_levels",
              "stone_reach_levels"),
    "blocks": ("blocks_units", "blocks_reachable_units",
               "blocks_total_units", "blocks_levels",
               "blocks_reach_levels"),
    "boulder": ("boulder_units", "boulder_reachable_units",
                "boulder_total_units", "boulder_levels",
                "boulder_reach_levels"),
    "rough_gem": ("rough_gem_units",
                  "rough_gem_reachable_units",
                  "rough_gem_total_units", "rough_gem_levels",
                  "rough_gem_reach_levels"),
    "corpse": ("corpse_units", "corpse_reachable_units",
               "corpse_total_units", "corpse_levels",
               "corpse_reach_levels"),
}

#: Garment slots the probe buckets (stocks.lua garments split).
GARMENT_SLOTS = ("upper_clothes", "upper_armor", "lower",
                 "footwear", "hand", "head")


def _is_count(value: Any) -> bool:
    return (isinstance(value, int)
            and not isinstance(value, bool) and value >= 0)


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
    cavern webs included. RR4-4: the same anchor serves every
    kind — reachability is from the fort, not per-workshop.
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

    Returns the probe result dict (thread ``reachable_units``
    / ``total_units`` / ``levels``, every other kind as
    ``<kind>_*`` alongside, garments as per-slot tables) on
    success, None on any failure. Never raises. A malformed
    kind half degrades to that kind unknown (its fields
    dropped), never to a failed whole read; a malformed
    thread half fails the probe, as before.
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
    if not _is_count(out.get("reachable_units")):
        return None
    for kind, (_headline, reach_field, total_field,
               levels_field, _stocks_levels) in \
            _PROBE_KINDS.items():
        if kind == "thread":
            continue
        if not _is_count(out.get(reach_field)):
            out.pop(reach_field, None)
            out.pop(total_field, None)
            out.pop(levels_field, None)
    garments = out.get("garments_reachable")
    loose = out.get("garments_loose_total")
    if not (isinstance(garments, dict)
            and isinstance(loose, dict)
            and all(_is_count(garments.get(slot))
                    and _is_count(loose.get(slot))
                    for slot in GARMENT_SLOTS)):
        out.pop("garments_reachable", None)
        out.pop("garments_loose_total", None)
        out.pop("garments_reachable_units", None)
        out.pop("garments_loose_total_units", None)
    return out


def apply_to_stocks(stocks: Any, probe: Any) -> None:
    """Ride one probe result on a stocks dict (in place).

    The single injection every reader shares (daemon tick,
    snapshot route, clothing route): per-kind reachable units
    + known flags + per-level evidence, garment per-slot
    reachable/loose tables, and the synthesised
    ``rough_gem_units`` / ``boulder_units`` headlines (probe
    totals; stocks.lua has no such headline). A malformed
    kind leaves its keys absent (unknown), never a guessed
    count.
    """
    if not isinstance(stocks, dict) or not isinstance(probe, dict):
        return
    for _kind, (headline, reach_field, total_field,
                levels_field, stocks_levels) in \
            _PROBE_KINDS.items():
        reach = probe.get(reach_field)
        if not _is_count(reach):
            continue
        reach_key, known_key = REACH_KEYS[headline]
        stocks[reach_key] = reach
        stocks[known_key] = True
        levels = probe.get(levels_field)
        stocks[stocks_levels] = \
            levels if isinstance(levels, list) else []
        if headline in ("rough_gem_units", "boulder_units"):
            total = probe.get(total_field)
            if _is_count(total):
                stocks[headline] = total
    garments = probe.get("garments_reachable")
    loose = probe.get("garments_loose_total")
    if (isinstance(garments, dict) and isinstance(loose, dict)
            and all(_is_count(garments.get(slot))
                    and _is_count(loose.get(slot))
                    for slot in GARMENT_SLOTS)):
        stocks["garments_reachable"] = {
            slot: garments[slot] for slot in GARMENT_SLOTS}
        stocks["garments_loose_total"] = {
            slot: loose[slot] for slot in GARMENT_SLOTS}
        stocks["garments_reachable_known"] = True


def mark_unknown(stocks: Any) -> None:
    """Mark every probed kind's reach unknown on a stocks dict.

    The daemon's probe-failed path: known flags False (never
    absent-with-stale-values), so consumers fall back to the
    headline for this tick instead of reading last tick's
    reachable count as current.
    """
    if not isinstance(stocks, dict):
        return
    for _reach_key, known_key in REACH_KEYS.values():
        stocks[known_key] = False
    stocks["garments_reachable_known"] = False


def reachable_stock(stocks: Any, headline_key: str) -> Optional[int]:
    """Usable units of a headline: reachable when known.

    ``headline_key`` is any REACH_KEYS key (thread/cloth/wood/
    stone/blocks/boulder/rough_gem/corpse units). Returns the
    probe's reachable count when the reach is known (cavern
    stock excluded — RR3-1/RR4-4), else the headline, else
    None when neither is readable (unknown, never zero).
    Reachable is clamped to the headline when both are known:
    the probe and the collect are two reads, and a job
    landing between them must not read as more reachable
    stock than the fort holds. A non-probed key reads its
    headline (the stock_count contract).
    """
    if not isinstance(stocks, dict):
        return None
    headline = stocks.get(headline_key)
    if not _is_count(headline):
        headline = None
    keys = REACH_KEYS.get(headline_key)
    if keys is not None and stocks.get(keys[1]) is True:
        reach = stocks.get(keys[0])
        if _is_count(reach):
            if headline is not None:
                return min(reach, headline)
            return reach
    return headline


def unreachable_stock(stocks: Any,
                      headline_key: str) -> Optional[int]:
    """Headline units out of reach, or None when unknown.

    Known reach + readable headline only; clamped at 0 (the
    two-reads race reachable_stock clamps). The snapshot
    names this separately — never silently dropped.
    """
    if not isinstance(stocks, dict):
        return None
    keys = REACH_KEYS.get(headline_key)
    if keys is None or stocks.get(keys[1]) is not True:
        return None
    headline = stocks.get(headline_key)
    reach = stocks.get(keys[0])
    if not _is_count(headline) or not _is_count(reach):
        return None
    return max(0, headline - reach)
