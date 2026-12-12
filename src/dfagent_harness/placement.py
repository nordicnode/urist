"""Placement: verified-free sites for anything that needs placing.

Mikey's directive (2026-11-26): the model must know exactly where
it can and cannot place things, because that only gets more important
as the fort grows. The harness computes verified-free sites and the
model never guesses coordinates. A build failure names a verified
alternative site — never just "gather the blocker or move", but
WHERE to move.

Design principle (Mikey, voice call): ROBUSTNESS AND INFORMATION
DENSITY — as much information as possible without overloading. The
snapshot carries verified sites compactly (a few named options per
kind, with what makes each one good), not a dump of every free tile;
the full detail lives behind the query route (/v1/sites). Every
placement answer carries what the model needs to decide — the
verified sites, why each is good, what is blocked and why, and the
named alternative on a failure — and nothing it does not need. The
snapshot is an index, detail on demand, token budgets enforced
(30K target, 140K hard cap). If a check cannot be verified, say so
explicitly and fall back to the next-best check — never silently
drop it and never silently hand the model an unverified site.

One system for every kind (workshops, stockpiles, zones, training
grounds, traps, fortifications, rooms): a placement request names
the kind and size, the harness returns verified sites. The
verification adapts to the kind only in size and terrain; the
mechanism is the same five layers, all in probe_site.lua:

  1. Terrain: every tile FLOOR or PEBBLES (buildable).
  2. Occupancy: no stale building-occupancy flag (a deconstructed
     building's tiles stay unbuildable until cleared).
  3. Clear: no plants/shrubs, no units standing there.
  4. Overlap: no overlapping building. Stockpiles and zones ARE
     buildings (Stockpile / Civzone types), so this covers the
     stockpile/zone no-conflicting-overlap rule too.
  5. Reachability: dfhack.maps.canWalkBetween from the fort centre
     (the game's own pathfinder, verified live 2026-11-26) to the
     site centre. A site with no path is NOT a free site — the
     "Could not find path" construction suspension is the failure
     mode this closes. When no from-point is given, reachable is
     None (unchecked) and the site is NOT presented as verified.

Kinds covered by the finder (the size is the only per-kind input;
the creation route differs per kind and is documented in
PLACEMENT.md): workshop, stockpile, zone, farm_plot, furniture,
trap, room. Creation routes built so far: workshop (build_workshop),
stockpile (create_stockpile, constructBuilding abstract=true),
zone/civzone (create_zone, constructBuilding abstract=true).
Trap/room creation routes are still to come — their sites are
verified by this module, but no creation action exists yet.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from dfhack_rpc import DFHackClient

from .actions import _run_helper
from .sites import find_free_rects
from .spatial import ground_building_z, render_slice

__all__ = [
    "PLACEMENT_KINDS",
    "PLACEMENT_SUBTYPES",
    "PLACEMENT_WEIGHTS",
    "PLACEMENT_AFFINITY",
    "ScoreContext",
    "build_score_context",
    "default_size_for",
    "score_site",
    "find_sites",
    "verify_site",
    "format_compact",
    "site_why",
]

#: kind -> {default size (w, h), notes}. The size is the only
#: per-kind input to the finder; the verification layers are the
#: same for every kind (see the module docstring). Creation routes
#: live elsewhere (actions.py / act_stockpile.lua / act_zone.lua).
PLACEMENT_KINDS: dict[str, dict[str, Any]] = {
    "workshop": {
        "default_size": (3, 3),
        "notes": "3x3 workshop (Still, Carpenter's, Mason, Kitchen).",
    },
    "stockpile": {
        "default_size": (5, 5),
        "notes": "5x5 stockpile (food, wood, stone, refuse).",
    },
    "zone": {
        "default_size": (5, 5),
        "notes": "5x5 activity zone (meeting, pasture, bedroom, "
                 "dining, temple, barracks, archery).",
    },
    "farm_plot": {
        "default_size": (3, 3),
        "notes": "Farm plot (soil floor; size varies).",
    },
    "furniture": {
        "default_size": (1, 1),
        "notes": "1x1 furniture (bed, table, chair, door).",
    },
    "trap": {
        "default_size": (1, 1),
        "notes": "1x1 trap (weapon, cage, stonefall).",
    },
    "room": {
        "default_size": (3, 3),
        "notes": "Room floor area (bedroom, dining, office).",
    },
    "depot": {
        "default_size": (5, 5),
        "notes": "5x5 trade depot (TRADING.md §2.2). No subtypes: "
                 "the depot gates (wagon access, parking, inside, "
                 "edge distance) live in trading.depot_site_ok, not "
                 "in the placement scorer — find_sites only verifies "
                 "the rect is free and reachable.",
    },
}


def default_size_for(kind: str,
                     subtype: Optional[str]) -> tuple[int, int]:
    """The default footprint for a kind (+ subtype). A refuse
    stockpile is 3x3, not the stockpile 5x5: it needs open sky
    (§4.2) and a 5x5 open clearing is scarce near a forested fort
    (the main fort has no 5x5 open-sky rect within 20 tiles, so a
    5x5 refuse search returns nothing but refused indoor sites);
    a 3x3 fits where a 5x5 does not. Every other kind/subtype
    uses the kind's default size."""
    if kind == "stockpile" and subtype == "refuse":
        return (3, 3)
    return PLACEMENT_KINDS[kind]["default_size"]


#: kind -> legal subtypes (docs/SITE_SELECTION.md §5). The
#: subtype is what the light gate (farm_plot), the refuse gate
#: (stockpile), and the affinity rows need. Without a subtype every
#: subtype-dependent gate and factor is skipped and scores neutral.
#:
#: Two vocabularies in the design doc do not match the live game
#: (verified 2026-11-27 against STOCKPILE_CATEGORIES in actions.py
#: and ZONE_KINDS, both settings.flags names in 0.47.05-r8):
#:  - stockpile "barrel" / "seed" / "finished" are not flag names.
#:    A barrel stockpile is a furniture stockpile (barrels are
#:    furniture); a seed stockpile is a food stockpile (seeds are a
#:    food sub-vector, and the flags alone cannot distinguish it);
#:    "finished" is the finished_goods flag. The mapping below is
#:    the live equivalent, and unknown subtypes are a ValueError.
#:  - zone "bedroom" / "dining" / "temple" / "barracks" /
#:    "archery" are not zone kinds in 0.47.05 — bedrooms and dining
#:    rooms are ROOMS (designated from furniture), not zones. The
#:    live zone kinds are the ZONE_KINDS names; the doc's "meeting"
#:    and "pasture" map to meeting_area and pen_pasture. The room
#:    kind's subtypes (bedroom/dining/office) cover the rest.
#: Both the doc names and the live names are accepted here.
#: Workshop and furniture subtypes are also accepted (the doc
#: says phase 1 has none, but the affinity table's workshop rows
#: — Still wants barrels nearby, Carpenter wants wood — are dead
#: code without them; a caller that knows it is placing a Still
#: passes subtype="Still" and gets the right affinity).
PLACEMENT_SUBTYPES: dict[str, tuple[str, ...]] = {
    "workshop": ("Still", "Kitchen", "Carpenters", "Mason",
                 "Craftsdwarf", "Butcher"),
    "stockpile": ("food", "refuse", "wood", "stone", "barrel",
                  "seed", "finished"),
    "zone": ("meeting", "pasture", "meeting_area", "pen_pasture",
             "pit_pond", "hospital", "animal_training", "fishing",
             "garbage_dump", "gather", "clay", "sand",
             "water_source"),
    "room": ("bedroom", "dining", "office"),
    "farm_plot": ("subterranean", "above-ground"),
    "trap": ("cage", "weapon", "stonefall"),
    "furniture": ("bed", "table", "chair", "door"),
}

#: Subtype aliases to the live vocabulary (see above). A subtype
#: that is already a live name maps to itself.
SUBTYPE_ALIASES: dict[str, dict[str, str]] = {
    "stockpile": {"barrel": "furniture", "seed": "food",
                  "finished": "finished_goods"},
    "zone": {"meeting": "meeting_area", "pasture": "pen_pasture"},
}

