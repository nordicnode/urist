"""Screw-pump / reservoir route (R2-12 breadth).

Pure functions only — no RPC, no live game. The well half of
R2-12 is live-proven (proof/wells-water-security/PROOF.md);
this is the pumps/reservoirs breadth the register kept open.
The unmerged pure-logic module (track/r2-12-wells 4d1bf8d)
designed pumps/reservoirs but was never wired, and its pump
geometry was off by one tile (it put the discharge tile where
the output tile sits). This module is the lean wired route,
mirroring wells.py: one pump, its three components, one
verified reservoir-fill site, manual operation.

Geometry (wiki Screw pump, re-read 2026-12-12): a pump is
2x1; the INPUT tile is where fluid enters and the operator
stands, the OUTPUT tile is impassable to fluid and movement.
Fluid is taken from one z-level below the tile NEXT TO the
input (opposite the output) and delivered to the tile next
to the output — lifted exactly one z-level, to the pump's
own level. Intake must be >=2/7 deep; the space above the
source cannot be floor/stairway/wall (a grate, floor bars or
fortification there lets it pull through); stairs in the
intake tile block it entirely. Orientation is fixed at
construction. Needs 10 power, or a pump operator manually
(OPERATE_PUMP labor); manual operation generates no power.

``pos`` in this route is the INPUT tile and ``direction`` is
the flow direction: direction "east" means intake below
pos-(1,0) at z-1, output tile pos+(1,0), discharge
pos+(2,0). DFHack names the same orientation FromWest
(df.screw_pump_direction, live 2026-12-12: FromNorth 0,
FromEast 1, FromSouth 2, FromWest 3; ScrewPump building
33, MakePipeSection 195, MakeTrapComponent 142,
OperatePump 196, PIPE_SECTION 76, TRAPCOMP 67).

Components (wiki + DFHack buildings.lua ScrewPump inputs):
1 block + 1 enormous corkscrew (TRAPCOMP, subtype def name
"corkscrew", id ITEM_TRAPCOMP_ENORMOUSCORKSCREW — live
2026-12-12; the adjective "enormous" is not part of the def
name) + 1 pipe section (PIPE_SECTION). Pipe sections are
made at the carpenter from 1 wood (wiki Pipe section);
corkscrews at the carpenter from 1 wood (trap component).
Any material serves for water; magma needs magma-safe
components, which this route does NOT verify — a magma
intake is refused named, never pumped blind.

Reservoir: the planner's automatic route only ever builds a
pump whose discharge hangs over an open pit (the reservoir:
channelled tile with a floor/pit below, not the intake
body), so the automatic route can fill a cistern but can
never flood a floor. A pump discharging onto a floor is a
model decision via build_pump, never a planner one. The
reservoir state read is a fill depth only — no
days-of-supply number (drawdown unmeasured, per the
4d1bf8d design). Floodgate/lever reservoir filling already
exists as actions (build_furniture Floodgate + link_lever +
pull_lever, live-proven levers); this route adds the
pump-fed fill and the state read, it does not re-prove
levers.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "COMPONENTS",
    "DIRECTIONS",
    "PUMP_MIN_INTAKE_DEPTH",
    "pump_counts",
    "next_pump_step",
    "pump_snapshot_line",
    "reservoir_state",
]

#: Wiki Screw pump: intake at least 2/7 deep.
PUMP_MIN_INTAKE_DEPTH = 2

#: Flow direction -> (dx, dy). Intake is below pos-(dx,dy),
#: output tile pos+(dx,dy), discharge pos+2*(dx,dy).
DIRECTIONS: dict[str, tuple[int, int]] = {
    "north": (0, -1), "south": (0, 1),
    "east": (1, 0), "west": (-1, 0),
}

#: Component -> (summary stock key, production job type name
#: for queued dedup). Production routing lives in
#: next_pump_step; block first (shared with the well route),
#: then the two carpenter pieces.
COMPONENTS: dict[str, dict[str, str]] = {
    "block": {"stock": "blocks_units", "job": "ConstructBlocks"},
    "pipe_section": {"stock": "pipe_units",
                     "job": "MakePipeSection"},
    "corkscrew": {"stock": "corkscrew_units",
                  "job": "MakeTrapComponent"},
}


def _count(value: Any) -> Optional[int]:
    """A non-negative int count, or None when unknown/malformed.
    Bool is not an int (wells.py discipline)."""
    if isinstance(value, int) and not isinstance(value, bool) \
            and value >= 0:
        return value
    return None


def _jobs_of(jobs: Any, name: str) -> int:
    if not isinstance(jobs, list):
        return 0
    return sum(1 for j in jobs if isinstance(j, dict)
               and j.get("type") == name)


def pump_counts(summary: Any) -> dict[str, Any]:
    """The pump ledger from a planner summary. Malformed-safe;
    unknown component counts stay None (unknown is never 0).

    ``needed`` is the automatic-route trigger: no pump, no
    well (a well already serves water security; an automatic
    pump beside it is flood risk without a purpose — the
    model can still build_pump by hand), somebody alive to
    operate it. Urgency mirrors wells.py (wounded, or drink
    at/below max(20, citizens))."""
    s = summary if isinstance(summary, dict) else {}
    buildings = s.get("buildings")
    pumps = wells = 0
    if isinstance(buildings, list):
        for b in buildings:
            if isinstance(b, dict):
                if b.get("type") == "ScrewPump":
                    pumps += 1
                elif b.get("type") == "Well":
                    wells += 1
    components: dict[str, Optional[int]] = {}
    queued: dict[str, int] = {}
    for name, spec in COMPONENTS.items():
        components[name] = _count(s.get(spec["stock"]))
        queued[name] = _jobs_of(s.get("jobs"), spec["job"])
    drink = _count(s.get("drink"))
    citizens = _count(s.get("citizens")) or 0
    wounded = 0
    citizen_list = s.get("citizen_list")
    if isinstance(citizen_list, (list, tuple)):
        for c in citizen_list:
            if isinstance(c, dict) and _count(c.get("wound_count")):
                wounded += 1
    warn = max(20, citizens)
    urgent = bool(wounded) or (drink is not None
                               and drink <= warn)
    return {
        "pumps": pumps, "wells": wells,
        "components": components, "queued": queued,
        "missing": [n for n in COMPONENTS
                    if components[n] == 0 and queued[n] == 0],
        "in_flight": [n for n in COMPONENTS
                      if components[n] == 0 and queued[n] > 0],
        "unknown": [n for n in COMPONENTS
                    if components[n] is None],
        "drink": drink, "citizens": citizens,
        "wounded": wounded, "drink_warn": warn,
        "urgent": urgent,
        "needed": pumps == 0 and wells == 0 and citizens > 0,
    }


def _valid_site(site: Any) -> Optional[dict[str, Any]]:
    """A daemon-verified pump site {pos, direction, ...} or
    None. The probe re-verifies at build time; this only
    keeps malformed sites out of the planner."""
    if not isinstance(site, dict):
        return None
    pos = site.get("pos")
    direction = site.get("direction")
    if direction not in DIRECTIONS:
        return None
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(isinstance(v, int)
                    and not isinstance(v, bool) for v in pos)):
        return None
    return {"pos": [pos[0], pos[1], pos[2]],
            "direction": direction,
            "intake_depth": _count(site.get("intake_depth")),
            "reservoir_depth": _count(
                site.get("reservoir_depth"))}


def _why(counts: dict[str, Any]) -> str:
    if counts["wounded"]:
        return (f"{counts['wounded']} wounded citizen(s) drink "
                f"only water while recuperating")
    if counts["drink"] is not None \
            and counts["drink"] <= counts["drink_warn"]:
        return (f"drink is {counts['drink']}u (warn "
                f"<={counts['drink_warn']}) with no well or "
                f"pump-fed reservoir as the emergency water "
                f"source")
    return "the fort has no well or pump-fed reservoir (water security)"


def _step(counts: dict[str, Any], decision: str, reason: str,
          action: str, kwargs: dict[str, Any],
          goal_key: str) -> dict[str, Any]:
    return {
        "priority": 2 if counts["urgent"] else 4,
        "domain": "needs", "decision": decision,
        "reason": reason, "action": action, "kwargs": kwargs,
        "goal_key": goal_key}


def _held(counts: dict[str, Any], what: str,
          goal_key: str) -> dict[str, Any]:
    msg = f"pump held: {what}"
    return _step(counts, msg,
                 f"{_why(counts)}; {what} — held named, "
                 f"never built blind",
                 "log", {"message": msg}, goal_key)


def next_pump_step(summary: Any, pump_site: Any = None,
                   workshops: Any = None,
                   workshop_site: Any = None
                   ) -> Optional[dict[str, Any]]:
    """The single next pump/reservoir step, or None when a
    pump or well exists, nobody can operate one, the
    proactive half has no verified reservoir-fill site, or
    production is in flight.

    Order: urgent-without-site held log -> unknown counts
    held -> first missing component (block at the mason,
    pipe section / corkscrew at the carpenter, building the
    workshop first when a verified workshop site is
    supplied) -> build_pump at the verified site. Operating
    the built pump is the model's call (operate_pump): an
    automatic route that starts pumping on its own is how
    forts flood, so the planner builds the reservoir fill
    and stops there.
    """
    if not isinstance(summary, dict):
        return None
    if summary.get("has_buildings") is False \
            or summary.get("has_stocks") is False:
        return None  # unknown is never "no pump / no stock"
    counts = pump_counts(summary)
    if not counts["needed"]:
        return None
    site = _valid_site(pump_site)
    if site is None:
        if counts["urgent"]:
            return _held(
                counts,
                "no verified reservoir-fill pump site "
                "(intake water >=2/7 below, discharge over "
                "an open reservoir pit) was derived — "
                "channel a pit beside water or wait for "
                "the site scan",
                "pump:site:held")
        return None  # proactive half waits for a real site
    if counts["unknown"]:
        return _held(
            counts,
            "component counts unknown for "
            + ", ".join(counts["unknown"])
            + " (collect predates the stocks keys)",
            "pump:counts:held")
    shops = workshops if isinstance(workshops, dict) else {}
    queue_routes = {
        "block": ("mason", "construct_blocks", "stone",
                  "1 stone (1 boulder makes 4 blocks)"),
        "pipe_section": ("carpenter", "make_pipe_section",
                         "wood", "1 wood"),
        "corkscrew": ("carpenter", "make_corkscrew",
                      "wood", "1 wood"),
    }
    for name in counts["missing"]:
        kind, job, raw_key, raw_label = queue_routes[name]
        shop_id = shops.get(kind)
        if not (isinstance(shop_id, int)
                and not isinstance(shop_id, bool)):
            wsite = None
            if isinstance(workshop_site, (list, tuple)) \
                    and len(workshop_site) == 3 and all(
                        isinstance(v, int)
                        and not isinstance(v, bool)
                        for v in workshop_site):
                wsite = [workshop_site[0], workshop_site[1],
                         workshop_site[2]]
            if wsite is None:
                return _held(
                    counts,
                    f"no {kind} workshop to make the {name} "
                    f"and no verified workshop site",
                    f"pump:{name}:held")
            return _step(
                counts, f"build a {kind} workshop for the pump",
                f"{_why(counts)}; the pump needs a {name} and "
                f"there is no {kind} workshop to make it",
                "build_workshop",
                {"kind": kind, "pos": wsite},
                f"pump:workshop:{kind}")
        raw = _count(summary.get(raw_key))
        if raw == 0:
            return _held(
                counts,
                f"no raw material for the {name} (needs "
                f"{raw_label})",
                f"pump:{name}:held")
        return _step(
            counts, f"make a {name} for the pump",
            f"{_why(counts)}; components "
            f"{counts['components']} — queue {job} at the "
            f"{kind} workshop ({raw_label})",
            "queue_job",
            {"building_id": shop_id, "job": job, "count": 1},
            f"pump:{name}")
    if counts["in_flight"]:
        return None  # game is making it; re-read next tick
    return _step(
        counts, "build the reservoir-fill pump",
        f"{_why(counts)}; all components in stock "
        f"{counts['components']} and site {site['pos']} "
        f"pumping {site['direction']} was verified (intake "
        f"{site['intake_depth']}/7 below, discharge over a "
        f"reservoir pit at {site['reservoir_depth']}/7; "
        f"build_pump re-verifies at build time; operating "
        f"it is a separate operate_pump decision)",
        "build_pump",
        {"pos": site["pos"], "direction": site["direction"]},
        "pump:build")


def reservoir_state(depth: Any, capacity_depth: int = 7
                    ) -> dict[str, Any]:
    """Reservoir fill state from a depth read (0-7 sevenths
    in the pit tile below the discharge). Fill fraction
    only — no days-of-supply (drawdown unmeasured). A
    malformed depth is unknown, never empty."""
    d = _count(depth)
    if d is None or d > 7:
        return {"known": False, "depth": None,
                "fill_fraction": None, "full": None,
                "well_usable": None}
    return {"known": True, "depth": d,
            "fill_fraction": d / capacity_depth,
            "full": d >= capacity_depth,
            # A well above the reservoir needs >=3/7 below it
            # (wells.WELL_MIN_DEPTH); named here so the
            # reservoir read answers the well question too.
            "well_usable": d >= 3}


def pump_snapshot_line(summary: Any) -> str:
    """The snapshot pump line, or "" when a pump/well exists
    or the need is merely proactive. One line, counts only."""
    if not isinstance(summary, dict):
        return ""
    counts = pump_counts(summary)
    if not counts["needed"] or not counts["urgent"] \
            or counts["unknown"]:
        return ""
    c = counts["components"]
    return (f"Water: no pump-fed reservoir ({_why(counts)}); "
            f"block {c['block']} pipe {c['pipe_section']} "
            f"corkscrew {c['corkscrew']}.")
