"""Trading implementation (TRADING.md phases 1-6, pure half).

The design doc (``docs/TRADING.md``) is the source of truth; this
module is its pure-logic half. It builds on the R2-5 trade-screen
route (``trade_screen.py``) and does not duplicate it: the elf
filter, the never-sell / mandate filter, the profit verdict, and
the trade-screen route decision all live there, and this module
calls them. No DFHack/RPC calls live here — the module works on
the observe state's plain dicts, and the daemon calls it and acts
on the verdicts. The wiring lives in docs/integrations/INTEGRATION.md (the
coordinator does it at merge time). Zero harness imports other
than ``trade_screen``.

What it covers, in doc order:

* Depot build planning (§2.2, §8.1): the 5x5 footprint, the
  3-material cost, the 10-tile edge rule, wagon access with a
  3x4 parking space, exactly one depot ever.
* Buy list (§4): per-dwarf survival floors, have/need per
  production chain, the survey-based "cannot produce locally"
  list, seasonal ranking against the next caravan's race.
* Sell list (§5): surplus rules with per-category reserves,
  value-density ranking from live values, the never-sell list.
* Trade-goods production pipeline (§6): the per-material route
  table, the target value (top of the buy list plus a margin
  for merchant profit), material checks at each step.
* Offer construction and the trade itself (§8.4, §10.1): the
  offer builder, the profit check, and the step sequence. The
  confirm step is game-committing: it is named and returned as
  a failure unless the agent approved a named offer AND the
  programmatic route is proven live (``trade_screen.route_for``
  decides). Seize is refused on every path.
* Liaison meeting and the trade agreement (§2.4, §8.3): detect
  the meeting, name what the liaison wants, the response
  options, the agreement's requests and prices, and the
  journal record (written the moment the agreement is made —
  the game clears it when the next liaison appears).
* Animals (§7): the buy and sell rules with the pasture and
  nest-box checks. Named animals are the prerequisite: the
  units section emits animals only as a count today, so these
  functions take named-animal dicts and the docs/integrations/INTEGRATION.md
  names the observation fix.
* Model presentation (§13): the snapshot Trade section, three
  lines, capped — the buy list names 3 items, never the whole
  table. The full detail is behind the query route, never in
  the snapshot.

Assumptions (the doc is the spec; the rest is the most
reasonable version of it, named here so the coordinator can
challenge it):

* Depot material order is stone, then wood, then metal. The
  doc names the three materials but does not rank them; stone
  is free and effectively unlimited, metal bars are the most
  valuable, so stone first is the cheap choice. The stock
  check uses ``stone_units`` as the proxy for non-economic
  stone — the stocks section does not split economic from
  non-economic stone, so the live build must confirm the
  game picks a non-economic boulder (flagged in
  :func:`plan_depot`'s result).
* The wood reserve for selling is ``10 + citizens`` logs
  (barrels, beds, bins for the next season). The doc names
  the purpose but no number; the caller may pass its own.
* The food/drink reserve is the per-dwarf floor (5 food per
  dwarf) plus one season of consumption, taken as the floor
  again (so 10 per dwarf total). The doc names "one season of
  consumption" but no rate; the caller may pass its own.
* Agreement requests are capped at 4 types by default. The
  doc says the caravan loads up to four items of EACH
  requested type first, but caps no number of types; four
  keeps the agreement focused on what the fort cannot get
  another way. The caller may pass more.
* The trade-goods target is the top of the buy list's value
  times 1.5: the merchant accepts at 50 percent real profit
  (TRADING.md §2.3), so the fort needs the goods' value plus
  the merchant's margin.
* A caravan's race is named by the race string the
  ``trade_screen`` caravan dump emits (``"Dwarven"`` /
  ``"Elven"`` / ``"Human"``); the calendar (§2.1) is elves in
  spring, humans in summer, dwarves in autumn, none in
  winter. Race strings are matched case-insensitively and
  normalised to ``"elf"`` / ``"dwarf"`` / ``"human"``;
  anything else is ``"unknown"`` and fails closed where a
  race matters (the elf filter never runs on an unknown race
  — it runs only when the race is known to be elven).
* The carries table (``CARAVAN_CARRIES``) is §2.1 as
  written, with two judgment calls: flux stone is put
  with the dwarven caravan (the stone/metal traders —
  §2.1 does not say which race carries it, and the doc
  treats it as buyable), and silk thread is put with the
  elven caravan (the cloth traders — §2.1 lists cloth and
  plants' byproducts for elves, not silk by name). A
  wrong entry only defers the item to the next caravan
  that carries it; it is never dropped.
* Liaison sub-states: ``topicmeeting`` is the peek view and
  ``takerequests`` (the part after the ``topicmeeting``
  prefix, from ``topicmeeting_takerequests``) is the
  agreement negotiation (named in ``dialogs.py``'s
  allowlist comment). Any other sub-state is named, never
  assumed.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from .trade_screen import (
    elf_offer_allowed,
    profit_verdict,
    route_for,
    sellable,
)

# -- depot (TRADING.md §2.2, §8.1) ---------------------------------------

#: Depot footprint in tiles (TRADING.md §2.2).
DEPOT_WIDTH = 5
DEPOT_HEIGHT = 5

#: Building materials for one depot (TRADING.md §2.2).
DEPOT_MATERIAL_COUNT = 3

#: Minimum distance from the map edge, in tiles (TRADING.md §2.2).
DEPOT_MIN_EDGE_DISTANCE = 10

#: Wagon parking space next to the depot, in tiles (§2.2).
PARKING_WIDTH = 3
PARKING_HEIGHT = 4

#: Caravan stay after arrival, in ticks (§2.1: 30,000-40,000).
CARAVAN_STAY_MIN_TICKS = 30_000
CARAVAN_STAY_MAX_TICKS = 40_000

# -- survival floors (TRADING.md §2.6, §4.1) ----------------------------
# Per dwarf, unforbidden. These are the game's own emergency-supply
# thresholds; the buy list and the sell reserves both use them.

#: Food pieces per dwarf (§2.6).
FOOD_PER_DWARF = 5

#: Wood logs per dwarf (§2.6).
WOOD_PER_DWARF = 1

#: Cloth or leather pieces per dwarf (§2.6).
CLOTH_PER_DWARF = 5
LEATHER_PER_DWARF = 5

# -- trade-goods target (TRADING.md §6.2) --------------------------------
# The merchant accepts at 50 percent real profit (§2.3), so the
# fort needs the buy list's value plus the merchant's margin.

#: Target value = top of the buy list x this multiplier.
TRADE_GOODS_TARGET_MULTIPLIER = 1.5

# -- validation helpers ---------------------------------------------------
# Same style as trade_screen.py: malformed input raises loudly,
# never a half-answer.

#: Stock keys the stocks section emits (observe.py). Anything
#: else is unknown, not zero.
_KNOWN_STOCK_KEYS = frozenset({
    "drink_units", "drink_stacks", "food_units", "food_stacks",
    "seeds_units", "wood_units", "stone_units", "cloth_units",
    "thread_units", "metal_bar_units", "barrels", "bins",
})


def _require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field} must be a dict, got "
                        f"{type(value).__name__}")
    return value


def _require_list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{field} must be a list, got "
                        f"{type(value).__name__}")
    return value


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _require_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number, got "
                        f"{type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite, got {value!r}")
    return float(value)


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a str, got "
                        f"{type(value).__name__}")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a bool, got "
                        f"{type(value).__name__}")
    return value


def _building_list(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The buildings list from the observe state, in either shape.

    The real observe state carries ``buildings`` as a dict
    (``{"summary": [...], "list": [...]}`` — buildings.lua); the
    module's tests use a bare list. Both are accepted; a missing
    buildings section, or a dict without a list key, is an empty
    list (the section carries no buildings — the same leniency
    the planner's state_summary uses). A non-list, non-dict
    buildings value is malformed, never silently empty.
    """
    buildings = state.get("buildings")
    if buildings is None:
        return []
    if isinstance(buildings, list):
        return buildings
    if isinstance(buildings, dict):
        lst = buildings.get("list")
        if lst is None:
            return []
        return _require_list(lst, "state buildings list")
    raise TypeError("state buildings must be a list or a dict with "
                    f"a list key, got {type(buildings).__name__}")


def _stock_count(stocks: dict[str, Any], key: str) -> int | None:
    """One stock count, or None when the stocks section does not
    carry the key. Unknown is never zero: a missing key means the
    harness cannot say, not that the fort has none."""
    value = stocks.get(key)
    if value is None:
        return None
    # RR4-4: probed kinds read REACHABLE stock (depot
    # material, trade-good routes, survival floors) — cavern
    # wood/stone cannot build a depot or feed a craft.
    from .thread_reach import REACH_KEYS, reachable_stock
    if key in REACH_KEYS:
        reach = reachable_stock(stocks, key)
        if reach is not None:
            return reach
    return _require_int(value, f"stock {key!r}")


def _citizens(state: dict[str, Any]) -> int:
    """Citizen count from the state, or 0 when the state does not
    carry one. The floors scale with it; 0 means no floor is
    computed, never a floor of zero claimed as a need."""
    status = state.get("status")
    if not isinstance(status, dict):
        return 0
    pop = status.get("population")
    if not isinstance(pop, dict):
        return 0
    count = pop.get("citizens")
    if count is None:
        return 0
    return _require_int(count, "population citizens")


def _normalise_race(race: Any) -> str:
    """Normalise a race string to ``"elf"`` / ``"dwarf"`` /
    ``"human"`` / ``"unknown"``. Anything unrecognised is
    ``"unknown"`` — it fails closed where a race matters."""
    if not isinstance(race, str):
        return "unknown"
    lowered = race.strip().lower()
    if lowered in ("elf", "elves", "elven"):
        return "elf"
    if lowered in ("dwarf", "dwarves", "dwarven"):
        return "dwarf"
    if lowered in ("human", "humans"):
        return "human"
    return "unknown"


# -- depot planning (TRADING.md §2.2, §8.1) ------------------------------

#: Depot material alternatives, in the order the build prefers
#: them (see the module docstring: stone, then wood, then metal).
#: Each is a materials-style requirement: ``stock`` is a stocks
#: section key, ``per_job`` is the count for one depot, ``label``
#: is what the snapshot prints, ``gather`` is the fix when short.
#: The job type follows the material (masonry / carpentry /
#: metalsmithing) and is named in the plan.
DEPOT_MATERIALS: list[dict[str, Any]] = [
    {
        "stock": "stone_units",
        "per_job": DEPOT_MATERIAL_COUNT,
        "label": "3 non-economic stone (boulder)",
        "job_type": "masonry",
        "gather": "dig stone first (designate_dig — needs a dwarf "
                  "with the MINER labor and a pick)",
    },
    {
        "stock": "wood_units",
        "per_job": DEPOT_MATERIAL_COUNT,
        "label": "3 wood (log)",
        "job_type": "carpentry",
        "gather": "chop trees first (designate_chop — needs a dwarf "
                  "with the CUTWOOD labor)",
    },
    {
        "stock": "metal_bar_units",
        "per_job": DEPOT_MATERIAL_COUNT,
        "label": "3 metal bars",
        "job_type": "metalsmithing",
        "gather": "smelt bars first (needs ore and a smelter)",
    },
]