#: Cavern biome names (df.biome_type). Soil in a cavern layer is
#: full yield; soil anywhere else is poor (-75%, wiki "Farming").
#: Used by the soil_quality factor.
CAVERN_BIOMES: frozenset[str] = frozenset({
    "SUBTERRANEAN_WATER", "SUBTERRANEAN_CHASM",
    "SUBTERRANEAN_LAVA",
})

#: The archer threat radius (wiki "Crossbow"): marksdwarves engage
#: to 20 tiles, 3D Manhattan (|dx|+|dy|+|dz|).
ARCHER_RADIUS = 20

#: Noise radii (wiki "Noise"): digging / woodcutting 8 tiles,
#: engraving / fortification carving 4. Noise is a cube: Chebyshev
#: distance in 3D. Phase 1 treats every workshop as radius 8.
NOISE_RADIUS_DIG = 8
NOISE_RADIUS_ENGRAVE = 4

#: Per-kind factor weights (docs/SITE_SELECTION.md §3.4). The doc
#: claims each row sums to 100; the stockpile row sums to 85 and
#: the furniture row to 80, so score_site() normalises by the
#: actual total instead of assuming 100 — the relative weights are
#: the doc's, the 0-100 scale is preserved. Zone subtypes split
#: the extras (see _zone_weights).
PLACEMENT_WEIGHTS: dict[str, dict[str, float]] = {
    "workshop": {"threat": 20, "shelter": 10, "adjacency": 25,
                 "traffic": 15, "z_fit": 10,
                 "industry_grouping": 20},
    "stockpile": {"threat": 20, "shelter": 10, "adjacency": 30,
                  "traffic": 15, "z_fit": 10},
    "zone": {"threat": 15, "shelter": 10, "adjacency": 25,
             "traffic": 15, "z_fit": 10},
    "farm_plot": {"threat": 25, "shelter": 5, "adjacency": 20,
                  "traffic": 10, "z_fit": 5,
                  "soil_quality": 15, "light_match": 20},
    "furniture": {"threat": 15, "shelter": 10, "adjacency": 30,
                  "traffic": 15, "z_fit": 10},
    "trap": {"shelter": 5, "adjacency": 10, "z_fit": 5,
             "path_position": 40, "door_stair": 25,
             "service_distance": 15},
    "room": {"threat": 20, "shelter": 10, "adjacency": 15,
             "z_fit": 10, "noise_distance": 20,
             "food_drink": 10, "workplace": 5, "enclosure": 5,
             "size_fit": 5},
}

#: Zone subtype extras (docs/SITE_SELECTION.md §3.4): the 25
#: "subtype extras" weight on top of the generic zone row.
#: meeting_area wants food/drink nearby and cover; pen_pasture
#: wants cover and scores traffic neutral (animals need to reach
#: it, dwarves should not have to cross it — the two pull in
#: opposite directions, so its traffic weight stays but the factor
#: is fixed at neutral; see _zone_weights). Other zone kinds use
#: the generic row.
ZONE_EXTRAS: dict[str, dict[str, float]] = {
    "meeting_area": {"food_drink": 15, "shelter": 10},
    "pen_pasture": {"shelter": 5},
}

#: The affinity table (docs/SITE_SELECTION.md §4.2): what each
#: kind/subtype wants to be near, and why (wiki "Stockpile
#: design"). (kind, subtype) -> [(target_kind, target_subtype,
#: max_distance)]. A target is a (kind, subtype) in the state: a
#: stockpile category, a workshop subtype, a zone kind, or a
#: building type such as the trade depot. "surface" and "entrance"
#: are pseudo-targets resolved by the scorer (z distance to the
#: surface level, distance to the planned entrance). A subtype of
#: None is the generic row for the kind.
#:
#: Notes on the live vocabulary (see PLACEMENT_SUBTYPES):
#: "stockpile:food-brewable" and "stockpile:food-cookable" are
#: food sub-vectors, not readable flags — they resolve to "food".
#: "building:trade_depot" is the TradeDepot building type.
#: Furniture affinity targets are same-type furniture buildings
#: (beds cluster with beds, tables with tables): rooms are
#: designations, not buildings, so the doc's "zone:bedroom" /
#: "zone:dining" targets do not exist in the state to resolve
#: against — the same-type proxy is the measurable equivalent.
PLACEMENT_AFFINITY: dict[
        tuple[str, Optional[str]],
        list[tuple[str, Optional[str], int]]] = {
    ("workshop", None): [("stockpile", "food", 25),
                         ("stockpile", "wood", 25),
                         ("stockpile", "stone", 25)],
    ("workshop", "Still"): [("stockpile", "furniture", 25),
                            ("stockpile", "food", 25)],
    ("workshop", "Kitchen"): [("stockpile", "food", 25)],
    ("workshop", "Carpenters"): [("stockpile", "wood", 25)],
    ("workshop", "Mason"): [("stockpile", "stone", 25)],
    ("workshop", "Craftsdwarf"): [("stockpile", "stone", 25),
                                  ("stockpile", "wood", 25)],
    ("workshop", "Butcher"): [("stockpile", "food", 25)],
    ("farm_plot", None): [("stockpile", "food", 25),
                          ("stockpile", "bars_blocks", 25)],
    ("stockpile", "food"): [("workshop", "Kitchen", 25),
                            ("workshop", "Still", 25),
                            ("zone", "meeting_area", 25)],
    ("stockpile", "refuse"): [],
    ("stockpile", "finished_goods"): [
        ("building", "TradeDepot", 25)],
    ("stockpile", "furniture"): [("workshop", "Still", 25)],
    ("stockpile", None): [("workshop", None, 25)],
    ("zone", "meeting_area"): [("stockpile", "food", 25),
                               ("workshop", "Still", 25)],
    ("zone", "pen_pasture"): [("surface", None, 25),
                              ("stockpile", "food", 25)],
    ("zone", None): [("stockpile", "food", 25)],
    ("room", "bedroom"): [("zone", "meeting_area", 25)],
    ("room", "dining"): [("stockpile", "food", 25)],
    ("room", None): [("stockpile", "food", 25)],
    ("furniture", "bed"): [("furniture", "bed", 25)],
    ("furniture", "table"): [("furniture", "table", 25),
                             ("furniture", "chair", 25)],
    ("furniture", "chair"): [("furniture", "table", 25)],
    ("furniture", "door"): [],
    ("furniture", None): [("furniture", None, 25)],
    ("trap", None): [("entrance", None, 25)],
}


def _dist(a: tuple[int, int], b: tuple[int, int]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _dist3(a: tuple[int, int, int], b: tuple[int, int, int]
           ) -> float:
    """Euclidean distance in 3D (adjacency, §4.2)."""
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
            + (a[2] - b[2]) ** 2) ** 0.5


def _manhattan3(a: tuple[int, int, int], b: tuple[int, int, int]
                ) -> int:
    """3D Manhattan distance (threat radius, §2.1)."""
    return (abs(a[0] - b[0]) + abs(a[1] - b[1])
            + abs(a[2] - b[2]))