def depot_material_available(stocks: Any) -> dict[str, Any]:
    """Which depot material the fort can build with.

    ``stocks`` is the stocks section (``stone_units`` /
    ``wood_units`` / ``metal_bar_units``). Returns
    ``{"material": <requirement dict> | None, "shortages":
    [...], "summary": str}``. The first material with at
    least 3 units wins, in the order stone, wood, metal (see
    the module docstring). A missing stock key is unknown,
    not zero, so it is skipped without claiming a shortage.
    When nothing is available the shortages name the fix for
    each material, so the caller sees what to gather.
    """
    st = _require_dict(stocks, "stocks")
    shortages: list[dict[str, Any]] = []
    for req in DEPOT_MATERIALS:
        have = _stock_count(st, req["stock"])
        if have is None:
            continue
        if have >= DEPOT_MATERIAL_COUNT:
            return {"material": req, "shortages": shortages,
                    "summary": f"depot buildable with "
                               f"{req['label']} "
                               f"({have} in stock)"}
        shortages.append({"need": DEPOT_MATERIAL_COUNT,
                          "have": have, "label": req["label"],
                          "fix": req["gather"]})
    if shortages:
        return {"material": None, "shortages": shortages,
                "summary": "no depot material: "
                           + "; ".join(
                               f"{s['label']} ({s['have']}/"
                               f"{s['need']})" for s in shortages)}
    return {"material": None, "shortages": shortages,
            "summary": "depot material unknown: the stocks section "
                       "carries none of stone, wood, or metal bars"}


def depot_site_ok(site: Any) -> dict[str, Any]:
    """Is one candidate site a legal depot site?

    ``site`` is a dict: ``pos`` (3 ints), ``free`` (bool —
    the 5x5 rect is clear), ``inside`` (bool — inside the
    fort, not exposed to the open sky; INFORMATIONAL, not a gate —
    a depot may stand outdoors), ``wagon_accessible``
    (bool — a wagon can reach it from the map edge),
    ``parking_free`` (bool — a 3x4 space next to it is
    clear), ``edge_distance`` (int — tiles to the nearest
    map edge), ``near_stockpile`` (bool — near the trade
    stockpile), ``blocks_corridor`` (bool — the site sits on
    the main corridor). Any key missing is treated as
    unknown, and an unknown gate is a refusal with the
    reason named — a depot is never planned on a guess.

    Returns ``{"ok": bool, "refusals": [str, ...],
    "summary": str}``. Every refusal is listed, not just
    the first, so the caller sees the whole block.
    """
    s = _require_dict(site, "depot site")
    pos = s.get("pos")
    if (not isinstance(pos, (list, tuple)) or len(pos) != 3
            or not all(isinstance(v, int)
                       and not isinstance(v, bool) for v in pos)):
        raise TypeError("depot site pos must be 3 ints, "
                        f"got {pos!r}")
    refusals: list[str] = []
    for key, wanted, reason in (
            ("free", True, "the 5x5 rect is not clear"),
            # NOTE (Mikey, 2026-12-09): `inside` is NOT a gate. A trade
            # depot is legal outdoors in Dwarf Fortress; the only real
            # wagon rule is a 3-wide clear route from the map edge. The
            # probe still reports `inside`/`outside_tiles` as
            # information (thieves follow caravans, so a covered site
            # is preferred), and a candidate that omits it is not
            # refused for that reason.
            ("wagon_accessible", True, "no wagon path from the map "
                                       "edge (wagons cannot use "
                                       "stairs; traps, boulders, and "
                                       "minecart tracks block them)"),
            ("parking_free", True, "no 3x4 parking space next to "
                                   "the depot"),
            ("near_stockpile", True, "not near the trade stockpile"),
            ("blocks_corridor", False, "sits on the main corridor")):
        value = s.get(key)
        if value is None:
            refusals.append(f"{key} unknown: cannot verify the site")
        elif _require_bool(value, f"depot site {key!r}") != wanted:
            refusals.append(reason)
    edge = s.get("edge_distance")
    if edge is None:
        refusals.append("edge_distance unknown: cannot verify the "
                        "10-tile rule")
    else:
        edge = _require_int(edge, "depot site edge_distance")
        if edge < DEPOT_MIN_EDGE_DISTANCE:
            refusals.append(f"only {edge} tiles from the map edge "
                            f"(needs {DEPOT_MIN_EDGE_DISTANCE})")
    if refusals:
        return {"ok": False, "refusals": refusals,
                "summary": "site at "
                           f"({pos[0]}, {pos[1]}, {pos[2]}) refused: "
                           + "; ".join(refusals)}
    return {"ok": True, "refusals": [],
            "summary": f"site at ({pos[0]}, {pos[1]}, {pos[2]}) is "
                       "a legal depot site"}


def plan_depot(state: Any, candidates: Any, *,
               radius: Any = None,
               radius_honored: Any = True,
               radius_clipped: Any = None) -> dict[str, Any]:
    """Plan the depot build: site + material, or why not.

    ``state`` is the observe state (``stocks`` and
    ``buildings`` sections). ``candidates`` is a list of
    site dicts for :func:`depot_site_ok` (the site probe's
    output, in the order the caller ranked them — the first
    legal site wins).

    Returns ``{"buildable": bool, "site": {...} | None,
    "material": {...} | None, "shortages": [...],
    "refusals": [...], "summary": str}``. ``buildable`` is
    true only when exactly one depot can be built: no depot
    exists yet, a legal site exists, and a material is
    available. The refusals name every block, so the caller
    sees the whole picture: a depot already built, no legal
    site, no material, or several at once.

    ``radius`` is the search radius the candidates came from
    (``placement.find_sites``' ``search_radius``), ``radius_honored``
    is that finder's verdict on it, and ``radius_clipped`` names the
    map-edge tiles it could not search (side -> tiles). A radius the
    finder could not honour is a REFUSAL, not a site: a plan that
    silently searched 5 tiles while claiming 20 is worse than no
    plan, because the planner then says "no site exists" about
    ground nobody looked at. With no radius passed the plan is
    built from the candidates alone (the pre-radius behaviour).

    Two limits are flagged in the result, never hidden: the
    stone check is a proxy (the stocks section does not
    split economic from non-economic stone, so the live
    build must confirm a non-economic boulder is picked),
    and the site gates are only as good as the probe that
    produced the candidates (a wagon path the probe did not
    walk is not a wagon path).
    """
    st = _require_dict(state, "state")
    stocks = st.get("stocks")
    if stocks is None:
        stocks = {}
    stocks = _require_dict(stocks, "state stocks")
    cands = _require_list(candidates, "depot candidates")
    refusals: list[str] = []
    radius_norm: Optional[int] = None
    if radius is not None:
        try:
            radius_norm = _require_int(radius, "radius")
        except TypeError as exc:
            raise ValueError(str(exc)) from exc
        # The finder's own range (placement.MIN/MAX_SEARCH_RADIUS):
        # a radius outside it was never searched as claimed.
        if not 3 <= radius_norm <= 30:
            raise ValueError(
                f"radius must be 3..30, got {radius_norm}")
    if not isinstance(radius_honored, bool):
        raise ValueError(
            f"radius_honored must be a bool, got {radius_honored!r}")
    if radius_clipped is None:
        clipped: dict[str, int] = {}
    elif isinstance(radius_clipped, dict):
        clipped = {}
        for side, tiles in radius_clipped.items():
            if side not in ("west", "north", "east", "south"):
                raise ValueError(
                    f"radius_clipped side {side!r} is not a side")
            try:
                tiles = _require_int(tiles,
                                     f"radius_clipped[{side}]")
            except TypeError as exc:
                raise ValueError(str(exc)) from exc
            if tiles < 1 or (radius_norm is not None
                             and tiles > radius_norm):
                raise ValueError(
                    f"radius_clipped[{side}] must be 1..radius, "
                    f"got {tiles}")
            clipped[side] = tiles
    else:
        raise ValueError(
            f"radius_clipped must be a dict, got "
            f"{type(radius_clipped).__name__}")
    # Honoured and clipped cannot both be true, and an unhonoured
    # radius with no radius named is a claim about nothing.
    if radius_honored and clipped:
        raise ValueError(
            "radius_honored is True but radius_clipped names cut "
            f"sides {sorted(clipped)}; the finder cannot have "
            "honoured a radius the map edge cut")
    if not radius_honored and radius_norm is None:
        raise ValueError(
            "radius_honored is False but no radius was given")
    if clipped and radius_norm is None:
        raise ValueError(
            "radius_clipped names cut sides but no radius was given")
    if clipped and not radius_honored:
        sides = ", ".join(f"{k} {v}" for k, v in
                          sorted(clipped.items()))
        refusals.append(
            f"the depot search radius {radius_norm} cannot be "
            f"honoured: the map edge cuts it on {sides} tile(s), "
            "so the searched area is smaller than the plan claims — "
            "refusing rather than searching a smaller area")
    elif not radius_honored:
        refusals.append(
            f"the depot search radius {radius_norm} cannot be "
            "honoured (the finder reported it) — refusing rather "
            "than searching a smaller area")

    buildings = _building_list(st)
    existing = [b for b in buildings
                if isinstance(b, dict)
                and b.get("type") == "TradeDepot"]
    if existing:
        refusals.append("a trade depot already exists "
                        f"(id {existing[0].get('id')}); exactly one "
                        "depot is ever built")

    site = None
    site_refusals: list[str] = []
    radius_refused = not radius_honored
    for cand in ([] if radius_refused else cands):
        verdict = depot_site_ok(cand)
        if verdict["ok"]:
            site = cand
            break
        site_refusals.append(verdict["summary"])
    if site is None and not radius_refused:
        if not cands:
            refusals.append("no depot site candidates were offered")
        else:
            refusals.append("no legal depot site: "
                            + " | ".join(site_refusals))

    mat = depot_material_available(stocks)
    material = mat["material"]
    if material is None:
        refusals.append(mat["summary"])

    buildable = not refusals
    summary = ""
    if buildable:
        assert material is not None and site is not None
        pos = site["pos"]
        summary = (f"depot buildable at ({pos[0]}, {pos[1]}, "
                   f"{pos[2]}) with {material['label']} "
                   f"({material['job_type']})")
    else:
        summary = "depot not buildable: " + "; ".join(refusals)
    out: dict[str, Any] = {
        "buildable": buildable,
        "site": site,
        "material": material,
        "shortages": mat["shortages"],
        "refusals": refusals,
        "summary": summary,
    }
    if radius_norm is not None:
        out["radius"] = radius_norm
        out["radius_honored"] = radius_honored
        out["radius_clipped"] = clipped
        out["radius_used"] = radius_norm - max(
            clipped.values(), default=0)
    if material is not None and material["stock"] == "stone_units":
        out["caveat"] = ("stone check is a proxy: the stocks "
                         "section does not split economic from "
                         "non-economic stone; the live build must "
                         "confirm a non-economic boulder is picked")
    return out

# -- buy list (TRADING.md §4) --------------------------------------------
# Computed by the harness from fresh collects, ranked. The agent
# sees the top three, not the whole table (see trade_snapshot_lines).

#: Standing wants for items the fort cannot produce locally, from
#: the doc's own example (§13.1: flux 20, clay 15, silk thread
#: 10). Steel and books are the same shape: the doc names no
#: number, so they take the flux number (20) and a small books
#: number (5). The caller may pass its own wants.
STANDING_WANTS: dict[str, int] = {
    "steel bars": 20,
    "flux stone": 20,
    "sand": 15,
    "clay": 15,
    "silk thread": 10,
    "books": 5,
    "above-ground seeds": 10,
}

#: What each race's caravan carries (TRADING.md §2.1). The buy
#: list is ranked against the next caravan and filtered to what
#: that race carries: an item no caravan carries cannot be
#: bought from this one. Item names are the buy-list names
#: (see STANDING_WANTS and the survival floors).
CARAVAN_CARRIES: dict[str, frozenset[str]] = {
    "dwarf": frozenset({
        "steel bars", "flux stone", "metal bars", "leather",
        "weapons", "armor", "food", "drink", "books",
    }),
    "elf": frozenset({
        "cloth", "rope", "above-ground seeds", "plants", "wood",
        "wooden goods", "clothing", "armor", "exotic creatures",
        "silk thread",
    }),
    "human": frozenset({
        "steel bars", "metal bars", "sand", "leather", "cloth",
        "wood", "food", "drink", "books", "rope", "waterskins",
        "quivers", "backpacks", "weapons", "armor", "cages",
        "domestic animals",
    }),
}


def _by_material_have(stocks: dict[str, Any], token: str) -> int | None:
    """Units of a material from the stocks section's
    ``by_material`` list, or None when the section carries no
    such entry. Matches when the entry's material contains the
    token (case-insensitive). Unknown is never zero."""
    mats = stocks.get("by_material")
    if not isinstance(mats, list):
        return None
    total = 0
    found = False
    for entry in mats:
        if not isinstance(entry, dict):
            continue
        material = entry.get("material")
        if not isinstance(material, str):
            continue
        if token.lower() in material.lower():
            units = entry.get("units")
            if isinstance(units, int) and not isinstance(units, bool):
                total += units
                found = True
    return total if found else None


def _survival_needs(stocks: dict[str, Any],
                    citizens: int) -> list[dict[str, Any]]:
    """The survival floor (§4.1 step 1): drink, food, wood,
    cloth, leather against the per-dwarf thresholds (§2.6).
    Only needs that are measurable and short are returned;
    an unmeasured stock is never claimed short. Drink has
    no floor here: the doc names drink in the survival
    check (§4.1 step 1) but gives it no per-dwarf threshold
    (§2.6 lists food, log, cloth/leather only); drink is
    tracked by the daemon's own low-drink warnings."""
    needs: list[dict[str, Any]] = []
    if citizens <= 0:
        return needs
    for item, key, per_dwarf in (
            ("food", "food_units", FOOD_PER_DWARF),
            ("wood", "wood_units", WOOD_PER_DWARF),
            ("cloth", "cloth_units", CLOTH_PER_DWARF)):
        # Survival floors read REACHABLE stock when known
        # (RR3-1 cloth, RR4-4 wood): cavern stock does not
        # clothe or build for anyone, so the caravan need
        # must not be suppressed by it.
        if key in ("cloth_units", "wood_units"):
            from .thread_reach import reachable_stock
            have = reachable_stock(stocks, key)
        else:
            have = _stock_count(stocks, key)
        if have is None:
            continue
        want = per_dwarf * citizens
        if have < want:
            needs.append({"item": item, "want": want, "have": have,
                          "reason": f"below the survival floor "
                                    f"({per_dwarf} per dwarf, "
                                    f"{citizens} citizens)",
                          "rank_factor": "survival",
                          "caravan_race": None})
    leather_have = _by_material_have(stocks, "leather")
    if leather_have is not None:
        want = LEATHER_PER_DWARF * citizens
        if leather_have < want:
            needs.append({"item": "leather", "want": want,
                          "have": leather_have,
                          "reason": f"below the survival floor "
                                    f"({LEATHER_PER_DWARF} per dwarf, "
                                    f"{citizens} citizens)",
                          "rank_factor": "survival",
                          "caravan_race": None})
    return needs


def _unproducible_needs(survey: dict[str, Any]) -> list[dict[str, Any]]:
    """What the fort cannot produce at all (§4.1 steps 2-3):
    steel (needs iron and flux), sand, clay, flux, books,
    silk, above-ground seeds — each only when the survey
    says the map lacks it. A survey flag that is missing or
    not a bool is unknown, never "absent": the item is not
    listed on a guess."""
    needs: list[dict[str, Any]] = []
    has_iron = survey.get("has_iron_ore")
    has_flux = survey.get("has_flux")
    if has_iron is False or has_flux is False:
        missing = "iron ore" if has_iron is False else "flux"
        needs.append({"item": "steel bars",
                      "want": STANDING_WANTS["steel bars"],
                      "have": None,
                      "reason": f"cannot make steel locally: no "
                                f"{missing} on the map (dwarves "
                                "alone bring steel)",
                      "rank_factor": "unblocking",
                      "caravan_race": None})
    for item, flag in (
            ("sand", "has_sand"),
            ("clay", "has_clay"),
            ("flux stone", "has_flux"),
            ("silk thread", "has_cave_spiders"),
            ("above-ground seeds", "has_above_ground_seeds")):
        if survey.get(flag) is False:
            needs.append({"item": item,
                          "want": STANDING_WANTS[item],
                          "have": None,
                          "reason": f"the map has no {item} to "
                                    "produce locally",
                          "rank_factor": "scarcity"
                          if item != "flux stone" else "unblocking",
                          "caravan_race": None})
    needs.append({"item": "books",
                  "want": STANDING_WANTS["books"],
                  "have": None,
                  "reason": "books cannot be made locally; only "
                            "caravans bring them",
                  "rank_factor": "scarcity",
                  "caravan_race": None})
    return needs


def build_buy_list(state: Any, *, survey: Any = None,
                   next_caravan_race: Any = None
                   ) -> dict[str, Any]:
    """Compute the ranked buy list (§4) from fresh collects.

    ``state`` is the observe state (``stocks`` and
    ``status``/population). ``survey`` is the survey dict
    (``has_sand``, ``has_clay``, ``has_flux``,
    ``has_iron_ore``, ``has_cave_spiders``,
    ``has_above_ground_seeds`` — each bool or absent).
    ``next_caravan_race`` is the next caravan's race
    (``"elf"`` / ``"dwarf"`` / ``"human"`` / None).

    Returns ``{"buy": [...], "deferred": [...],
    "summary": str}``. ``buy`` is ranked by the doc's four
    factors in order (survival, unblocking, scarcity, value
    density), then by shortfall where measurable. When the
    next caravan's race is known, items that race does not
    carry are moved to ``deferred`` with the reason named —
    they stay on the list for the following caravan, they
    are not dropped. When the race is unknown, nothing is
    filtered. ``have`` is None where the stock is unmeasured.
    """
    st = _require_dict(state, "state")
    stocks = st.get("stocks")
    if stocks is None:
        stocks = {}
    stocks = _require_dict(stocks, "state stocks")
    survey = _require_dict(survey, "survey") if survey is not None \
        else {}
    race = _normalise_race(next_caravan_race)

    needs = _survival_needs(stocks, _citizens(st))
    needs.extend(_unproducible_needs(survey))

    factor_order = {"survival": 0, "unblocking": 1,
                    "scarcity": 2, "value_density": 3}

    def _shortfall(entry: dict[str, Any]) -> int:
        have = entry["have"]
        if have is None:
            return 0
        return entry["want"] - have

    needs.sort(key=lambda e: (factor_order[e["rank_factor"]],
                              -_shortfall(e), e["item"]))

    buy: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    if race != "unknown":
        carries = CARAVAN_CARRIES.get(race, frozenset())
        for entry in needs:
            if entry["item"] in carries:
                buy.append(entry)
            else:
                entry = dict(entry)
                entry["reason"] = (entry["reason"] + f"; the "
                                   f"{race} caravan does not carry "
                                   "it — deferred to the next "
                                   "caravan that does")
                deferred.append(entry)
    else:
        buy = needs

    if buy:
        top = buy[0]
        summary = (f"buy list: {len(buy)} items; top is "
                   f"{top['item']} ({top['reason']})")
    else:
        summary = "buy list: empty — no measurable shortage and " \
                  "no unproducible need"
    if deferred:
        summary += f"; {len(deferred)} deferred to a later caravan"
    return {"buy": buy, "deferred": deferred, "summary": summary}


# -- sell list (TRADING.md §5) --------------------------------------------
# Surplus rules with per-category reserves, value-density
# ranking from live values, the never-sell list.

#: Default wood reserve for selling: logs needed for barrels,
#: beds, and bins for the next season (see the module
#: docstring). The caller may pass its own.
DEFAULT_WOOD_RESERVE_BASE = 10


def _reserves(stocks: dict[str, Any], citizens: int, *,
              wood_reserve: int | None = None,
              season_extra: int | None = None) -> dict[str, int]:
    """Per-category sell reserves (§5.1). Food/drink: the
    per-dwarf floor plus one season of consumption (the
    season extra defaults to the floor again). Wood: the
    next season's barrels, beds, and bins. Cloth/leather:
    the per-dwarf floor. Stone: no reserve (effectively
    unlimited) — flux is handled separately, by material."""
    food_floor = FOOD_PER_DWARF * citizens
    extra = season_extra if season_extra is not None else food_floor
    return {
        "food": food_floor + extra,
        "wood": (wood_reserve if wood_reserve is not None
                 else DEFAULT_WOOD_RESERVE_BASE + citizens),
        "cloth": CLOTH_PER_DWARF * citizens,
        "leather": LEATHER_PER_DWARF * citizens,
    }


def _reserve_for(item: dict[str, Any],
                 reserves: dict[str, int]) -> int | None:
    """The reserve that applies to one good, by category, or
    None when the category carries no reserve. Categories
    follow the stockpile categories (actions.py)."""
    category = item.get("category")
    if not isinstance(category, str):
        return None
    if category in ("food", "drink"):
        return reserves["food"]
    if category == "wood":
        return reserves["wood"]
    if category == "cloth":
        return reserves["cloth"]
    if category == "leather":
        return reserves["leather"]
    return None