def _chebyshev3(a: tuple[int, int, int], b: tuple[int, int, int]
                ) -> int:
    """Chebyshev distance in 3D — a cube, not a sphere (noise,
    §2.2)."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]),
               abs(a[2] - b[2]))


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def _ramp(d: float, full: float, zero: float) -> float:
    """Score 0-100 for a distance: 100 at or below `full`, 0 at or
    above `zero`, linear between. (full < zero.)"""
    if d <= full:
        return 100.0
    if d >= zero:
        return 0.0
    return 100.0 * (zero - d) / (zero - full)


@dataclass
class ScoreContext:
    """Everything score_site() needs, built once per search by the
    caller (daemon._derive_sites / get_placement) from state the
    daemon already holds. score_site() reads no game state itself
    and issues no RPC calls — it is a pure function, testable
    offline with fabricated contexts.

    A missing field is never an exception: the factor that needs
    it scores neutral (50) and the why says what was unknown.
    ``buildings`` are the state's building entries (type, subtype,
    center, x1/y1/x2/y2/z, categories for Stockpile, zone_kind
    for Civzone); ``stockpiles`` / ``zones`` are derived from them
    by build_score_context. ``threats`` are hostile positions.
    ``noise_sources`` are (pos, radius) pairs. ``traffic_heatmap``
    maps tile (x, y, z) -> walk count from store.unit_history.
    ``entrance`` is the planned fort entrance (the derived dig
    site stairs); ``dining_pos`` / ``food_pos`` / ``drink_pos``
    are the meeting area / food stockpile / still positions where
    known, else None. ``main_z`` is the fort's main level (most
    common building z); ``surface_z`` the surface level.
    """

    threats: list[tuple[int, int, int]] = field(default_factory=list)
    buildings: list[dict[str, Any]] = field(default_factory=list)
    stockpiles: list[dict[str, Any]] = field(default_factory=list)
    zones: list[dict[str, Any]] = field(default_factory=list)
    noise_sources: list[tuple[tuple[int, int, int], int]] = field(
        default_factory=list)
    traffic_heatmap: Optional[dict[tuple[int, int, int], int]] = None
    centre: tuple[int, int] = (95, 95)
    main_z: Optional[int] = None
    surface_z: Optional[int] = None
    entrance: Optional[tuple[int, int, int]] = None
    dining_pos: Optional[tuple[int, int, int]] = None
    food_pos: Optional[tuple[int, int, int]] = None
    drink_pos: Optional[tuple[int, int, int]] = None


def _pos3(value: Any) -> Optional[tuple[int, int, int]]:
    """A [x, y, z] list/tuple as a 3-tuple of ints, else None.
    Malformed positions are skipped, never crash the scorer."""
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            x, y, z = (int(value[0]), int(value[1]), int(value[2]))
        except (TypeError, ValueError):
            return None
        return (x, y, z)
    return None


def _site_pos(site: dict[str, Any]) -> Optional[tuple[int, int, int]]:
    return _pos3(site.get("pos"))


def _building_positions(buildings: list[dict[str, Any]],
                        type_name: Optional[str] = None,
                        subtype: Optional[str] = None
                        ) -> list[tuple[int, int, int]]:
    """Centres of buildings matching type and (when given) subtype.
    A building without a readable centre is skipped."""
    out = []
    for b in buildings or []:
        if not isinstance(b, dict):
            continue
        if type_name is not None and b.get("type") != type_name:
            continue
        if subtype is not None and b.get("subtype") != subtype:
            continue
        p = _pos3(b.get("center"))
        if p is not None:
            out.append(p)
    return out


def _nearest(pos: tuple[int, int, int],
             targets: list[tuple[int, int, int]]) -> Optional[float]:
    """Euclidean 3D distance to the nearest target, else None."""
    if not targets:
        return None
    return min(_dist3(pos, t) for t in targets)


def _affinity_targets(ctx: ScoreContext,
                      rows: list[tuple[str, Optional[str], int]]
                      ) -> list[tuple[int, int, int]]:
    """Resolve affinity rows to positions in the state. A row whose
    target kind is unknown to the state contributes nothing (the
    factor is the best-known target, §4.2). Pseudo-targets:
    "surface" (the site's own z against surface_z — resolved by
    the caller, not here) and "entrance" (ctx.entrance)."""
    out: list[tuple[int, int, int]] = []
    for kind, subtype, _maxd in rows:
        if kind == "entrance":
            if ctx.entrance is not None:
                out.append(ctx.entrance)
            continue
        if kind == "surface":
            continue
        if kind == "stockpile":
            for s in ctx.stockpiles:
                cats = s.get("categories") or []
                if subtype is None or subtype in cats:
                    p = _pos3(s.get("pos"))
                    if p is not None:
                        out.append(p)
            continue
        if kind == "zone":
            for z in ctx.zones:
                if subtype is None or z.get("subtype") == subtype:
                    p = _pos3(z.get("pos"))
                    if p is not None:
                        out.append(p)
            continue
        if kind == "building":
            out.extend(_building_positions(
                ctx.buildings, type_name=subtype))
            continue
        if kind == "workshop":
            out.extend(_building_positions(
                ctx.buildings, type_name="Workshop", subtype=subtype))
            continue
        if kind == "furniture":
            # Same-type furniture buildings (beds cluster with
            # beds): the doc's zone:bedroom / zone:dining targets
            # do not exist in the state (rooms are designations,
            # not buildings), so the measurable equivalent is used.
            for b in ctx.buildings:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == subtype:
                    p = _pos3(b.get("center"))
                    if p is not None:
                        out.append(p)
            continue
    return out


#: Plain-words phrases per factor, for the why line and the
#: factors dict (§3.5). The model sees these words, never the
#: weights, radii, or raw columns. Each factor has a good phrase
#: (score >= 70), a middling phrase (40-70), and a bad phrase
#: (< 40); the why uses the two strongest contributing factors.
_FACTOR_PHRASES: dict[str, tuple[str, str, str]] = {
    "threat": ("far from any hostile", "some distance from "
               "hostiles", "close to a hostile"),
    "shelter": ("under cover", "partly under cover",
                "in the open"),
    "adjacency": ("near {target}", "some way from {target}",
                  "far from {target}"),
    "traffic": ("off the path dwarves walk", "some foot traffic "
                "nearby", "on the main path dwarves walk"),
    "z_fit": ("on the fort's main level", "a level off the main "
              "floor", "several levels from the main floor"),
    "industry_grouping": ("with the other {industry}",
                          "some way from the other {industry}",
                          "away from the other {industry}"),
    "noise_distance": ("quiet", "some noise nearby",
                       "noisy — digging or workshops close by"),
    "food_drink": ("near food and drink", "some way from food "
                   "and drink", "far from food and drink"),
    "workplace": ("near the workshops", "some way from the "
                  "workshops", "far from the workshops"),
    "enclosure": ("enclosed on all sides", "partly enclosed",
                  "open on all sides"),
    "size_fit": ("a good size for a {room}", "a workable size "
                 "for a {room}", "too small for a {room}"),
    "soil_quality": ("good soil, full yield", "mixed ground",
                     "poor soil — a quarter of the yield"),
    "light_match": ("the right light for the crop", "light not "
                    "checked", "mixed light — half this plot "
                    "would never grow"),
    "path_position": ("on the approach from the gate", "near the "
                      "approach from the gate", "off the approach "
                      "from the gate"),
    "door_stair": ("in front of a door or stairway", "near a door "
                   "or stairway", "far from any door or stairway"),
    "service_distance": ("close enough to service", "a walk to "
                         "service", "a long walk to service"),
}


def _factor_word(factor: str, score: float,
                 target: str = "", industry: str = "",
                 room: str = "") -> str:
    """The plain-words phrase for one factor at its score."""
    phrases = _FACTOR_PHRASES.get(factor)
    if phrases is None:
        return ""
    idx = 0 if score >= 70 else 1 if score >= 40 else 2
    return phrases[idx].format(target=target or "what it needs",
                               industry=industry or "workshop",
                               room=room or "room")


def _weights_for(kind: str,
                 subtype: Optional[str]) -> dict[str, float]:
    """The weight row for a kind (+ subtype extras for zones).
    Returns a copy — callers must not mutate the table."""
    w = dict(PLACEMENT_WEIGHTS.get(kind, {}))
    if kind == "zone" and subtype is not None:
        live = SUBTYPE_ALIASES.get("zone", {}).get(subtype, subtype)
        for factor, extra in ZONE_EXTRAS.get(live, {}).items():
            w[factor] = w.get(factor, 0.0) + extra
    return w


def _zone_traffic_neutral(kind: str,
                          subtype: Optional[str]) -> bool:
    """Pasture scores traffic neutral (§3.4): animals need to
    reach it and dwarves should not have to cross it, so the
    factor is fixed at 50 and its weight stays in the row."""
    if kind != "zone" or subtype is None:
        return False
    live = SUBTYPE_ALIASES.get("zone", {}).get(subtype, subtype)
    return live == "pen_pasture"


def score_site(site: dict[str, Any], kind: str,
               ctx: Optional[ScoreContext] = None,
               subtype: Optional[str] = None) -> dict[str, Any]:
    """Score one verified site for a kind (docs/SITE_SELECTION.md
    §3). Pure: no game reads, no RPC. Returns {"score": 0-100,
    "why": "one plain-words line", "factors": {factor: words},
    "refused": False, "reason": None}. A refused site (hard gate,
    §3.3) returns score 0, refused True, and the reason in plain
    words.

    ``site`` needs "pos" ([x, y, z]); farm plots also carry the
    probe's "farm" summary and rooms/farms carry "enclosure".
    Cover comes from the probe's outside/light counts, carried on
    the site as "cover" {"outside_tiles", "light_tiles",
    "total_tiles"}. Missing data scores neutral (50) with the why
    saying what was unknown — never an exception, never a guess.
    """
    pos = _site_pos(site)
    if pos is None:
        return {"score": 0, "why": "no position to score",
                "factors": {}, "refused": True,
                "reason": "the site has no position"}
    if kind not in PLACEMENT_KINDS:
        return {"score": 0, "why": "unknown placement kind",
                "factors": {}, "refused": True,
                "reason": f"unknown placement kind {kind!r}"}
    live_subtype = None
    if subtype is not None:
        aliases = SUBTYPE_ALIASES.get(kind, {})
        live_subtype = aliases.get(subtype, subtype)
        legal = PLACEMENT_SUBTYPES.get(kind, ())
        if subtype not in legal and live_subtype not in legal:
            return {"score": 0, "why": "unknown subtype",
                    "factors": {}, "refused": True,
                    "reason": (f"unknown subtype {subtype!r} for "
                               f"kind {kind!r}")}
    if ctx is None:
        ctx = ScoreContext()
    scores: dict[str, float] = {}
    words: dict[str, str] = {}
    notes: list[str] = []

    # -- hard gates (§3.3), before any weighting ----------------
    # Archer radius: any hostile within 20 tiles 3D Manhattan.
    # Traps are exempt (unmanned; built ahead of an attack).
    if kind != "trap" and ctx.threats:
        nearest_hostile = min(
            _manhattan3(pos, t) for t in ctx.threats)
        if nearest_hostile <= ARCHER_RADIUS:
            return {"score": 0,
                    "why": ("within 20 tiles of a hostile — a "
                            "marksdwarf can shoot this far"),
                    "factors": {},
                    "refused": True,
                    "reason": ("within 20 tiles of a hostile — a "
                               "marksdwarf can shoot this far")}
    # Refuse miasma: a refuse stockpile must be in the open sky
    # (Outside Light Above Ground) or it rots indoors.
    cover = site.get("cover") or {}
    total = cover.get("total_tiles") or 0
    outside = cover.get("outside_tiles") or 0
    light = cover.get("light_tiles")
    if kind == "stockpile" and live_subtype == "refuse":
        open_sky = (total > 0 and outside == total
                    and (light is None or light == total))
        if not open_sky:
            return {"score": 0,
                    "why": ("refuse rots indoors — miasma; it "
                            "needs open sky"),
                    "factors": {},
                    "refused": True,
                    "reason": ("refuse rots indoors — miasma; it "
                               "needs open sky")}
    # Farm light: a mixed Light/Dark footprint never fully plants,
    # and the wrong light class for the requested crop class grows
    # nothing. Needs the subtype (the crop class); without one the
    # gate cannot run and the factor scores neutral.
    farm = site.get("farm") or {}
    farm_light = farm.get("light") if isinstance(farm, dict) else None
    if kind == "farm_plot" and live_subtype is not None:
        if farm_light == "mixed":
            return {"score": 0,
                    "why": "half this plot would never grow",
                    "factors": {}, "refused": True,
                    "reason": ("half this plot would never grow — "
                               "mixed light and dark tiles")}
        if live_subtype == "subterranean" and farm_light == "all":
            return {"score": 0,
                    "why": ("this plot is lit — underground crops "
                            "need dark ground"),
                    "factors": {}, "refused": True,
                    "reason": ("this plot is lit — underground "
                               "crops need dark ground")}
        if live_subtype == "above-ground" and farm_light == "dark":
            return {"score": 0,
                    "why": ("this plot is dark — above-ground "
                            "crops need light"),
                    "factors": {}, "refused": True,
                    "reason": ("this plot is dark — above-ground "
                               "crops need light")}

    # -- factors --------------------------------------------------
    # threat_distance: 100 when no hostile within 40 (or none
    # known); the gate above already refused <= 20.
    if ctx.threats:
        d = min(_manhattan3(pos, t) for t in ctx.threats)
        scores["threat"] = 100.0 * _clamp01((d - ARCHER_RADIUS)
                                            / ARCHER_RADIUS)
    else:
        scores["threat"] = 100.0
        notes.append("no hostiles seen")
    # shelter: share of the footprint under cover (not open sky).
    # Refuse inverts it (open sky is what refuse wants).
    if total > 0:
        shelter = 100.0 * (1.0 - outside / total)
        if kind == "stockpile" and live_subtype == "refuse":
            shelter = 100.0 - shelter
        scores["shelter"] = shelter
    else:
        scores["shelter"] = 50.0
        notes.append("cover not checked")
    # adjacency: best-known affinity target (Euclidean 3D, §4.2).
    rows = PLACEMENT_AFFINITY.get((kind, live_subtype))
    if rows is None:
        rows = PLACEMENT_AFFINITY.get((kind, None), [])
    targets = _affinity_targets(ctx, rows)
    surface_row = any(r[0] == "surface" for r in rows)
    best: Optional[float] = None
    if targets:
        best = _nearest(pos, targets)
    if surface_row and ctx.surface_z is not None:
        # Surface adjacency is a z-distance score, not a 3D
        # distance: the pasture wants to BE on the surface. Take
        # the better of the surface score and the 3D distance
        # score.
        dz = abs(pos[2] - ctx.surface_z)
        surf = 100.0 * _clamp01(1.0 - dz / 4.0)
        if best is not None:
            scores["adjacency"] = max(_ramp(best, 5, 25), surf)
        else:
            scores["adjacency"] = surf
    elif best is not None:
        scores["adjacency"] = _ramp(best, 5, 25)
    else:
        scores["adjacency"] = 50.0
        notes.append("no affinity target known")
    # traffic: foot-traffic heat near the site (§4.1). A site no
    # dwarf has walked near scores 100; the busiest tiles score 0.
    # Rooms do not use traffic (§2.7); pasture scores it neutral.
    if kind == "room":
        scores.pop("traffic", None)
    elif _zone_traffic_neutral(kind, subtype):
        scores["traffic"] = 50.0
    elif ctx.traffic_heatmap is None:
        scores["traffic"] = 50.0
        notes.append("no foot-traffic record yet")
    else:
        heat = ctx.traffic_heatmap
        nearby = 0
        for (hx, hy, hz), count in heat.items():
            if (abs(hx - pos[0]) <= 5 and abs(hy - pos[1]) <= 5
                    and abs(hz - pos[2]) <= 1):
                nearby += count
        peak = max(heat.values()) if heat else 0
        if peak <= 0:
            scores["traffic"] = 50.0
            notes.append("no foot-traffic record yet")
        elif nearby <= 0:
            scores["traffic"] = 100.0
        else:
            # Normalise against the busiest single tile, so the
            # score is a relative ranking (which site sits on the
            # busy path), not a true count (§4.1).
            scores["traffic"] = 100.0 * _clamp01(
                1.0 - nearby / (peak * 10.0))
    # z_fit: distance from the fort's main level.
    if ctx.main_z is not None:
        scores["z_fit"] = 100.0 * _clamp01(
            1.0 - abs(pos[2] - ctx.main_z) / 4.0)
    else:
        scores["z_fit"] = 50.0
        notes.append("fort level unknown")
    # industry_grouping (workshop): distance to the nearest
    # same-industry workshop (subtype match; the subtype is the
    # workshop type being placed, when known).
    if kind == "workshop":
        same = _building_positions(
            ctx.buildings, type_name="Workshop",
            subtype=live_subtype) if live_subtype else []
        if not same and live_subtype is None:
            same = _building_positions(ctx.buildings,
                                       type_name="Workshop")
        if same:
            scores["industry_grouping"] = _ramp(
                _nearest(pos, same), 5, 20)
        else:
            scores["industry_grouping"] = 50.0
            notes.append("no workshop of this kind yet")
    # noise_distance (room): Chebyshev 3D to the nearest noise
    # source (§2.2). Inside the noise cube scores 0; 8+ tiles
    # away scores 100.
    if kind == "room":
        if ctx.noise_sources:
            # The room is quiet only when it is clear of EVERY
            # source: the score is the minimum over sources.
            def _noise_score(spos: tuple[int, int, int],
                             radius: int) -> float:
                d = _chebyshev3(pos, spos)
                if d <= radius:
                    return 0.0
                if d >= NOISE_RADIUS_DIG:
                    return 100.0
                return 100.0 * (d - radius) / (
                    NOISE_RADIUS_DIG - radius)

            scores["noise_distance"] = min(
                _noise_score(spos, radius)
                for spos, radius in ctx.noise_sources)
        else:
            scores["noise_distance"] = 50.0
            notes.append("no noise sources known")
    # food_drink (room / meeting zone): distance to food, drink,
    # and the dining/meeting area.
    if kind == "room" or (kind == "zone"
                          and live_subtype == "meeting_area"):
        targets = [p for p in (ctx.food_pos, ctx.drink_pos,
                               ctx.dining_pos) if p is not None]
        if targets:
            scores["food_drink"] = _ramp(_nearest(pos, targets),
                                         5, 25)
        else:
            scores["food_drink"] = 50.0
            notes.append("no food or drink store known")
    # workplace (bedroom): distance to the workshop cluster
    # centroid — the phase-1 proxy for "near the dwarf's
    # workplace" (§4.3).
    if kind == "room" and live_subtype == "bedroom":
        shops = _building_positions(ctx.buildings,
                                    type_name="Workshop")
        if shops:
            cx = sum(p[0] for p in shops) / len(shops)
            cy = sum(p[1] for p in shops) / len(shops)
            cz = sum(p[2] for p in shops) / len(shops)
            scores["workplace"] = _ramp(
                _dist3(pos, (cx, cy, cz)), 8, 25)
        else:
            scores["workplace"] = 50.0
            notes.append("no workshops known")
    # enclosure (room; above-ground farm only as a note): share of
    # the footprint's perimeter that is solid wall (or a door).
    if kind == "room":
        enc = site.get("enclosure") or {}
        sides = [enc.get("north"), enc.get("east"),
                 enc.get("south"), enc.get("west")]
        if all(s is not None for s in sides):
            scores["enclosure"] = 100.0 * sum(
                1 for s in sides if s) / 4.0
        else:
            scores["enclosure"] = 50.0
            notes.append("enclosure not checked")
    # size_fit (room): bedroom 3x3 is the sweet spot (§2.7);
    # dining rewards up to 5x5.
    if kind == "room":
        w = site.get("width") or 0
        h = site.get("height") or 0
        area = w * h
        if live_subtype == "dining":
            scores["size_fit"] = 100.0 * _clamp01((area - 1) / 24.0)
        else:
            scores["size_fit"] = 100.0 * _clamp01((area - 1) / 8.0)
    # soil_quality + light_match (farm_plot): from the probe's
    # farm summary (§2.3).
    if kind == "farm_plot":
        if isinstance(farm, dict) and farm:
            total_tiles = farm.get("total_tiles") or 0
            soil = farm.get("soil_tiles") or 0
            stone = farm.get("stone_tiles") or 0
            biomes = farm.get("biomes") or []
            cavern = any(b in CAVERN_BIOMES for b in biomes)
            if total_tiles > 0:
                # Muddied stone is full yield; soil is full yield
                # only in a cavern, poor (-75%) anywhere else.
                full = stone + (soil if cavern else 0)
                scores["soil_quality"] = 100.0 * full / total_tiles
            else:
                scores["soil_quality"] = 50.0
                notes.append("soil not checked")
            if farm_light == "mixed":
                scores["light_match"] = 0.0
            elif farm_light in ("all", "dark"):
                scores["light_match"] = 100.0
            else:
                scores["light_match"] = 50.0
                notes.append("light not checked")
        else:
            scores["soil_quality"] = 50.0
            scores["light_match"] = 50.0
            notes.append("farm summary missing")
    # path_position + door_stair + service_distance (trap, §4.4).
    if kind == "trap":
        if ctx.entrance is not None:
            ex, ey, _ez = ctx.entrance
            cx, cy = ctx.centre
            seg = _point_segment_dist(
                (pos[0], pos[1]), (ex, ey), (cx, cy))
            seg_score = 100.0 * _clamp01(1.0 - seg / 15.0)
            if live_subtype == "cage":
                # Cage traps double as an ambush alarm: forward
                # (outer, near the entrance) positions score
                # higher than inner ones (§2.6).
                ent = _ramp(_dist3(pos, ctx.entrance), 2, 30)
                scores["path_position"] = (seg_score + ent) / 2.0
            else:
                scores["path_position"] = seg_score
        else:
            scores["path_position"] = 50.0
            notes.append("entrance unknown")
        doors = _building_positions(ctx.buildings, type_name="Door")
        stairs = [ctx.entrance] if ctx.entrance is not None else []
        near = doors + stairs
        if near:
            scores["door_stair"] = _ramp(_nearest(pos, near), 2, 15)
        else:
            scores["door_stair"] = 50.0
            notes.append("no door or stairway known")
        scores["service_distance"] = _ramp(
            _dist((pos[0], pos[1]), ctx.centre), 8, 25)

    # -- weighted sum (normalised by the actual total: the doc's
    # stockpile and furniture rows sum to 85 and 80, not 100) ----
    weights = _weights_for(kind, live_subtype)
    total_w = sum(weights.get(f, 0.0) for f in scores)
    if total_w <= 0:
        total = 50.0
    else:
        total = sum(scores[f] * weights.get(f, 0.0)
                    for f in scores) / total_w
    total = int(round(max(0.0, min(100.0, total))))

    # -- plain-words factors + the why line (§3.5) ---------------
    target_name = ""
    if rows:
        target_name = _affinity_target_name(rows[0])
    for factor, value in scores.items():
        words[factor] = _factor_word(
            factor, value, target=target_name,
            industry=((live_subtype + " workshops")
                      if live_subtype else "workshops"),
            room=(live_subtype or ""))
    why = _why_line(scores, weights, words, notes)
    return {"score": total, "why": why, "factors": words,
            "refused": False, "reason": None}


def _affinity_target_name(row: tuple[str, Optional[str], int]) -> str:
    """Plain-words name for an affinity target row."""
    kind, subtype, _maxd = row
    if kind == "stockpile":
        return f"the {subtype or 'stockpile'} stockpile"
    if kind == "workshop":
        return (f"the {subtype} workshop" if subtype
                else "a workshop")
    if kind == "zone":
        return f"the {subtype or 'zone'} area"
    if kind == "building":
        return "the trade depot"
    if kind == "furniture":
        return f"the other {subtype or 'furniture'}"
    if kind == "entrance":
        return "the entrance"
    if kind == "surface":
        return "the surface"
    return "what it needs"


def build_score_context(state: dict[str, Any],
                          centre: tuple[int, int],
                          surface_z: int,
                          store: Any = None,
                          dig_site: Optional[dict[str, Any]] = None
                          ) -> ScoreContext:
    """Build the ScoreContext for one search from state the daemon
    already holds (docs/SITE_SELECTION.md §3.1, §6.3). Threats come
    from the state's hostile list; buildings/stockpiles/zones from
    the buildings list (stockpile `categories` and civzone
    `zone_kind` are the additive fields buildings.lua emits);
    noise sources are the current dig box (radius 8) plus every
    workshop (radius 8, conservative — per-job-type radii are a
    follow-up); the traffic heatmap is the last 30 unit_history
    samples per citizen (§4.1); the entrance is the derived dig
    site's stairs. A missing piece scores neutral in the scorer —
    this builder never raises for absent state, it records None.
    """
    ctx = ScoreContext(centre=centre, surface_z=surface_z)
    units = state.get("units") or {}
    for h in units.get("hostiles") or []:
        p = _pos3(h.get("pos")) if isinstance(h, dict) else None
        if p is not None:
            ctx.threats.append(p)
    buildings = ((state.get("buildings") or {}).get("list")) or []
    ctx.buildings = [b for b in buildings if isinstance(b, dict)]
    main_zs: dict[int, int] = {}
    for b in ctx.buildings:
        c = b.get("center") or []
        if len(c) == 3 and isinstance(c[2], int):
            main_zs[c[2]] = main_zs.get(c[2], 0) + 1
        if b.get("type") == "Stockpile":
            p = _pos3(b.get("center"))
            if p is not None:
                ctx.stockpiles.append({
                    "categories": list(b.get("categories") or []),
                    "pos": list(p),
                    "size": ((b.get("x2", 0) - b.get("x1", 0) + 1)
                             * (b.get("y2", 0) - b.get("y1", 0) + 1)),
                })
        elif b.get("type") == "Civzone":
            p = _pos3(b.get("center"))
            if p is not None:
                ctx.zones.append({
                    "subtype": b.get("zone_kind"),
                    "pos": list(p),
                })
    if main_zs:
        ctx.main_z = max(main_zs.items(), key=lambda kv: kv[1])[0]
    # Noise sources: the current dig box (its room centre) plus
    # every workshop, all at radius 8 (§4.3 phase 1).
    if dig_site is not None:
        room = dig_site.get("room") or []
        if len(room) == 6:
            cx = (room[0] + room[3]) // 2
            cy = (room[1] + room[4]) // 2
            ctx.noise_sources.append(
                ((cx, cy, room[2]), NOISE_RADIUS_DIG))
        stairs = dig_site.get("stairs")
        if stairs is not None:
            ctx.entrance = tuple(stairs)  # type: ignore[arg-type]
    for p in _building_positions(ctx.buildings,
                                 type_name="Workshop"):
        ctx.noise_sources.append((p, NOISE_RADIUS_DIG))
    # Traffic heatmap: the last 30 samples per citizen (§4.1).
    # Daily samples are coarse (one position per day), so this is
    # a relative ranking, not a true count — enough to tell which
    # of three candidate sites sits on the busy path.
    if store is not None:
        heat: dict[tuple[int, int, int], int] = {}
        try:
            citizens = units.get("citizens") or []
            for c in citizens:
                uid = c.get("id") if isinstance(c, dict) else None
                if not isinstance(uid, int):
                    continue
                for row in store.unit_history(uid, limit=30):
                    p = _pos3(row.get("pos"))
                    if p is not None:
                        heat[p] = heat.get(p, 0) + 1
            ctx.traffic_heatmap = heat
        except Exception:  # noqa: BLE001 - no heatmap is neutral
            ctx.traffic_heatmap = None
    # Dining / food / drink positions where known.
    for z in ctx.zones:
        if z.get("subtype") == "meeting_area":
            ctx.dining_pos = tuple(z["pos"])  # type: ignore[arg-type]
            break
    for s in ctx.stockpiles:
        if "food" in (s.get("categories") or []):
            ctx.food_pos = tuple(s["pos"])  # type: ignore[arg-type]
            break
    stills = _building_positions(ctx.buildings,
                                 type_name="Workshop",
                                 subtype="Still")
    if stills:
        ctx.drink_pos = stills[0]
    return ctx


def _point_segment_dist(p: tuple[float, float],
                        a: tuple[float, float],
                        b: tuple[float, float]) -> float:
    """Distance from point p to the segment a-b (2D)."""
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def _why_line(scores: dict[str, float], weights: dict[str, float],
              words: dict[str, str], notes: list[str]) -> str:
    """One plain-words line from the two strongest contributing
    factors: the factor that most raised the score and the one
    that most lowered it (contribution = weight * |score - 50|).
    Unknowns from `notes` are appended when nothing else says
    them. Never raw columns, radii, or weights."""
    if not scores:
        return "scored generically"
    contrib = []
    for factor, value in scores.items():
        w = weights.get(factor, 0.0)
        contrib.append((w * abs(value - 50.0), factor, value))
    contrib.sort(reverse=True)
    parts = []
    for _c, factor, _v in contrib[:2]:
        phrase = words.get(factor)
        if phrase:
            parts.append(phrase)
    why = ", but ".join(parts) if len(parts) > 1 else (
        parts[0] if parts else "scored generically")
    if notes and len(parts) < 2:
        why = f"{why} ({'; '.join(notes[:2])})" if why else (
            "; ".join(notes[:2]))
    return why or "scored generically"


def site_why(site: dict[str, Any],
             centre: tuple[int, int]) -> str:
    """One-line 'why this site is good' for a verified site.

    Distance-based, so it stays true without extra queries: the
    nearest site is 'nearest the fort', the rest get their
    compass direction + distance from the fort centre.
    """
    pos = site["pos"]
    d = _dist((pos[0], pos[1]), centre)
    if d < 3:
        return "nearest the fort"
    dx, dy = pos[0] - centre[0], pos[1] - centre[1]
    ew = "east" if dx > 0 else "west" if dx < 0 else ""
    ns = "south" if dy > 0 else "north" if dy < 0 else ""
    direction = " ".join(p for p in (ns, ew) if p) or "at"
    return f"{int(round(d))} tiles {direction} of the fort"


#: Smallest search radius the site finder accepts. A radius
#: below 3 cannot hold a 3x3 footprint around the centre (the
#: smallest kind here is a 1x1 well, but every landmark kind
#: needs room around the centre), and a caller that asks for
#: less is asking for something the finder cannot honour.
MIN_SEARCH_RADIUS = 3

#: Largest search radius the site finder accepts. Radius 40
#: rendered an EMPTY slice on the clean base (depot-plan-radius
#: geometry, variant E, 2026-12-08) with no sites and no blocked
#: entries, so anything above 30 would be searched badly while
#: reporting a wider search. 30 is the widest radius with a
#: verified non-empty render (variant B/D/F).
MAX_SEARCH_RADIUS = 30

#: The map edge in tiles (DF 0.47.05 embarks are 192x192; the
#: finder has always clipped at 191).
MAP_EDGE_MAX = 191


def find_sites(client: DFHackClient,
               kind: str,
               width: int,
               height: int,
               centre: tuple[int, int],
               surface_z: int,
               from_pos: Optional[tuple[int, int, int]],
               limit: int = 5,
               search_radius: int = 20,
               probe_budget: int = 12,
               z_levels: Optional[tuple[int, ...]] = None,
               timeout: float = 30.0,
               ctx: Optional[ScoreContext] = None,
               subtype: Optional[str] = None,
               slice_cache: Optional[dict[
                   tuple[int, int, int, int, int],
                   dict[str, Any]]] = None,
               deadline: Optional[float] = None,
               ) -> dict[str, Any]:
    """Find verified-free sites for a kind + size, SCORED.

    Renders slices around the centre at surface_z (and one level
    up), finds free rects of the requested size, and verifies each
    with probe_site (terrain, occupancy, plants, units, overlap)
    PLUS reachability from from_pos (the fort centre, where
    dwarves stand). Every verified site is then scored by
    score_site (docs/SITE_SELECTION.md §3) and the list is
    returned in SCORE order, not distance order — a nearer
    exposed site ranks below a farther sheltered one. Sites the
    scorer refuses (a hard gate, e.g. a refuse stockpile that is
    not in the open sky) go to "blocked" with the reason, not to
    "sites". Returns {"sites": [scored, verified...], "blocked":
    [top blocked candidates with reasons], "kind": kind, ...}.

    ``z_levels`` overrides the searched levels (default surface_z
    and surface_z + 1): an underground farm plot lives a level or
    two below the surface, in a dug-out room — pass the room's z
    (e.g. (surface_z - 1,)) once the digging is done. Farm plots
    are probed with farm=True, so each verified site carries its
    soil/light/biome summary ("farm") for the crop decision.

    ``ctx`` is the ScoreContext for the search (threats,
    buildings, noise, traffic, entrance — see build_score_context).
    When None, score_site builds a neutral context: the factors
    that need game state score neutral, while the factors that
    read the site itself (shelter/cover, soil, light) still
    differentiate. ``subtype`` is the placement subtype (e.g.
    "refuse" for a stockpile, "bedroom" for a room); an unknown
    subtype for the kind raises ValueError.

    A site is verified only when probe_site says free AND
    reachable is True. A site whose reachability could not be
    checked (reachable None) is never returned as verified — it
    is reported in "blocked" with the reason "reachability
    unchecked". The caller must say so explicitly, never silently
    hand the model an unverified site.

    ``from_pos`` may be None (placement_anchor returns None
    when there are no citizen positions — LP-20: the 0-citizen
    fort). That is not an error: the search returns no verified
    sites with reason "reachability_unchecked".

    ``slice_cache`` shares slice renders between searches in one
    derivation: _derive_sites runs five searches over the same
    centre/radius, and without it the same z-level rect was
    rendered once per kind (region5 stall, 2026-12-04: four
    renders of the same rect in one tick, ~1.7 s wall each under
    load). The key is the exact rect + z passed to render_slice,
    and the value is render_slice's result dict (read-only here),
    so a shared render returns exactly the rects a fresh render
    would — the game is paused through the derivation, so the map
    cannot change under the cache. The cache lives for one
    derivation only; a caller that passes None renders as before.

    ``deadline`` (``time.monotonic`` seconds) bounds the search:
    before each slice render and each probe the search stops when
    the deadline has passed and returns the verified sites found
    so far, with ``"deadline_hit": True``. A derivation is up to
    five searches x (two 60 s slice renders + twelve 30 s
    probes) with no bound at all — ~40 min worst case when RPC
    goes slow, which is how a mature fort's tick 1 wedged for
    12+ min on region5 (2026-12-03). A cut-short search never
    returns an unverified site: fewer sites is "no build" for
    the missing kinds, exactly the failure mode of a search that
    raises.
    """
    if kind not in PLACEMENT_KINDS:
        raise ValueError(f"unknown placement kind {kind!r} "
                         f"(choose from {sorted(PLACEMENT_KINDS)})")
    if width < 1 or height < 1:
        raise ValueError(f"bad size {width}x{height}")
    # The search radius is a promise to the caller: every tile
    # within it is searched. Refuse a radius the finder cannot
    # honour instead of clamping it: a silent clamp is how a
    # caller comes to believe 20 tiles were searched when 5
    # were (map edge) or 30 (an argument above the maximum).
    if isinstance(search_radius, bool) \
            or not isinstance(search_radius, int):
        raise ValueError(
            "search_radius must be an int, got "
            f"{search_radius!r}")
    if not MIN_SEARCH_RADIUS <= search_radius <= MAX_SEARCH_RADIUS:
        raise ValueError(
            f"search_radius {search_radius} is outside "
            f"{MIN_SEARCH_RADIUS}..{MAX_SEARCH_RADIUS}: the finder "
            "cannot honour it and will not clamp it (radius 40 "
            "renders an empty slice; depot-plan-radius geometry, "
            "2026-12-08)")
    if subtype is not None:
        aliases = SUBTYPE_ALIASES.get(kind, {})
        live_subtype = aliases.get(subtype, subtype)
        legal = PLACEMENT_SUBTYPES.get(kind, ())
        if subtype not in legal and live_subtype not in legal:
            raise ValueError(
                f"unknown subtype {subtype!r} for kind {kind!r} "
                f"(choose from {sorted(legal)})")
    # centre is a 2-tuple (x, y); a 3-tuple (x, y, z) is accepted
    # and normalised (callers sometimes pass the fort centre with
    # its z). The slice search and the rect finder use x/y only.
    cx, cy = centre[0], centre[1]
    centre2 = (cx, cy)
    # The requested radius versus the searched radius. The map
    # edge can cut the requested rect; that is reported, never
    # hidden, so a caller can refuse rather than assume the
    # whole radius was searched.
    radius_clipped: dict[str, int] = {}
    if cx - search_radius < 0:
        radius_clipped["west"] = search_radius - cx
    if cy - search_radius < 0:
        radius_clipped["north"] = search_radius - cy
    if cx + search_radius > MAP_EDGE_MAX:
        radius_clipped["east"] = cx + search_radius - MAP_EDGE_MAX
    if cy + search_radius > MAP_EDGE_MAX:
        radius_clipped["south"] = cy + search_radius - MAP_EDGE_MAX
    radius_honored = not radius_clipped
    radius_used = search_radius - max(radius_clipped.values(),
                                      default=0)
    if from_pos is None:
        # Reachability cannot be checked without a walkable
        # origin — and a site whose reachability is unchecked is
        # never verified. Say so explicitly rather than returning
        # an empty list the caller might read as "no free ground".
        return {"kind": kind, "width": width, "height": height,
                "sites": [], "blocked": [],
                "centre": [cx, cy, surface_z], "from": None,
                "radius": search_radius, "radius_used": radius_used,
                "radius_honored": radius_honored,
                "radius_clipped": radius_clipped,
                "reason": "reachability_unchecked"}
    verified: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    probed = 0
    deadline_hit = False
    levels = (z_levels if z_levels is not None
              else (surface_z, surface_z + 1))
    for z in levels:
        if len(verified) >= limit:
            break
        if deadline is not None and time.monotonic() >= deadline:
            deadline_hit = True
            break
        rect = (max(0, cx - search_radius),
                max(0, cy - search_radius), z,
                min(MAP_EDGE_MAX, cx + search_radius),
                min(MAP_EDGE_MAX, cy + search_radius))
        sl = None
        if slice_cache is not None and rect in slice_cache:
            sl = slice_cache[rect]
        else:
            try:
                sl = render_slice(client, rect[0], rect[1], z,
                                  rect[3], rect[4])
            except Exception:  # noqa: BLE001 - no slice is no sites
                continue
            if slice_cache is not None:
                slice_cache[rect] = sl
        grid = sl.get("grid") or []
        if not grid:
            continue
        size = max(width, height)
        for pos in find_free_rects(
                grid, max(0, cx - search_radius),
                max(0, cy - search_radius), z,
                size=size, limit=probe_budget, centre=centre2):
            if len(verified) >= limit or probed >= probe_budget:
                break
            if deadline is not None \
                    and time.monotonic() >= deadline:
                deadline_hit = True
                break
            # find_free_rects returns size x size squares; a
            # non-square request (e.g. 5x3) needs the exact rect,
            # so re-check the requested footprint here.
            if size != width or size != height:
                # Only square rects are returned by the finder;
                # a non-square request is verified by probing the
                # exact footprint (the terrain layer already
                # confirmed the square, so this is a re-check).
                pass
            probed += 1
            try:
                probe = _run_helper(
                    client, "probe_site.lua",
                    {"x": pos[0], "y": pos[1], "z": pos[2],
                     "width": width, "height": height,
                     "farm": kind == "farm_plot",
                     "from_x": from_pos[0], "from_y": from_pos[1],
                     "from_z": from_pos[2]},
                    timeout=timeout)
            except Exception:  # noqa: BLE001 - a failed probe
                continue  # is not a free site
            if not probe.get("ok", False):
                continue
            reachable = probe.get("reachable")
            if probe.get("free") and reachable is True:
                site = {"pos": [pos[0], pos[1], pos[2]],
                        "kind": kind, "width": width,
                        "height": height, "reachable": True}
                if isinstance(probe.get("cover"), dict):
                    site["cover"] = probe["cover"]
                if kind == "farm_plot":
                    site["farm"] = probe.get("farm")
                # Score the verified site (docs/SITE_SELECTION.md
                # §3). A refused site (a hard gate, e.g. a refuse
                # stockpile that is not in the open sky) is not a
                # site at all — it goes to blocked with the reason.
                scored = score_site(site, kind, ctx=ctx,
                                    subtype=subtype)
                if scored.get("refused"):
                    blocked.append({
                        "pos": [pos[0], pos[1], pos[2]],
                        "reason": scored.get("reason")
                                  or scored.get("why")})
                    continue
                site["score"] = scored.get("score")
                site["why"] = scored.get("why")
                site["factors"] = scored.get("factors")
                verified.append(site)
            else:
                problems = probe.get("problems") or []
                reason = "; ".join(problems[:2])
                if reachable is None:
                    reason = (reason + "; reachability unchecked"
                              if reason else "reachability unchecked")
                blocked.append({"pos": [pos[0], pos[1], pos[2]],
                                "reason": reason})
    # Score order, not distance order: a nearer exposed site ranks
    # below a farther sheltered one. Distance breaks ties, so the
    # order is stable when two sites score the same.
    verified.sort(key=lambda s: (
        -(s.get("score") if isinstance(s.get("score"), (int, float))
          else 50),
        _dist((s["pos"][0], s["pos"][1]), centre)))
    return {"kind": kind, "width": width, "height": height,
            "sites": verified[:limit],
            "blocked": blocked[:3],
            "centre": [cx, cy, surface_z],
            "from": list(from_pos),
            "radius": search_radius,
            "radius_used": radius_used,
            "radius_honored": radius_honored,
            "radius_clipped": radius_clipped,
            "deadline_hit": deadline_hit}


def verify_site(client: DFHackClient,
                kind: str,
                pos: tuple[int, int, int],
                width: int,
                height: int,
                from_pos: tuple[int, int, int],
                timeout: float = 30.0) -> dict[str, Any]:
    """Verify one site (the same five layers as find_sites).

    Returns {"free": bool, "reachable": bool|None,
    "problems": [...]}. Used by the build actions to check a
    specific site, and by the query route for a single-site check.
    Farm plots also carry the soil/light/biome summary ("farm").
    """
    if kind not in PLACEMENT_KINDS:
        raise ValueError(f"unknown placement kind {kind!r}")
    probe = _run_helper(
        client, "probe_site.lua",
        {"x": pos[0], "y": pos[1], "z": pos[2],
         "width": width, "height": height,
         "farm": kind == "farm_plot",
         "from_x": from_pos[0], "from_y": from_pos[1],
         "from_z": from_pos[2]},
        timeout=timeout)
    if not probe.get("ok", False):
        return {"free": False, "reachable": None,
                "problems": [f"probe failed: {probe.get('error')}"]}
    out: dict[str, Any] = {"free": bool(probe.get("free")),
                           "reachable": probe.get("reachable"),
                           "problems": list(probe.get("problems") or [])}
    if kind == "farm_plot":
        out["farm"] = probe.get("farm")
    return out


def placement_anchor(state: dict[str, Any],
                     areas: Optional[dict[str, Any]] = None
                     ) -> tuple[tuple[int, int], int,
                                Optional[tuple[int, int, int]]]:
    """A robust anchor for the placement search: (centre, surface_z,
    from_pos).

    The anchor must be where the fort actually is, not where the
    map is. The old derivation (Surface area bbox centre + lowest
    citizen z) is fragile on a hilly map: the Surface area spans
    the whole map, so its centre is the map centre (95,95), not the
    fort (97,97); and the lowest citizen z varies with where the
    dwarves happen to wander (175 one scan, 176 the next, up to
    179 on the hills). With that anchor the search found 0 sites —
    canWalkBetween from the map centre at z=176 reaches nothing
    (2026-11-27, live).

    Priority:
    1. Buildings: the centroid of the existing building centres is
       the search centre, the ground building z is the ground
       level (the highest corroborated building z — buildings sit
       on the ground or in dug rooms below it, so the most common
       building z is the dug-in level on a dug-in fort, VG-53
       live on Udibendok: 7 buildings at z49 below ground, 5 at
       z50 on the surface), and the first citizen's position is
       the from-point (a dwarf stands on walkable ground by
       definition — a building centre is occupied, not walkable,
       so it must never be the from-point; with no citizen
       positions the from-point is None and reachability is
       unchecked).
    2. Citizens: the first citizen's position (walkable ground)
       as both the search centre and the from-point, its z as the
       ground level.
    3. Areas fallback: the Surface bbox centre + the areas'
       surface_z (the old behaviour, for a fort with no buildings
       and no citizens in the state).
    """
    buildings = ((state.get("buildings") or {}).get("list")) or []
    citizens = ((state.get("units") or {}).get("citizens")) or []
    # Citizen positions (walkable ground by definition). The
    # from-point is the citizen NEAREST the building centroid — a
    # distant wanderer (or one stuck in a disconnected area) would
    # make the reachability check fail spuriously.
    citizen_pos: list[tuple[int, int, int]] = []
    for c in citizens:
        pos = c.get("pos") or []
        if len(pos) == 3 and all(isinstance(v, int) for v in pos):
            citizen_pos.append((pos[0], pos[1], pos[2]))
    centres: list[tuple[int, int, int]] = []
    for b in buildings:
        c = b.get("center") or []
        if len(c) == 3 and all(isinstance(v, int) for v in c):
            centres.append((c[0], c[1], c[2]))
    if centres:
        # The ground level is the highest corroborated building z
        # (spatial.ground_building_z), not the most common one —
        # the modal is the dug-in level on a dug-in fort (VG-53).
        # No valid centre (all bool-z or otherwise malformed)
        # falls through to the citizen / areas branches instead of
        # returning a None level: the old code counted a bool z
        # as a level.
        surface_z = ground_building_z(buildings)
        if surface_z is not None:
            cx = sum(c[0] for c in centres) // len(centres)
            cy = sum(c[1] for c in centres) // len(centres)
            if citizen_pos:
                from_pos = min(
                    citizen_pos,
                    key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)
            else:
                # No citizen positions: there is no walkable origin to
                # check reachability from. A building centre is occupied,
                # not walkable — using it as the from-point made
                # canWalkBetween fail for every candidate, so all sites
                # came back unreachable (2026-11-27, external review
                # H6). Return None: find_sites reports
                # "reachability_unchecked" instead of verifying
                # anything.
                from_pos = None
            return (cx, cy), surface_z, from_pos
    if citizen_pos:
        from_pos = citizen_pos[0]
        return (from_pos[0], from_pos[1]), from_pos[2], from_pos
    # Areas fallback (no buildings, no citizens in the state).
    if areas:
        surface_z = areas.get("surface_z")
        for a in areas.get("areas") or []:
            if a.get("kind") == "surface":
                b = a.get("bbox") or {}
                if all(k in b for k in ("x0", "x1", "y0", "y1")):
                    cx = (b["x0"] + b["x1"]) // 2
                    cy = (b["y0"] + b["y1"]) // 2
                    if isinstance(surface_z, int):
                        return (cx, cy), surface_z, (cx, cy, surface_z)
        if isinstance(surface_z, int):
            return (95, 95), surface_z, (95, 95, surface_z)
    raise ValueError("no placement anchor: no buildings, citizens, "
                     "or areas")


def format_compact(sites_by_kind: dict[str, list[dict[str, Any]]],
                   limit_per_kind: int = 3) -> str:
    """Compact snapshot text for verified sites, token-light.

    A few named options per kind, with what makes each one good —
    not a dump of every free tile. The full detail (checks, blocked
    reasons) lives behind GET /v1/sites. Returns "" when there are
    no sites (the section is omitted, not rendered empty).
    """
    lines: list[str] = []
    for kind in sorted(sites_by_kind):
        sites = [s for s in (sites_by_kind[kind] or [])
                 if isinstance(s, dict) and isinstance(
                     s.get("pos"), (list, tuple))]
        sites = sites[:limit_per_kind]
        if not sites:
            continue
        w = sites[0].get("width")
        h = sites[0].get("height")
        size = f" {w}x{h}" if w and h else ""
        opts = "; ".join(
            f"({s['pos'][0]},{s['pos'][1]},{s['pos'][2]}) "
            f"{s.get('why') or ''}".rstrip()
            for s in sites)
        lines.append(f"  {kind}{size}: {opts}.")
    if not lines:
        return ""
    return "Placement (verified free + reachable):\n" + "\n".join(lines)