#: Essential tool classes and how many the fort keeps (VG-6:
#: the live sell list offered the fort's ONLY iron anvil and
#: BOTH copper picks). A good in one of these classes is
#: refused when selling its whole group would leave fewer
#: than the reserve in the fort. Picks/axes are WEAPON
#: subtypes, told apart by the probe description name
#: ("copper pick", "iron battle axe" — live names).
ESSENTIAL_RESERVES: dict[str, int] = {
    "anvil": 1, "pick": 2, "axe": 2,
}


def _essential_class(item: dict[str, Any]) -> str | None:
    """Essential class of one good, or None (VG-6).

    ``type`` is the DF item type when the caller carries it
    (valuation.to_sell_list_goods does); a typed non-weapon
    (a toy axe) is never an essential tool. Untyped goods
    fall back to the name alone.
    """
    item_type = item.get("type")
    if item_type is not None:
        item_type = _require_str(item_type, "item type")
    name = item.get("name")
    if not isinstance(name, str):
        return None
    lowered = name.lower()
    if item_type == "ANVIL" or lowered.endswith(" anvil") \
            or lowered == "anvil":
        if item_type in (None, "ANVIL"):
            return "anvil"
        return None
    if item_type not in (None, "WEAPON"):
        return None
    if lowered.endswith(" pick") or lowered == "pick":
        return "pick"
    if lowered.endswith(" axe") or lowered == "axe":
        return "axe"
    return None


def build_sell_list(state: Any, items: Any, *,
                    race: Any = None,
                    wood_reserve: Any = None,
                    season_extra: Any = None) -> dict[str, Any]:
    """Compute the ranked sell list (§5) from the fort's goods.

    ``state`` is the observe state (``stocks`` and
    ``status``/population). ``items`` is a list of normalised
    goods, each ``{"name": str, "category": str, "material":
    str, "value": int, "weight": int, "count": int}`` plus
    the refusal flags :func:`trade_screen.sellable` reads
    (``artifact``, ``mandated``, ``last_tool``,
    ``last_seeds``, ``stolen``, ``contains_banned``,
    ``container_material``) and the container flags
    (``is_container``, ``empty``). ``race`` is the caravan's
    race (the elf filter applies only for ``"elf"``).

    Returns ``{"sell": [...], "never_sell": [...],
    "summary": str}``. ``sell`` is ranked by value density
    (value per unit weight), highest first, with a
    preference for goods the fort can make again next
    season (``renewable`` True sorts first within the same
    density). ``never_sell`` carries every refused good with
    all its reasons, so the caller sees the whole block.
    A good with no live value, no weight, or no count is
    refused, never priced on a guess.
    """
    st = _require_dict(state, "state")
    stocks = st.get("stocks")
    if stocks is None:
        stocks = {}
    stocks = _require_dict(stocks, "state stocks")
    goods = _require_list(items, "sell-list items")
    race_norm = _normalise_race(race) if race is not None else None
    if wood_reserve is not None:
        wood_reserve = _require_int(wood_reserve, "wood_reserve")
    if season_extra is not None:
        season_extra = _require_int(season_extra, "season_extra")
    reserves = _reserves(stocks, _citizens(st),
                         wood_reserve=wood_reserve,
                         season_extra=season_extra)
    # VG-6: reserves and essential guards compare against the
    # fort's TOTAL of the category/class, not this group's
    # count alone — selling a group is refused when it would
    # leave the fort below the reserve. (The old per-group
    # check offered dwarven wine while drink was scarce: the
    # wine group alone exceeded a small reserve.) Malformed
    # counts are skipped here; the main loop raises on them.
    category_totals: dict[str, int] = {}
    essential_totals: dict[str, int] = {}
    for raw in goods:
        if not isinstance(raw, dict):
            continue
        count = raw.get("count")
        if isinstance(count, bool) or not isinstance(count, int) \
                or count < 0:
            count = 1 if count is None else 0
        category = raw.get("category")
        if isinstance(category, str):
            category_totals[category] = \
                category_totals.get(category, 0) + count
        essential = _essential_class(raw)
        if essential is not None:
            essential_totals[essential] = \
                essential_totals.get(essential, 0) + count

    sell: list[dict[str, Any]] = []
    never_sell: list[dict[str, Any]] = []
    for i, raw in enumerate(goods):
        item = _require_dict(raw, f"sell-list item {i}")
        name = _require_str(item.get("name"), f"item {i} name")
        category = item.get("category")
        if category is not None:
            category = _require_str(category, f"item {i} category")
        material = _require_str(item.get("material"),
                                f"item {i} material")
        reasons: list[str] = []

        # The never-sell list (§5.3) and the elf/mandate
        # filter (trade_screen.sellable) — every refusal is
        # listed, not just the first.
        verdict = sellable(item, race_norm)
        reasons.extend(verdict["refusals"])

        # Raw bars are sold as finished goods, not as bars
        # (§5.1): a bar is worth more worked than raw.
        if category == "bars":
            reasons.append("sell as finished goods, not as bars")
        # Flux stone is kept for steel (§5.1).
        if "flux" in material.lower():
            reasons.append("flux stone is kept for steel")
        # Containers are sold only when empty and surplus (§5.1).
        if item.get("is_container") is True:
            if item.get("empty") is not True:
                reasons.append("container is not empty: it is the "
                               "delivery mechanism, not the "
                               "merchandise")
        # Refuse is never merchandise (VG-6: partial skeletons,
        # body parts and "Remains" were offered live).
        if category == "refuse":
            reasons.append("refuse: corpses and body parts are "
                           "never sold")
        # Reserves: never sell below the fort's own need
        # (§5.1), judged on the category total (VG-6).
        reserve = _reserve_for(item, reserves)
        count = item.get("count")
        if count is not None:
            count = _require_int(count, f"item {i} count")
            if count < 0:
                raise ValueError(
                    f"item {i} count must be >= 0, got {count}")
        group_count = count if count is not None else 1
        if reserve is not None and category is not None:
            total = category_totals.get(category, group_count)
            if total - group_count < reserve:
                reasons.append(
                    f"below the reserve (selling {group_count} "
                    f"of {total} {category} would leave "
                    f"{total - group_count}, reserve {reserve})")
        # Essentials: keep the fort's anvil/picks/axes (VG-6).
        essential = _essential_class(item)
        if essential is not None:
            keep = ESSENTIAL_RESERVES[essential]
            total = essential_totals.get(essential, group_count)
            if total - group_count < keep:
                reasons.append(
                    f"essential {essential}: selling "
                    f"{group_count} of {total} would leave "
                    f"{total - group_count}, keep {keep}")
        # No live value, no weight, or no count: never priced
        # on a guess.
        value = item.get("value")
        if value is None:
            reasons.append("no live value read: cannot be priced")
        else:
            value = _require_number(value, f"item {i} value")
            if value <= 0:
                # VG-6: zero-value goods (Remains at 0.0) were
                # offered; there is nothing to gain selling them.
                reasons.append("zero value: nothing to gain "
                               "selling it")
        weight = item.get("weight")
        weight_note = ""
        if weight is None:
            reasons.append("no weight: value density cannot be "
                           "computed")
        else:
            weight = _require_number(weight, f"item {i} weight")
            if weight < 0:
                reasons.append("weight is negative: value "
                               "density cannot be computed")
            elif weight == 0:
                # VG-4: weight is whole DF units; 0 means the
                # good weighs under 1 unit (gloves, thread,
                # seeds — 114 live goods refused). Price its
                # density at weight 1: an upper-bound weight,
                # so density is a lower bound, never inflated.
                weight = 1
                weight_note = (" (weight under 1 unit; density "
                               "is a lower bound)")

        if reasons:
            never_sell.append({"name": name, "reasons": reasons})
            continue
        assert value is not None and weight is not None
        count = item.get("count")
        count = _require_int(count, f"item {i} count") \
            if count is not None else 1
        density = value / weight
        sell.append({
            "name": name, "category": category,
            "material": material, "count": count,
            "value": value, "weight": weight,
            "density": round(density, 3),
            "renewable": bool(item.get("renewable", False)),
            "reason": f"value {value:g} / weight {weight:g} "
                      f"= {density:.2f} per unit weight"
                      f"{weight_note}",
        })

    # Value density, highest first; renewable goods first
    # within the same density (the fort can make them again
    # next season).
    sell.sort(key=lambda g: (-g["density"], not g["renewable"],
                             g["name"]))
    if sell:
        top = sell[0]
        summary = (f"sell list: {len(sell)} goods; top is "
                   f"{top['name']} (density {top['density']})")
    else:
        summary = "sell list: empty — no surplus above the reserves"
    if never_sell:
        summary += f"; {len(never_sell)} goods refused"
    return {"sell": sell, "never_sell": never_sell,
            "summary": summary}

# -- trade-goods production pipeline (TRADING.md §6) -----------------------
# Produced on a calendar, not on demand: the pipeline starts the
# season before the caravan it serves.

#: Trade-good routes, by material (§6.1). Base values from the
#: wiki's Maximizing value page, before material and quality
#: multipliers — the harness computes real values live, so this
#: table is the starting point, not the final ranking. Each
#: route names its good, its base value per unit of work, the
#: workshop it needs, and the material it consumes.
#: ``value_per_job`` is the base value one job produces.
TRADE_GOOD_ROUTES: list[dict[str, Any]] = [
    {
        "route": "stone_mugs",
        "good": "stone mug",
        "value_per_job": 10,
        "workshop": "Craftsdwarf",
        "material": "stone",
        "stock": "stone_units",
        "job": "make_mug",
        "reason": "stone is free and unlimited; mugs are the "
                  "best stone trade good (base 30 for a stack "
                  "of 3)",
    },
    {
        "route": "stone_crafts",
        "good": "stone craft",
        "value_per_job": 20,
        "workshop": "Craftsdwarf",
        "material": "stone",
        "stock": "stone_units",
        "job": "make_craft",
        "reason": "stone crafts (about 20) when mugs are not "
                  "the route",
    },
    {
        "route": "metal_mechanisms",
        "good": "mechanism",
        "value_per_job": 30,
        "workshop": "Mechanics",
        "material": "metal bars",
        "stock": "metal_bar_units",
        "job": "make_mechanism",
        "reason": "for weapon-grade metals, mechanisms are the "
                  "best trade good (base 30 per bar, one hauling "
                  "job per bar)",
    },
    {
        "route": "metal_goblets",
        "good": "metal goblet",
        "value_per_job": 30,
        "workshop": "Metalsmith",
        "material": "metal bars",
        "stock": "metal_bar_units",
        "job": "make_goblet",
        "reason": "for other metals, flasks and goblets "
                  "(base 30 per bar)",
    },
    {
        "route": "glass_goblets",
        "good": "green glass goblet",
        "value_per_job": 30,
        "workshop": "Glass Furnace",
        "material": "sand",
        "stock": None,
        "job": "make_goblet",
        "reason": "green glass is nearly free when the fort has "
                  "sand and a magma furnace",
    },
    {
        "route": "prepared_meals",
        "good": "prepared meal",
        "value_per_job": None,
        "workshop": "Kitchen",
        "material": "surplus food",
        "stock": "food_stacks",
        "job": "cook",
        "reason": "prepared meals are the best trade good the "
                  "fort makes; the meal's value is the sum of "
                  "its ingredients' values multiplied by the "
                  "number of ingredients",
    },
    {
        "route": "wood_bolts",
        "good": "wooden bolt",
        "value_per_job": 1,
        "workshop": "Bowyer",
        "material": "wood",
        "stock": "wood_units",
        "job": "make_bolt",
        "reason": "wood goods are a fallback, not a staple: "
                  "wood is low value per unit and the fort "
                  "needs it for other things",
    },
]

#: Route order (§6.2 step 2): stone first, then metal, then
#: glass, then meals, then wood as the fallback.
ROUTE_ORDER = ("stone_mugs", "stone_crafts", "metal_mechanisms",
               "metal_goblets", "glass_goblets", "prepared_meals",
               "wood_bolts")


def plan_trade_goods(state: Any, buy: Any, *,
                     workshops: Any = None,
                     buy_values: Any = None) -> dict[str, Any]:
    """Plan the trade-goods pipeline (§6.2) for the next caravan.

    ``state`` is the observe state (``stocks``). ``buy`` is the
    ranked buy list (``build_buy_list`` output, or its ``buy``
    list). ``workshops`` is the list of workshop kinds the
    fort has (e.g. ``["Craftsdwarf", "Kitchen"]``) — a route
    whose workshop is missing is not available, and the
    shortfall names the build. ``buy_values`` maps a buy-list
    item name to its value per unit (live values); the target
    is the top three buy items' value times
    :data:`TRADE_GOODS_TARGET_MULTIPLIER`. When no values are
    given the target is uncomputable and is reported as None
    with the reason named — the route is still picked, so the
    fort can start producing before the values are read.

    Returns ``{"target_value": int | None, "route": {...} |
    None, "jobs": [...], "shortfalls": [...], "summary":
    str}``. ``jobs`` are the production jobs to queue
    (``{"job": str, "count": int, "material": str,
    "workshop": str}``), counted to reach the target at the
    route's base value. ``shortfalls`` name what is missing
    (material or workshop) with the fix, per the standing
    material-awareness rule.
    """
    st = _require_dict(state, "state")
    stocks = st.get("stocks")
    if stocks is None:
        stocks = {}
    stocks = _require_dict(stocks, "state stocks")
    if isinstance(buy, dict):
        buy = _require_list(buy.get("buy"), "buy list")
    buy_list = _require_list(buy, "buy list")
    if workshops is not None:
        workshops = _require_list(workshops, "workshops")
        workshops = [_require_str(w, "workshop kind")
                     for w in workshops]
    else:
        workshops = []
    values = _require_dict(buy_values, "buy_values") \
        if buy_values is not None else {}

    target: int | None = None
    if buy_list and values:
        total = 0
        priced = 0
        for entry in buy_list[:3]:
            entry = _require_dict(entry, "buy-list entry")
            name = _require_str(entry.get("item"), "buy item")
            want = _require_int(entry.get("want"), "buy want")
            value = values.get(name)
            if value is None:
                continue
            value = _require_number(value, f"value of {name!r}")
            total += want * value
            priced += 1
        if priced:
            target = math.ceil(total * TRADE_GOODS_TARGET_MULTIPLIER)

    routes = {r["route"]: r for r in TRADE_GOOD_ROUTES}
    chosen = None
    shortfalls: list[dict[str, Any]] = []
    for name in ROUTE_ORDER:
        route = routes[name]
        if route["workshop"] not in workshops:
            shortfalls.append({
                "route": name,
                "reason": f"no {route['workshop']} workshop",
                "fix": f"build a {route['workshop']} workshop "
                       "(build_workshop)",
            })
            continue
        stock_key = route["stock"]
        if stock_key is not None:
            have = _stock_count(stocks, stock_key)
            if have is None or have < 1:
                shortfalls.append({
                    "route": name,
                    "reason": f"no {route['material']} in stock",
                    "fix": f"gather {route['material']} first",
                })
                continue
        chosen = route
        break

    jobs: list[dict[str, Any]] = []
    if chosen is not None:
        value_per_job = chosen["value_per_job"]
        if target is not None and value_per_job is not None:
            count = math.ceil(target / value_per_job)
        elif target is not None:
            # Meals have no fixed base value: the count is
            # named as a target the caller must price live.
            count = 0
        else:
            count = 0
        jobs.append({"job": chosen["job"], "count": count,
                     "material": chosen["material"],
                     "workshop": chosen["workshop"],
                     "route": chosen["route"]})
    if chosen is None:
        summary = ("no trade-goods route is available: "
                   + "; ".join(s["reason"] for s in shortfalls))
    elif target is None:
        summary = (f"route is {chosen['route']} "
                   f"({chosen['reason']}); target value unknown "
                   "— no live buy values were given, so the job "
                   "count is not set")
    else:
        summary = (f"route is {chosen['route']}: target value "
                   f"{target}, {jobs[0]['count']} x "
                   f"{chosen['job']} at {chosen['workshop']} "
                   f"({chosen['reason']})")
    return {"target_value": target, "route": chosen,
            "jobs": jobs, "shortfalls": shortfalls,
            "summary": summary}


# -- offer construction and the trade itself (TRADING.md §8.4, §10.1) -----

def build_offer(state: Any, depot_goods: Any, buy: Any, *,
                race: Any = None,
                buy_values: Any = None,
                all_appraised: Any = False) -> dict[str, Any]:
    """Build the proposed trade (§8.4) from the depot goods and
    the buy list.

    ``state`` is the observe state (``stocks`` and
    ``status``/population — the reserves). ``depot_goods`` is
    the list of normalised goods at the depot (the
    :func:`build_sell_list` item shape). ``buy`` is the ranked
    buy list. ``race`` is the caravan's race (the elf filter
    applies only for ``"elf"``). ``buy_values`` maps a
    buy-list item name to its value per unit; the take side
    is priced from it, and the offer must cover the take
    value times 1.5 (the merchant's 50 percent).
    ``all_appraised`` is whether every selected item's value
    is known accurately (the broker's Appraisal skill);
    without a skilled broker the values are estimates and
    the profit verdict says so.

    Returns ``{"offer": [...], "take": [...],
    "offer_value": int, "take_value": int, "profit_pct":
    float | None, "verdict": {...} | None, "refusals":
    [...], "summary": str}``. ``offer`` is the lowest
    value-density surplus goods that cover the take (the
    fort keeps its best goods); ``take`` is the top of the
    buy list, highest rank first. When the depot goods
    cannot cover the full take, the take shrinks to what
    they can buy, with the reason named. When nothing can
    be offered, the offer is empty and the refusals say why.
    The profit verdict is :func:`trade_screen.profit_verdict`
    on the real margin; when a side has no live value the
    verdict is None and the reason says so, never guessed.
    """
    st = _require_dict(state, "state")
    goods = _require_list(depot_goods, "depot goods")
    buy_list = _require_list(buy, "buy list")
    race_norm = _normalise_race(race) if race is not None else None
    all_appraised = _require_bool(all_appraised, "all_appraised")
    values = _require_dict(buy_values, "buy_values") \
        if buy_values is not None else {}

    sell = build_sell_list(st, goods, race=race_norm)
    ranked = list(sell["sell"])
    refusals: list[str] = []
    if not ranked:
        refusals.append("no surplus goods at the depot to offer")
    for entry in sell["never_sell"]:
        refusals.append(f"{entry['name']}: "
                        + "; ".join(entry["reasons"]))

    # Take side: the top of the buy list, priced from the
    # live values. An unpriced buy item cannot be taken —
    # it is deferred, not guessed.
    take: list[dict[str, Any]] = []
    take_value = 0
    for entry in buy_list:
        entry = _require_dict(entry, "buy-list entry")
        name = _require_str(entry.get("item"), "buy item")
        want = _require_int(entry.get("want"), "buy want")
        value = values.get(name)
        if value is None:
            refusals.append(f"{name}: no live value — cannot be "
                            "priced, deferred from this offer")
            continue
        value = _require_number(value, f"value of {name!r}")
        take.append({"item": name, "want": want,
                     "value_per_unit": value,
                     "value": want * value})
        take_value += want * value

    # Offer side: the lowest value-density surplus goods
    # first (the fort keeps its best goods). Cover the take
    # value times 1.5, so the merchant makes its 50 percent.
    offer: list[dict[str, Any]] = []
    offer_value = 0
    needed = take_value * TRADE_GOODS_TARGET_MULTIPLIER
    for good in sorted(ranked, key=lambda g: (g["density"],
                                              g["name"])):
        if offer_value >= needed:
            break
        offer.append({"name": good["name"],
                      "count": good["count"],
                      "value": good["value"],
                      "density": good["density"]})
        offer_value += good["value"] * good["count"]

    # Shrink the take to what the offer can buy, highest
    # rank first. The take list is already ranked, so drop
    # from the bottom.
    while take and offer_value < take_value * \
            TRADE_GOODS_TARGET_MULTIPLIER:
        dropped = take.pop()
        take_value -= dropped["value"]
        refusals.append(f"{dropped['item']}: dropped from the "
                        "take — the depot goods cannot cover it "
                        "with the merchant's margin")

    profit_pct: float | None = None
    verdict: dict[str, Any] | None = None
    if take_value > 0 and offer_value > 0:
        profit_pct = round((offer_value - take_value)
                           / take_value * 100, 1)
        verdict = profit_verdict(profit_pct, all_appraised)
    elif take and offer_value == 0:
        refusals.append("no surplus goods at the depot to offer")
    elif not take:
        refusals.append("nothing to take: the buy list is empty "
                        "or unpriced")

    if offer and take and verdict is not None:
        summary = (f"offer {offer_value:g} for take "
                   f"{take_value:g} (profit {profit_pct}%: "
                   f"{verdict['verdict']})")
    elif offer and take:
        summary = (f"offer {offer_value:g} for take "
                   f"{take_value:g} (profit unjudged: no live "
                   "values)")
    else:
        summary = "no offer: " + "; ".join(refusals) \
            if refusals else "no offer"
    return {"offer": offer, "take": take,
            "offer_value": offer_value, "take_value": take_value,
            "profit_pct": profit_pct, "verdict": verdict,
            "refusals": refusals, "summary": summary}


def trade_steps(offer: Any, *, caravan: Any = None,
                focus: Any = None, offer_approved: Any = False,
                programmatic_route_proven: Any = False,
                seize_requested: Any = False,
                all_appraised: Any = False) -> dict[str, Any]:
    """The step sequence for a trade (§8.4, §10.1).

    ``offer`` is a :func:`build_offer` result. ``caravan`` is
    a :func:`trade_screen.describe_caravan` result (or None).
    ``focus`` is the current focus string. ``offer_approved``
    is whether the agent approved this named offer.
    ``programmatic_route_proven`` is whether the live probe
    (R2-5 step 2) proved a programmatic route for the trade
    screen. ``seize_requested`` is whether a seize was asked
    for. ``all_appraised`` is whether every selected item's
    value is known accurately (the broker's Appraisal skill).

    Returns ``{"steps": [...], "outcome": "refuse" |
    "human_confirm" | "execute" | "not_trade_screen",
    "summary": str}``. The steps are, in order: propose the
    offer, check the profit, then the gate from
    :func:`trade_screen.route_for`. The confirm step is
    game-committing: it appears only on ``"execute"``, and
    the caller logs the full offer before and after feeding.
    Seize is refused on every path, before anything else —
    it is never a step.
    """
    off = _require_dict(offer, "offer")
    offer_approved = _require_bool(offer_approved, "offer_approved")
    programmatic_route_proven = _require_bool(
        programmatic_route_proven, "programmatic_route_proven")
    seize_requested = _require_bool(seize_requested,
                                    "seize_requested")
    all_appraised = _require_bool(all_appraised, "all_appraised")
    if caravan is not None:
        caravan = _require_dict(caravan, "caravan")

    steps: list[dict[str, Any]] = [
        {"step": "propose", "offer": off.get("offer"),
         "take": off.get("take"),
         "summary": off.get("summary", "offer proposed")},
    ]
    profit_pct = off.get("profit_pct")
    if profit_pct is not None:
        verdict = profit_verdict(profit_pct, all_appraised)
        steps.append({"step": "profit_check",
                      "profit_pct": profit_pct,
                      "verdict": verdict["verdict"],
                      "color": verdict["color"],
                      "summary": verdict["reason"]})
    else:
        steps.append({"step": "profit_check",
                      "profit_pct": None,
                      "verdict": None, "color": None,
                      "summary": "profit unjudged: a side has no "
                                 "live value"})

    if seize_requested:
        steps.append({"step": "refuse",
                      "reason": "seizing is never done: it makes "
                                "the merchant leave at once, hurts "
                                "relations, and marks the goods"})
        return {"steps": steps, "outcome": "refuse",
                "summary": "trade refused: seize requested"}

    route = route_for(focus, caravan=caravan,
                      offer_approved=offer_approved,
                      programmatic_route_proven=(
                          programmatic_route_proven),
                      seize_requested=False)
    action = route["action"]
    if action == "not_trade_screen":
        steps.append({"step": "no_screen",
                      "reason": route["reason"]})
        return {"steps": steps, "outcome": "not_trade_screen",
                "summary": route["reason"]}
    if action == "refuse":
        steps.append({"step": "refuse", "reason": route["reason"]})
        return {"steps": steps, "outcome": "refuse",
                "summary": route["reason"]}
    if action == "human_confirm":
        steps.append({"step": "human_confirm",
                      "reason": route["reason"]})
        return {"steps": steps, "outcome": "human_confirm",
                "summary": route["reason"]}
    steps.append({"step": "confirm",
                  "feed_keys": route.get("feed_keys"),
                  "note": "log the full offer before and after "
                          "feeding; the confirm is game-committing"})
    return {"steps": steps, "outcome": "execute",
            "summary": route["reason"]}

# -- trade agreement (TRADING.md §2.4, §8.3) ------------------------------

#: Default cap on agreement request types (see the module
#: docstring). The caravan loads up to four items of EACH
#: requested type first; the cap is on types, not items.
AGREEMENT_MAX_REQUESTS = 4


def plan_agreement(buy: Any, *, race: Any = None,
                   max_requests: Any = AGREEMENT_MAX_REQUESTS
                   ) -> dict[str, Any]:
    """Plan the trade agreement's requests (§2.4).

    ``buy`` is the ranked buy list (``build_buy_list``
    output, or its ``buy`` list — either shape is
    accepted). ``race`` is the civilization's race (the
    liaison arrives with the dwarven caravan; human
    civilizations may send a treasurer). ``max_requests``
    caps the requested types.

    Returns ``{"requests": [...], "warnings": [...],
    "summary": str}``. Requests are the top buy-list items
    the fort cannot get another way (unblocking and
    scarcity first) — requesting an item makes it more
    expensive to buy (§2.4), so the fort requests only
    what it cannot produce locally. A survival item (food,
    wood, cloth) in the requests is a warning, not a
    refusal: it is a bad request, and the caller should
    drop it. The agreement also carries the prices the
    civilization will pay for the fort's goods; those come
    from the negotiation itself, so they are not planned
    here — :func:`agreement_record` carries them once
    made.
    """
    if isinstance(buy, dict):
        buy = buy.get("buy")
    buy_list = _require_list(buy, "buy list")
    race_norm = _normalise_race(race) if race is not None else "dwarf"
    max_requests = _require_int(max_requests, "max_requests")
    if max_requests < 0:
        raise ValueError("max_requests must be >= 0, "
                         f"got {max_requests}")

    factor_order = {"unblocking": 0, "scarcity": 1,
                    "survival": 2, "value_density": 3}
    # Stable sort by factor only: the buy list arrives
    # already ranked (factor, then shortfall, then name),
    # and the sort must keep that order inside a factor.
    ranked = sorted(
        buy_list,
        key=lambda e: factor_order.get(
            _require_dict(e, "buy-list entry").get(
                "rank_factor", "value_density"), 3))
    requests: list[dict[str, Any]] = []
    warnings: list[str] = []
    for entry in ranked:
        if len(requests) >= max_requests:
            break
        entry = _require_dict(entry, "buy-list entry")
        name = _require_str(entry.get("item"), "buy item")
        factor = entry.get("rank_factor")
        requests.append({"item": name, "want": _require_int(
            entry.get("want"), "buy want"),
            "reason": _require_str(entry.get("reason"),
                                   "buy reason")})
        if factor == "survival":
            warnings.append(f"{name}: a survival item — "
                            "requesting it makes it more "
                            "expensive to buy, and the fort can "
                            "produce it locally; drop it unless "
                            "the fort is out of time")
    if requests:
        summary = (f"agreement requests {len(requests)} items "
                   f"for the {race_norm} caravan: "
                   + ", ".join(r["item"] for r in requests))
    else:
        summary = "agreement requests nothing: the buy list is empty"
    if warnings:
        summary += f"; {len(warnings)} warning(s)"
    return {"requests": requests, "warnings": warnings,
            "summary": summary}


def agreement_presentation(plan: Any, *, race: Any = None,
                           max_shown: Any = AGREEMENT_MAX_REQUESTS
                           ) -> dict[str, Any]:
    """The agent-facing presentation of a planned agreement (§8.3).

    ``plan`` is :func:`plan_agreement`'s result, or None when the
    buy list is not computed yet. ``race`` is the civilization's
    race (the liaison arrives with the dwarven caravan).

    The meeting itself is a game-committing modal: the agent picks
    named options, and the harness never chooses for it. Returns
    ``{"ready": bool, "race": str, "requests": [...], "warnings":
    [...], "headline": str, "options": [{option, reason}],
    "recommendation": str, "summary": str}``.

    The options are the only choices the agent gets, and each says
    what it costs:

    * ``accept_plan`` — enter the meeting and request the planned
      items (the liaison records the agreement either way).
    * ``request_fewer`` — request only the top half; every request
      raises that item's price for the fort (§2.4).
    * ``drop_warned_items`` — present only when a warning fired (a
      survival item in the requests); the fort can make those
      itself, so they are the ones to drop.
    * ``skip_agreement`` — request nothing. The agreement is still
      recorded; the fort asks for nothing this year.
    * ``surface_without_plan`` — only when there is no plan at all
      (the buy list is uncomputed); the meeting can still be
      surfaced, but the fort has nothing to ask for.

    A malformed plan (a request without an item, want or reason)
    raises ValueError — a presentation built on a broken plan would
    put made-up numbers in front of the agent.
    """
    race_norm = _normalise_race(race) if race is not None else "dwarf"
    max_shown = _require_int(max_shown, "max_shown")
    if max_shown < 1:
        raise ValueError(f"max_shown must be >= 1, got {max_shown}")
    if plan is None:
        headline = ("trade agreement: no plan yet (the buy list is "
                    "not computed), so there is nothing to request")
        return {
            "ready": False, "race": race_norm,
            "requests": [], "warnings": [],
            "headline": headline,
            "options": [{
                "option": "surface_without_plan",
                "reason": ("the meeting can be surfaced anyway; the "
                           "liaison draws up the agreement and the "
                           "fort requests nothing it planned"),
            }],
            "recommendation": "surface_without_plan",
            "summary": ("agreement not planned: surface the meeting "
                        "without requests"),
        }
    try:
        agr = _require_dict(plan, "agreement plan")
        raw = _require_list(agr.get("requests"),
                            "agreement requests")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"agreement plan is malformed: {exc}") from exc
    requests: list[dict[str, Any]] = []
    seen_items: set[str] = set()
    for i, req in enumerate(raw):
        req = _require_dict(req, f"agreement request {i}")
        try:
            item = _require_str(req.get("item"),
                                "agreement request item")
            want = _require_int(req.get("want"),
                                "agreement request want")
            reason = _require_str(req.get("reason"),
                                  "agreement request reason")
            if not item.strip():
                raise ValueError("agreement request item is empty")
            if want < 1:
                raise ValueError(
                    f"agreement request want must be >= 1, "
                    f"got {want}")
            if item in seen_items:
                raise ValueError(
                    f"agreement requests {item!r} twice")
            seen_items.add(item)
            requests.append({"item": item, "want": want,
                             "reason": reason})
        except (TypeError, ValueError) as exc:
            # One error type for a broken plan: a presentation
            # built on it would put made-up numbers in front of
            # the agent.
            raise ValueError(
                f"agreement plan is malformed: {exc}") from exc
    raw_warnings = agr.get("warnings")
    if raw_warnings is None:
        raw_warnings = []
    if not isinstance(raw_warnings, list) or any(
            not isinstance(w, str) for w in raw_warnings):
        # A bare string here used to iterate into one warning per
        # character; warnings are a list of strings or malformed.
        raise ValueError(
            "agreement plan is malformed: warnings must be a list "
            "of strings")
    warnings = list(raw_warnings)
    shown = requests[:max_shown]
    if not requests:
        headline = (f"trade agreement with the {race_norm} caravan: "
                    "request nothing (the buy list is empty)")
        options = [{
            "option": "accept_plan",
            "reason": ("enter the meeting and request nothing: the "
                       "liaison still records the agreement"),
        }]
    else:
        items = ", ".join(r["item"] for r in shown)
        headline = (f"trade agreement with the {race_norm} caravan: "
                    f"request {len(requests)} item(s) — {items}")
        if len(requests) > len(shown):
            headline += f" (+{len(requests) - len(shown)} more)"
        if warnings:
            headline += f"; {len(warnings)} warning(s)"
        options = []
        if warnings:
            options.append({
                "option": "drop_warned_items",
                "reason": ("drop the warned survival items first: the "
                           "fort can make them itself and a request "
                           "raises their price — "
                           + warnings[0]),
            })
        options.append({
            "option": "accept_plan",
            "reason": (f"enter the meeting and request {len(requests)} "
                       f"item(s): {items}"),
        })
        fewer = max(1, len(requests) // 2)
        options.append({
            "option": "request_fewer",
            "reason": (f"request only the top {fewer}: every request "
                       "raises that item's price for the fort"),
        })
        options.append({
            "option": "skip_agreement",
            "reason": ("request nothing: the agreement is still "
                       "recorded and the fort asks for nothing "
                       "this year"),
        })
    recommendation = options[0]["option"]
    summary = (headline + "; options: "
               + " / ".join(o["option"] for o in options)
               + f"; recommendation: {recommendation}")
    return {"ready": True, "race": race_norm, "requests": requests,
            "warnings": warnings, "headline": headline,
            "options": options, "recommendation": recommendation,
            "summary": summary}


def agreement_record(agreement: Any, *, tick: Any, year: Any,
                     season: Any, civ: Any, race: Any = None
                     ) -> dict[str, Any]:
    """The journal/history record for a made agreement (§8.3).

    ``agreement`` is a :func:`plan_agreement` result plus the
    negotiation's outcome: ``civ_prices`` (what the
    civilization will pay for the fort's goods, from the
    negotiation — the liaison names them). The record is
    written the moment the agreement is made, because the
    game clears the agreement when the next liaison appears
    (§2.4) — if it is not recorded now, the information is
    lost. Returns the JSON-serialisable record the daemon
    writes to the journal and the fortress history.
    """
    agr = _require_dict(agreement, "agreement")
    tick = _require_int(tick, "tick")
    year = _require_int(year, "year")
    season = _require_str(season, "season")
    civ = _require_str(civ, "civ")
    race_norm = _normalise_race(race) if race is not None else "dwarf"
    requests = _require_list(agr.get("requests"), "agreement requests")
    for i, req in enumerate(requests):
        req = _require_dict(req, f"agreement request {i}")
        _require_str(req.get("item"), f"request {i} item")
        _require_int(req.get("want"), f"request {i} want")
    civ_prices = agr.get("civ_prices")
    if civ_prices is not None:
        civ_prices = _require_dict(civ_prices, "civ_prices")
        for name, price in civ_prices.items():
            _require_number(price, f"civ price for {name!r}")
    return {
        "kind": "trade_agreement",
        "tick": tick, "year": year, "season": season,
        "civ": civ, "race": race_norm,
        "requests": requests,
        "civ_prices": civ_prices or {},
        "summary": (f"trade agreement with {civ} ({race_norm}), "
                    f"year {year} {season}: requests "
                    + (", ".join(r["item"] for r in requests)
                       if requests else "nothing")),
    }


# -- liaison meeting (TRADING.md §2.4, §8.3) ------------------------------
# The meeting is handled programmatically (dialogs.py:
# resolve_topicmeeting jumps the dipscript to its farewell
# step, proven live 2026-11-27). The standing rule (GOAL.md
# item 17) is that once trade exists, the meeting is surfaced
# to the agent instead of auto-ended — because a fort with a
# depot can use the trade agreement. Until trade exists, the
# dipscript jump stays the default: the meeting freezes the
# clock and there is nothing to gain from it.

#: Liaison meeting focus prefix (dialogs.py allowlist).
LIAISON_FOCUS_PREFIX = "topicmeeting"

#: Attested liaison sub-states: the peek view, and the
#: agreement negotiation screen (named in dialogs.py).
#: The sub-state is the part after the "topicmeeting"
#: prefix (see describe_liaison_meeting).
LIAISON_SUBSTATES: dict[str, str] = {
    "topicmeeting": "peek view — the liaison is in conversation",
    "takerequests": "agreement negotiation — the liaison is "
                    "drawing up the trade agreement",
}


def describe_liaison_meeting(focus: Any, *, has_depot: Any,
                             leader_available: Any = True,
                             fort_qualifies_promotion: Any = False
                             ) -> dict[str, Any]:
    """Detect and name a liaison meeting, and its options.

    ``focus`` is the current focus string. ``has_depot`` is
    whether the fort has a trade depot. ``leader_available``
    is whether the expedition leader / mayor / noble the
    liaison meets is alive and present (if the leader is
    replaced, killed, or taken by a strange mood, the
    liaison may leave unhappy and no agreement is made).
    ``fort_qualifies_promotion`` is whether the fort
    qualifies for a noble promotion (baron, then count,
    then duke — granted only if the liaison leaves the map
    alive).

    Returns ``{"is_meeting": bool, "substate": str | None,
    "wants": [...], "options": [...], "recommendation": str,
    "summary": str}``. ``wants`` names what the liaison is
    here for: the agreement, and the promotion when the
    fort qualifies. ``options`` are the named responses:
    surface the meeting to the agent (when a depot exists),
    or end it with the proven dipscript jump
    (``resolve_topicmeeting``) when there is nothing to
    gain. Plain screen.dismiss is never an option: the game
    re-creates the meeting screen every tick. An unattested
    sub-state is named, never assumed.
    """
    has_depot = _require_bool(has_depot, "has_depot")
    leader_available = _require_bool(leader_available,
                                     "leader_available")
    fort_qualifies_promotion = _require_bool(
        fort_qualifies_promotion, "fort_qualifies_promotion")
    if not isinstance(focus, str) or not focus.startswith(
            LIAISON_FOCUS_PREFIX):
        return {"is_meeting": False, "substate": None,
                "wants": [], "options": [],
                "recommendation": "no liaison meeting",
                "summary": "no liaison meeting "
                           f"(focus {focus!r})"}
    rest = focus[len(LIAISON_FOCUS_PREFIX):]
    # The sub-state follows the prefix after "/" or "_"
    # (both are attested: "topicmeeting/..." and
    # "topicmeeting_takerequests"). A bare "topicmeeting"
    # is the peek view.
    substate = rest.lstrip("/_") or "topicmeeting"
    sub_desc = LIAISON_SUBSTATES.get(substate)
    if sub_desc is None:
        sub_desc = f"unattested liaison sub-state {substate!r}"

    wants: list[str] = ["share news"]
    if has_depot and leader_available:
        wants.append("draw up the trade agreement")
    if fort_qualifies_promotion:
        wants.append("grant a noble promotion (baron, count, or "
                     "duke — only if the liaison leaves alive)")

    options: list[dict[str, Any]] = []
    if has_depot and leader_available:
        options.append({
            "option": "surface_to_agent",
            "reason": "the fort has a depot and a leader: the "
                      "agent chooses the agreement requests",
        })
    else:
        why = ("no depot" if not has_depot
               else "the leader is unavailable")
        options.append({
            "option": "end_meeting",
            "reason": f"{why}: nothing to gain from the meeting "
                      "and it freezes the clock — end it with the "
                      "proven dipscript jump "
                      "(resolve_topicmeeting), never plain "
                      "screen.dismiss (the game re-creates the "
                      "screen every tick)",
        })
    if not leader_available:
        options.append({
            "option": "no_agreement",
            "reason": "the leader is replaced, killed, or in a "
                      "strange mood: the liaison may leave "
                      "unhappy and no agreement is made",
        })

    recommendation = options[0]["option"]
    summary = (f"liaison meeting ({sub_desc}): wants "
               + ", ".join(wants)
               + f"; recommendation: {recommendation}")
    return {"is_meeting": True, "substate": substate,
            "wants": wants, "options": options,
            "recommendation": recommendation,
            "summary": summary}


# -- animals (TRADING.md §7) ----------------------------------------------
# Prerequisite (named, not hidden): the units section emits
# animals only as a count today. These functions take
# named-animal dicts; the observation fix is in docs/integrations/INTEGRATION.md.

#: Animal roles the buy/sell rules know (§7.1-7.3).
ANIMAL_ROLES = frozenset({
    "milk", "wool", "eggs", "war", "pack", "exotic", "other",
})


def animal_buy_ok(animal: Any, state: Any) -> dict[str, Any]:
    """Is this animal buyable — can the fort keep it (§7.2)?

    ``animal`` is ``{"kind": str, "role": str, "sex": str |
    None, "is_breeding_pair": bool}`` (role in
    :data:`ANIMAL_ROLES`). ``state`` is ``{"pasture_exists":
    bool, "nest_boxes": int, "grazer_food": bool,
    "has_handler": bool, "hauling_shortage": bool}``.
    A purchase is refused unless the fort can keep the
    animal: grazers need a pasture and food, layers need
    nest boxes, exotics need a pasture and a handler, pack
    animals need a hauling shortage the harness can name.
    War dogs need no pasture. Returns ``{"allowed": bool,
    "reasons": [...], "summary": str}``.
    """
    a = _require_dict(animal, "animal")
    st = _require_dict(state, "animal state")
    kind = _require_str(a.get("kind"), "animal kind")
    role = a.get("role")
    if role is not None:
        role = _require_str(role, "animal role")
        if role not in ANIMAL_ROLES:
            raise ValueError(f"unknown animal role {role!r} "
                             f"(choose from {sorted(ANIMAL_ROLES)})")
    reasons: list[str] = []
    if role in ("milk", "wool", "exotic"):
        if not _require_bool(st.get("pasture_exists", False),
                             "pasture_exists"):
            reasons.append("no pasture: buying a grazer into a "
                           "fort with no pasture is how animals "
                           "starve")
        if not _require_bool(st.get("grazer_food", False),
                             "grazer_food"):
            reasons.append("no food for grazers")
    if role == "eggs":
        boxes = st.get("nest_boxes")
        if boxes is None:
            reasons.append("nest box state unknown: cannot verify "
                           "layers can be housed")
        elif _require_int(boxes, "nest_boxes") < 1:
            reasons.append("no nest boxes for egg layers")
    if role == "exotic":
        if not _require_bool(st.get("has_handler", False),
                             "has_handler"):
            reasons.append("no handler to spare for an exotic "
                           "animal")
    if role == "pack":
        if not _require_bool(st.get("hauling_shortage", False),
                             "hauling_shortage"):
            reasons.append("no hauling shortage the harness can "
                           "name: pack animals only when the fort "
                           "has one")
    if role == "other":
        reasons.append("role 'other': the buy list ranks animals "
                       "by what they produce or do, not as pets")
    if reasons:
        return {"allowed": False, "reasons": reasons,
                "summary": f"do not buy the {kind}: "
                           + "; ".join(reasons)}
    return {"allowed": True, "reasons": [],
            "summary": f"the {kind} can be kept: pasture, food, "
                       "and housing check out"}


def animal_sell_ok(animal: Any, state: Any, *,
                   race: Any = None) -> dict[str, Any]:
    """Is this animal sellable (§7.3)?

    ``animal`` is ``{"kind": str, "role": str, "sex": str |
    None, "is_breeding_pair": bool, "is_war_dog": bool,
    "is_breeding_stock": bool, "cage_material": str |
    None}``. ``state`` is ``{"can_feed": bool, "can_house":
    bool}``. ``race`` is the caravan's race (the cage
    material matters for elves: a wooden cage holding an
    acceptable animal is refused if the cage itself is
    offered).

    Returns ``{"allowed": bool, "reasons": [...],
    "summary": str}``. Never sold: the breeding pair, the
    fort's war dogs, its milk and wool breeding stock.
    Sold: the surplus of a breeding line, animals the fort
    cannot feed or house, untrainable non-producers that
    only eat.
    """
    a = _require_dict(animal, "animal")
    st = _require_dict(state, "animal state")
    kind = _require_str(a.get("kind"), "animal kind")
    role = a.get("role")
    if role is not None:
        role = _require_str(role, "animal role")
        if role not in ANIMAL_ROLES:
            raise ValueError(f"unknown animal role {role!r} "
                             f"(choose from {sorted(ANIMAL_ROLES)})")
    race_norm = _normalise_race(race) if race is not None else None
    reasons: list[str] = []
    if _require_bool(a.get("is_breeding_pair", False),
                     "is_breeding_pair"):
        reasons.append("the breeding pair is never sold")
    if _require_bool(a.get("is_war_dog", False), "is_war_dog"):
        reasons.append("the fort's war dogs are never sold")
    if _require_bool(a.get("is_breeding_stock", False),
                     "is_breeding_stock"):
        reasons.append("milk and wool breeding stock is never sold")
    if race_norm == "elf":
        cage = a.get("cage_material")
        if cage is not None:
            cage = _require_str(cage, "cage_material")
            allowed, why = elf_offer_allowed(
                {"material": cage, "category": None,
                 "contains_banned": False,
                 "container_material": None})
            if not allowed:
                reasons.append(f"cage material: {why}")
    if not reasons:
        can_feed = _require_bool(st.get("can_feed", True),
                                 "can_feed")
        can_house = _require_bool(st.get("can_house", True),
                                  "can_house")
        if not can_feed or not can_house:
            reasons.append("the fort cannot feed or house it: "
                           "sell rather than let it starve")
    if reasons:
        return {"allowed": False, "reasons": reasons,
                "summary": f"do not sell the {kind}: "
                           + "; ".join(reasons)}
    return {"allowed": True, "reasons": [],
            "summary": f"the {kind} is surplus: sellable"}


def animal_purchase_verified(animal_id: Any, units: Any
                             ) -> dict[str, Any]:
    """Verify a purchased animal is actually owned and usable
    (§7.3, Bug 10162).

    ``animal_id`` is the bought animal's unit id.
    ``units`` is the units list (each a dict with ``id`` and
    ``owned``). The wiki reports bought animals do not always
    become available for use; the harness verifies each
    purchase instead of assuming the trade worked. Returns
    ``{"verified": bool, "reason": str}``.
    """
    animal_id = _require_int(animal_id, "animal_id")
    unit_list = _require_list(units, "units")
    for unit in unit_list:
        unit = _require_dict(unit, "unit")
        if unit.get("id") == animal_id:
            if unit.get("owned") is True:
                return {"verified": True,
                        "reason": f"animal {animal_id} is owned "
                                  "and usable"}
            return {"verified": False,
                    "reason": f"animal {animal_id} is present but "
                              "not owned (Bug 10162: bought "
                              "animals do not always become "
                              "usable)"}
    return {"verified": False,
            "reason": f"animal {animal_id} is not in the units "
                      "list after the trade"}


# -- caravan calendar (TRADING.md §2.1) ------------------------------------

#: Race by season (§2.1). No race trades in winter by default.
CARAVAN_CALENDAR: dict[str, str] = {
    "spring": "elf",
    "summer": "human",
    "autumn": "dwarf",
    "winter": "none",
}


def next_caravan(season: Any) -> dict[str, Any]:
    """Which caravan comes in this season (§2.1).

    ``season`` is ``"spring"`` / ``"summer"`` / ``"autumn"``
    / ``"winter"`` (any case). Returns ``{"race": "elf" |
    "dwarf" | "human" | "none", "season": str, "summary":
    str}``. Elves in spring, humans in summer, dwarves in
    autumn, none in winter. A fortress founded in spring
    will almost certainly see only the dwarven caravan in
    its first year.
    """
    season = _require_str(season, "season").strip().lower()
    if season not in CARAVAN_CALENDAR:
        raise ValueError(f"unknown season {season!r} (spring, "
                         "summer, autumn, winter)")
    race = CARAVAN_CALENDAR[season]
    if race == "none":
        summary = "no caravan trades in winter"
    else:
        summary = f"the {race} caravan trades in {season}"
    return {"race": race, "season": season, "summary": summary}


def caravan_days_remaining(time_remaining_ticks: Any) -> int:
    """Days a caravan has left, from ``time_remaining`` ticks.

    The wiki figure (§2.1: 30,000-40,000 ticks is 25-33
    days) gives 1200 ticks/day. The trade-screen module
    flags the conflict: DFHack's caravan.lua prints days as
    ``time_remaining / 120``. Do not trust either divisor
    until the live probe settles it — this function reports
    the wiki figure and the caller compares it against the
    known arrival/departure window.
    """
    ticks = _require_int(time_remaining_ticks,
                         "time_remaining_ticks")
    if ticks < 0:
        raise ValueError("time_remaining_ticks must be >= 0, "
                         f"got {ticks}")
    return ticks // 1200


# -- model presentation (TRADING.md §13) -----------------------------------
# The snapshot stays an index: counts, exceptions, and diffs
# only. Three lines, capped — the buy list names 3 items,
# never the whole table. The full detail is behind the query
# route (GET /v1/trading, UNVERIFIED — the route does not
# exist yet; until it does, the same detail is behind
# /v1/stocks, /v1/wealth, and /v1/buildings).

#: Maximum buy-list items in the snapshot Trade section.
SNAPSHOT_BUY_MAX = 3


def trade_snapshot_lines(state: Any, *, buy: Any = None,
                         sell: Any = None,
                         caravan: Any = None,
                         broker: Any = None,
                         depot_plan: Any = None,
                         agreement: Any = None) -> list[str]:
    """The snapshot Trade section (§13.1), three lines.

    ``state`` is the observe state (``buildings`` for the
    depot). ``buy`` is the ranked buy list (or None when
    uncomputed). ``sell`` is the sell list (or None).
    ``caravan`` is a :func:`trade_screen.describe_caravan`
    result (or None when no caravan is present).
    ``broker`` is the broker's name (or None when none is
    appointed). ``depot_plan`` is the ``trading.plan_depot``
    result from the daemon's depot derivation (or None when
    no plan exists — the line then names why, never a guess).
    ``agreement`` is the ``trading.agreement_presentation``
    result from the trading cache (or None when there is no
    liaison plan to present); it adds a fourth line with the
    planned requests and the named options — the section stays
    three lines when no agreement is planned.

    Line 1 names the depot, the caravan, and the broker. A
    missing depot is an exception, not a blank: the line
    names the fix — and when a depot plan exists it names
    the planned site (buildable) or the refusal (not
    buildable), so the model sees the derivation's verdict.
    Line 2 names the top three buy-list
    items with quantity wanted and in stock. Line 3 names
    how many trade goods are ready and their total computed
    value, capped at one clause. At 7 dwarves the section
    is about 54 tokens by the accountant's rate; at 50
    dwarves with a depot, a broker, and a caravan present
    it is about 126 — it does not grow with population, the
    size of the buy list, or the number of goods in the
    trade stockpile.
    """
    st = _require_dict(state, "state")
    buildings = _building_list(st)
    depots = [b for b in buildings
              if isinstance(b, dict) and b.get("type") == "TradeDepot"]
    if depots:
        depot_line = f"depot #{depots[0].get('id')}"
    else:
        depot_line = ("no depot. Build one: wagon-accessible, "
                      "near the stockpiles")
        if isinstance(depot_plan, dict):
            site = depot_plan.get("site")
            if depot_plan.get("buildable") and isinstance(site, dict):
                pos = site.get("pos")
                path = site.get("wagon_path_length")
                depot_line += (f" Plan: buildable at {pos}"
                               + (f" (wagon path {path})"
                                  if isinstance(path, (int, float))
                                  else ""))
            else:
                summary = depot_plan.get("summary")
                depot_line += (f" Plan refused: {summary}"
                               if isinstance(summary, str) and summary
                               else " Plan refused.")
    if caravan is not None:
        car = _require_dict(caravan, "caravan")
        caravan_line = car.get("summary", "caravan present")
    else:
        caravan_line = "no caravan"
    if broker is not None:
        broker = _require_str(broker, "broker")
        broker_line = f"broker: {broker}"
    else:
        broker_line = "broker: none appointed"
    line1 = f"Trade: {depot_line}. {caravan_line}. {broker_line}."

    if buy is not None:
        buy_list = _require_list(buy, "buy list")
        if buy_list:
            parts = []
            for entry in buy_list[:SNAPSHOT_BUY_MAX]:
                entry = _require_dict(entry, "buy-list entry")
                name = _require_str(entry.get("item"), "buy item")
                want = _require_int(entry.get("want"), "buy want")
                have = entry.get("have")
                have_word = (str(have) if have is not None
                             else "?")
                parts.append(f"{name} {want} "
                             f"({have_word} in stock)")
            line2 = "Buy: " + ", ".join(parts) + "."
        else:
            line2 = "Buy: nothing wanted."
    else:
        line2 = "Buy: uncomputed."

    if sell is not None:
        sell_list = _require_list(sell, "sell list")
        total = 0
        for entry in sell_list:
            entry = _require_dict(entry, "sell-list entry")
            value = _require_number(entry.get("value"),
                                    "sell value")
            count = _require_int(entry.get("count"), "sell count")
            total += value * count
        if sell_list:
            line3 = (f"Sell: {len(sell_list)} trade goods ready, "
                     f"value {total:g}.")
        else:
            line3 = ("Sell: 0 trade goods ready. Cheapest fix: "
                     "queue stone mugs at the craftsdwarf's "
                     "workshop.")
    else:
        line3 = "Sell: uncomputed."
    lines = [line1, line2, line3]
    if agreement is not None:
        agr = _require_dict(agreement, "agreement presentation")
        headline = _require_str(agr.get("headline"),
                               "agreement headline")
        options = [o.get("option") for o in agr.get("options") or []
                   if isinstance(o, dict) and o.get("option")]
        lines.append("Agreement: " + headline
                     + ". Options: " + ", ".join(options) + ".")
    return lines
