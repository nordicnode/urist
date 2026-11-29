"""Autonomous planner for the DF Agent Harness (phase 4).

The planner is a rule engine, not a model: given one observation
snapshot (plus recent events), it produces a short ordered list of
decisions, each naming one verified action from
:mod:`dfagent_harness.actions` (or a UI-keystroke action from
:mod:`dfagent_harness.ui`). The daemon executes them in order, at
most ``max_actions_per_tick`` per tick, and journals every decision
with its reason and its verified outcome.

Priority order (docs/PLANNER.md): survival needs > safety >
production > expansion. Within a tick the planner takes the FIRST
applicable decision per domain, highest priority first — one
corrective action per domain per tick, so a single bad read cannot
fire off a cascade.

Rules are pure functions of the snapshot (see :func:`decide`) so
they are unit-testable against fixture states; :class:`Planner`
adds the stateful parts (backoff after failures, cooldowns,
already-tried tracking) and executes through ``act()``.

What the planner does NOT do (documented in docs/PLANNER.md):
military squads (UI-only, unimplemented), burrow-based shelter
(no working creation API), hospital/temple/tavern zones (UI-only,
deferred), trade (no caravan on this fort yet), metal industry
(no ore/forge inputs on this fort yet).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from dfhack_rpc import DFHackClient

from .actions import act
from .loop_detector import LoopDetector
from .military import assess_threat, select_response

__all__ = [
    "Decision",
    "Planner",
    "Journal",
    "decide",
    "state_summary",
    # Thresholds (measured or adopted — see docs/PLANNER.md).
    "DRINK_WARN",
    "DRINK_CRITICAL",
    "FOOD_WARN",
    "FOOD_CRITICAL",
    "THREAT_NEAR_TILES",
    "THREAT_CRITICAL_TILES",
]

#: Stock thresholds (units). Adopted from dfkit's daemon policy via
#: docs/EVENTS.md (drink < 20 brew, food < 15 cook), for a 15-dwarf
#: fort — the fort has outgrown the 7-dwarf numbers they were tuned
#: for, so the planner scales the warn line with population (see
#: :func:`state_summary`): warn = max(base, citizens).
DRINK_WARN = 20
DRINK_CRITICAL = 5
FOOD_WARN = 15
FOOD_CRITICAL = 5

#: Threat tiers (tiles, Chebyshev distance hostile -> nearest citizen).
#: <= critical: hold the game paused until the threat moves away.
#: <= near: watch — log, and never send work designations near it.
THREAT_NEAR_TILES = 15
THREAT_CRITICAL_TILES = 5

#: How long a failed goal waits before the planner retries it (s).
DEFAULT_BACKOFF_S = 180.0

#: The stale Athelunol z=42 site constants (WORKSHOP_SITES,
#: BED_ORIGIN, FARM_SITE, FOOD_STOCKPILE_BOX) were removed
#: 2026-11-26: they were the wrong fort (Erushtathtat's surface is
#: z175) and the planner fell back to them when sites was None.
#: Area-derived sites are the only source now (sites.derive_sites
#: via the daemon); when sites is None the planner does not build.
#: Dig plan (retired 2026-11-26): the down-stair + room were hardcoded
#: Athelunol coordinates (100, 100, 42) — the wrong fort and the wrong
#: level (Erushtathtat's surface is z175). The dig site is now
#: derived from the areas by digging.derive_dig_site (the Surface
#: area + the fort centre) and passed in as ``dig_site``; when none
#: is available the planner does not dig rather than digging blind.
#: Gather area (surface shrubs — phase-2 verified tiles).
GATHER_BOX: tuple[int, ...] = (70, 87, 42, 92, 98, 42)


@dataclass
class Decision:
    """One planner decision: what to do, why, and how urgent."""

    priority: int  # lower runs first (1 = act now)
    domain: str    # threat | needs | nobles | production | expansion
    decision: str  # short imperative, e.g. "build a still"
    reason: str    # the state that triggered it, with numbers
    action: str    # act() name or "ui:<fn>"
    kwargs: dict[str, Any] = field(default_factory=dict)
    goal_key: str = ""  # backoff identity, e.g. "drink:brew"

    def to_dict(self) -> dict[str, Any]:
        return {"priority": self.priority, "domain": self.domain,
                "decision": self.decision, "reason": self.reason,
                "action": self.action, "kwargs": self.kwargs,
                "goal_key": self.goal_key}


# ----------------------------------------------------------------------
# Snapshot interpretation (pure functions over an observe state)
# ----------------------------------------------------------------------

def _summary(state: dict[str, Any]) -> dict[str, Any]:
    """Headline numbers the rules read (all from the snapshot)."""
    status = state.get("status") or {}
    stocks = state.get("stocks") or {}
    units = state.get("units") or {}
    buildings = state.get("buildings") or {}
    jobs = state.get("jobs") or {}
    items = state.get("items") or {}
    citizens = units.get("citizens") or []
    summary = {
        # Section presence: a missing section means "unknown", never
        # "zero/absent". A failed collect must not make the planner
        # build a second carpenter or queue a duplicate brew — the
        # rules below skip when the section they need is absent
        # (verified live 2026-11-26: three carpenters #15/#17/#21,
        # one per tick whose buildings section failed).
        "has_buildings": "buildings" in state,
        "has_stocks": "stocks" in state,
        "has_units": "units" in state,
        "has_jobs": "jobs" in state,
        "has_items": "items" in state,
        "tick": status.get("year_tick"),
        "year": status.get("year"),
        "paused": status.get("paused"),
        "citizens": len(citizens),
        "animals": (status.get("population") or {}).get("animals", 0),
        "hostiles": units.get("hostiles") or [],
        "drink": stocks.get("drink_units") or 0,
        "food": stocks.get("food_units") or 0,
        "wood": stocks.get("wood_units") or 0,
        "stone": stocks.get("stone_units") or 0,
        "seeds": stocks.get("seeds_units") or 0,
        # Barrels for brewing are EMPTY barrels (stocks.lua counts
        # them since 2026-11-27): a barrel holding drink cannot take
        # a brew. Fall back to the total when an older collect has
        # no empty_barrels key.
        "barrels": stocks.get("empty_barrels",
                              stocks.get("barrels")) or 0,
        "buildings": buildings.get("list") or [],
        "building_summary": {e.get("type"): e.get("count") or 0
                             for e in buildings.get("summary") or []},
        "jobs": jobs.get("list") or [],
        "manager_orders": jobs.get("manager_orders") or [],
        "items_by_type": {e.get("type"): e.get("units", 0)
                          for e in items.get("by_type") or []},
        "by_material": stocks.get("by_material") or [],
        "citizen_list": citizens,
    }
    return summary


def state_summary(state: dict[str, Any]) -> dict[str, Any]:
    """Public wrapper for :func:`_summary` (tests + daemon)."""
    return _summary(state)


def _workshop(summary: dict[str, Any], subtype: str) -> Optional[dict]:
    for b in summary["buildings"]:
        if b.get("type") == "Workshop" and b.get("subtype") == subtype:
            return b
    return None


def _count_jobs(summary: dict[str, Any], job_type: str) -> int:
    return sum(1 for j in summary["jobs"] if j.get("type") == job_type)


def _brewable_plants(summary: dict[str, Any]) -> int:
    """Brewable plant units in stock — see materials.brewable_plants.
    The rule lives there so it cannot drift across the three copies
    again (2026-11-27, external review C3)."""
    from . import materials as _materials
    return _materials.brewable_plants(
        {"by_material": summary.get("by_material") or []})


def _proposal_text(proposal: dict[str, Any]) -> str:
    """One-line rendering of a military proposal for the model.

    The proposal's reason (the numbers on both sides), then the
    proposed/blocked steps with their detail, the refusals, and the
    proposed alert. The model reads this and decides — the harness
    never acts on a proposal by itself.
    """
    parts = [proposal["reason"]]
    steps = [f"{s['stage']}: {s['detail']}"
             for s in proposal["steps"]
             if s["status"] in ("propose", "blocked")]
    if steps:
        parts.append("Steps: " + "; ".join(steps))
    refusals = [f"{r['action']} refused ({r['reason']})"
                for r in proposal["refusals"]]
    if refusals:
        parts.append("Refusals: " + "; ".join(refusals))
    if proposal.get("alert"):
        parts.append(f"Proposed alert: {proposal['alert']}.")
    return " ".join(parts)


def _nearest_hostile_distance(summary: dict[str, Any]) -> Optional[int]:
    """Chebyshev distance from the nearest hostile to the nearest
    citizen, or None when there are no hostiles/citizens."""
    hostiles = summary["hostiles"]
    citizens = summary["citizen_list"]
    if not hostiles or not citizens:
        return None
    best: Optional[int] = None
    for h in hostiles:
        hp = h.get("pos") or []
        if len(hp) != 3:
            continue
        for c in citizens:
            cp = c.get("pos") or []
            if len(cp) != 3:
                continue
            d = max(abs(hp[0] - cp[0]), abs(hp[1] - cp[1]))
            if hp[2] != cp[2]:
                d += 10  # different z-level: not an immediate threat
            if best is None or d < best:
                best = d
    return best


def _wounded(summary: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in summary["citizen_list"]
            if (c.get("wound_count") or 0) > 0]


def _distressed(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """Citizens past a measured distress line (EVENTS.md)."""
    out = []
    for c in summary["citizen_list"]:
        counters = c.get("counters") or {}
        stress = c.get("stress") or {}
        kinds = []
        if (counters.get("hunger") or 0) >= 50_000:
            kinds.append("starving")
        if (counters.get("thirst") or 0) >= 30_000:
            kinds.append("thirsty")
        if (counters.get("sleepiness") or 0) >= 60_000:
            kinds.append("exhausted")
        if (stress.get("category") in (0, 1)):
            kinds.append("stressed")
        if kinds:
            out.append({"id": c.get("id"), "name": c.get("name"),
                        "kinds": kinds})
    return out


# ----------------------------------------------------------------------
# Rules: decide(state, events) -> ordered decisions (pure)
# ----------------------------------------------------------------------

def decide(state: dict[str, Any],
           events: Optional[list[dict[str, Any]]] = None,
           manager: Optional[bool] = None,
           blocked: Optional[frozenset] = None,
           dig_site: Optional[dict[str, Any]] = None,
           sites: Optional[dict[str, Any]] = None,
           gather_box: Optional[tuple[int, ...]] = None,
           readiness: Optional[dict[str, Any]] = None
           ) -> list[Decision]:
    """Decide what to do next from one snapshot (+ recent events).

    ``manager`` overrides the noble read (the daemon passes the
    probe_nobles result; None means "unknown — do not decide on
    nobles this tick"). ``blocked`` is the set of goal keys in
    backoff (the planner passes its failed goals): blocked decisions
    are dropped, and suppression rules ignore blocked goals — so a
    failed still build does not also block the carpenter and the dig
    that could unblock it. ``dig_site`` is the area-derived dig site
    (digging.derive_dig_site: {"stairs", "room"}); when None the
    planner does not dig — the hardcoded coordinates are gone, and
    digging blind is worse than not digging. ``sites`` is the
    area-derived site dict (sites.derive_sites: workshop_sites,
    bed_origin, farm_site, food_stockpile_box); when None the
    planner does NOT build — the stale Athelunol z=42 constants
    (WORKSHOP_SITES etc.) were removed as the fallback 2026-11-26:
    area-derived sites are the source, and building blind at z=42
    on the wrong fort is worse than not building. Callers that need
    build decisions (the offline tests) pass explicit sites.
    ``gather_box`` is the shrub-probed gather box (the daemon
    derives it, like the dig site); when None the planner falls
    back to GATHER_BOX. ``readiness`` is the fort-readiness dict
    (military._readiness_block shape: squads, forge, sealable,
    traps, weapons/armor stocked); None means "unknown, never
    zero" — until the phase-2 observation lands, the only threat
    responses possible are hold_paused, watch, and none.
    Returns decisions sorted by priority.
    """
    s = _summary(state)
    decisions: list[Decision] = []
    events = events or []
    blocked = blocked or frozenset()
    # The sites: the daemon's area-derived ones when provided. When
    # sites is None (or a key is missing) the planner does NOT build
    # — no fallback to the stale Athelunol z=42 constants (removed
    # 2026-11-26). An empty workshop_sites list means "no free site";
    # a None bed_origin / farm_site / food_box means "no site".
    # The build rules below guard on these, so a missing site skips
    # the build instead of crashing or building blind.
    if sites is None:
        workshop_sites: list[tuple[int, int, int]] = []
        bed_origin = None
        farm_site = None
        food_box = None
    else:
        workshop_sites = sites.get("workshop_sites") or []
        bed_origin = sites.get("bed_origin")
        farm_site = sites.get("farm_site")
        food_box = sites.get("food_stockpile_box")
    gather = gather_box or GATHER_BOX

    def _blocked(key: str) -> bool:
        return key in blocked

    # Section gates (see _summary): a rule that needs a section
    # skips when that section is absent. "Unknown" is never read as
    # "zero" or "none" — that is how the fort ended up with three
    # carpenters.
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    has_u = s["has_units"]
    has_j = s["has_jobs"]
    has_i = s["has_items"]

    # -- 1. Threats (safety) -------------------------------------------
    # Military assessment (military.py): the tier and the response
    # come from the module, so the planner's threat decisions and
    # the snapshot's Military section agree on the numbers. Until
    # the readiness observation lands (MILITARY.md phase 2), the
    # only responses possible are hold_paused, watch, and none —
    # exactly what this section did before. The old inline
    # distance block is gone; _nearest_hostile_distance is still
    # used by the daemon's threat-hold in _planner_tick (it
    # journals "threat_hold" and holds the game paused at dist
    # <= 5). Note: the module's _chebyshev counts |dz| in the max,
    # the planner's did not — so a hostile many z-levels away can
    # read "far" (no decision) where the old code said "near"
    # (watch). The critical tier cannot diverge: a critical hold
    # needs dz == 0, where both distances are identical.
    if has_u:
        assessment = assess_threat(state, readiness=readiness)
        proposal = select_response(assessment)
        response = proposal["response"]
        if response == "hold_paused":
            decisions.append(Decision(
                1, "threat",
                "hold the fort: hostile within 5 tiles of a citizen",
                proposal["reason"],
                "pause", {"paused": True},
                goal_key="threat:hold"))
        elif response == "watch":
            decisions.append(Decision(
                2, "threat",
                "watch hostile, keep work away from it",
                proposal["reason"],
                "log", {"message": "hostile near, watching"},
                goal_key="threat:watch"))
        elif response in ("seal_and_wait", "muster_at_choke"):
            # No harness action seals or musters yet (MILITARY.md
            # phases 5/8/9): the proposal is logged for the model
            # to decide on, never auto-executed. commits_to_fight
            # is True only for muster — the model must approve it.
            text = _proposal_text(proposal)
            title = ("muster at the choke point (proposal, needs "
                     "approval)" if response == "muster_at_choke"
                     else "seal the entrance and wait (proposal, "
                     "needs approval)")
            decisions.append(Decision(
                1, "threat", title, text,
                "log", {"message": text},
                goal_key="threat:propose"))
        elif response == "stand_down":
            decisions.append(Decision(
                3, "threat",
                "stand down: no hostiles remain",
                proposal["reason"],
                "log", {"message": proposal["reason"]},
                goal_key="threat:stand_down"))
        # "none" -> no decision.

    # -- 2. Survival: drink --------------------------------------------
    citizens = max(s["citizens"], 1)
    drink_warn = max(DRINK_WARN, citizens)
    drink = s["drink"]
    still = _workshop(s, "Still")
    if has_s and has_b and drink <= DRINK_CRITICAL:
        if still is not None:
            brewable = _brewable_plants(s)
            queued = _count_jobs(s, "CustomReaction")
            if has_j and brewable > 0 and s["barrels"] > 0 \
                    and queued == 0:
                decisions.append(Decision(
                    1, "needs", "brew drink now",
                    f"drink {drink}u (critical <= {DRINK_CRITICAL}) with "
                    f"{brewable} brewable plant units and "
                    f"{s['barrels']} empty barrels; still #{still['id']} idle",
                    "queue_job",
                    {"building_id": still["id"], "job": "brew",
                     "count": min(5, brewable)},
                    goal_key="drink:brew"))
            elif brewable == 0:
                decisions.append(Decision(
                    1, "needs", "gather plants for brewing",
                    f"drink {drink}u (critical) and no brewable plants "
                    f"in stock — gather surface shrubs",
                    "designate_gather", {"box": list(gather)},
                    goal_key="drink:gather"))
            elif s["barrels"] == 0:
                carpenter0 = _workshop(s, "Carpenters")
                if carpenter0 is not None:
                    decisions.append(Decision(
                        1, "needs", "make barrels for brewing",
                        f"drink {drink}u (critical), brewable plants "
                        f"available, but 0 empty barrels",
                        "queue_job",
                        {"building_id": carpenter0["id"],
                         "job": "make_barrel", "count": 3},
                        goal_key="drink:barrels"))
                else:
                    # No verified workshop site, no build: the
                    # action would have nowhere to place it.
                    if len(workshop_sites) > 1:
                        decisions.append(Decision(
                            1, "needs", "build a carpenter (no barrels)",
                            f"drink {drink}u (critical), brewable plants "
                            f"available, but 0 barrels and no carpenter "
                            f"to make them",
                            "build_workshop",
                            {"kind": "carpenter",
                             "pos": list(workshop_sites[1])},
                            goal_key="drink:barrels"))
        else:
            # No verified workshop site, no build.
            if workshop_sites:
                decisions.append(Decision(
                    1, "needs", "build a still (drink critical)",
                    f"drink {drink}u (critical <= {DRINK_CRITICAL}) and no "
                    f"still exists — wood {s['wood']}u, stone {s['stone']}u",
                    "build_workshop",
                    {"kind": "still", "pos": list(workshop_sites[0])},
                    goal_key="drink:still"))
    elif has_s and has_b and drink <= drink_warn:
        if has_j and still is not None and _brewable_plants(s) > 0 \
                and s["barrels"] > 0 \
                and _count_jobs(s, "CustomReaction") == 0:
            decisions.append(Decision(
                3, "needs", "brew drink (stock low)",
                f"drink {drink}u (warn <= {drink_warn}) — top up",
                "queue_job",
                {"building_id": still["id"], "job": "brew", "count": 3},
                goal_key="drink:brew"))

    # -- 2b. Survival: food --------------------------------------------
    food_warn = max(FOOD_WARN, citizens)
    food = s["food"]
    kitchen = _workshop(s, "Kitchen")
    if has_s and has_b and food <= FOOD_CRITICAL:
        if has_j and kitchen is not None \
                and _count_jobs(s, "PrepareMeal") == 0:
            decisions.append(Decision(
                1, "needs", "cook a meal (food critical)",
                f"food {food}u (critical <= {FOOD_CRITICAL}); kitchen "
                f"#{kitchen['id']} idle",
                "queue_job",
                {"building_id": kitchen["id"], "job": "cook",
                 "count": 2},
                goal_key="food:cook"))
        elif kitchen is None:
            decisions.append(Decision(
                2, "needs", "gather plants for food",
                f"food {food}u (critical) and no kitchen — gather "
                f"surface shrubs for raw food now",
                "designate_gather", {"box": list(gather)},
                goal_key="food:gather"))
    elif has_s and has_b and food <= food_warn:
        if has_j and kitchen is not None \
                and _count_jobs(s, "PrepareMeal") == 0:
            decisions.append(Decision(
                3, "needs", "cook a meal (food low)",
                f"food {food}u (warn <= {food_warn}) — top up",
                "queue_job",
                {"building_id": kitchen["id"], "job": "cook",
                 "count": 2},
                goal_key="food:cook"))

    # -- 2c. Distress (starving/thirsty/wounded) ------------------------
    distressed = _distressed(s)
    if distressed:
        names = ", ".join(
            f"{d['name']} ({'/'.join(d['kinds'])})" for d in distressed)
        decisions.append(Decision(
            1, "needs", "a dwarf is in distress",
            f"{len(distressed)} citizen(s) past a distress line: "
            f"{names} — check drink/food stocks first (the usual "
            f"cause); no hospital zone exists yet (see PLANNER.md)",
            "log", {"message": f"distress: {names}"},
            goal_key="needs:distress"))

    # -- 3. Nobles (manager gates all manager orders) -------------------
    if manager is False:
        # Appoint the expedition leader (first adult citizen) — the
        # daemon resolves the unit id; the decision names the rule.
        leader = next((c for c in s["citizen_list"]
                       if c.get("profession") != "Dwarven Child"), None)
        if leader is not None:
            decisions.append(Decision(
                2, "nobles", "appoint a manager",
                "no manager appointed — manager orders are never "
                "worked without one (verified live)",
                "ui:appoint_noble",
                {"position": "manager", "unit_id": leader["id"]},
                goal_key="nobles:manager"))

    # -- 4. Production: workshops ---------------------------------------
    carpenter = _workshop(s, "Carpenters")
    if has_b and has_s and carpenter is None and s["wood"] >= 1 \
            and len(workshop_sites) > 1 \
            and not any(
            d.goal_key == "drink:still" and not _blocked(d.goal_key)
            for d in decisions):
        decisions.append(Decision(
            4, "production", "build a carpenter's workshop",
            f"no carpenter's workshop; wood {s['wood']}u — needed "
            f"for beds and barrels",
            "build_workshop",
            {"kind": "carpenter", "pos": list(workshop_sites[1])},
            goal_key="production:carpenter"))
    if has_b and has_s and kitchen is None and s["stone"] >= 1 \
            and len(workshop_sites) > 2:
        decisions.append(Decision(
            4, "production", "build a kitchen",
            f"no kitchen; stone {s['stone']}u — needed to cook meals",
            "build_workshop",
            {"kind": "kitchen", "pos": list(workshop_sites[2])},
            goal_key="production:kitchen"))

    # -- 4b. Beds --------------------------------------------------------
    beds = s["building_summary"].get("Bed", 0)
    bed_items = s["items_by_type"].get("BED", 0)
    if has_b and has_i and carpenter is not None \
            and beds < s["citizens"]:
        if bed_items > 0 and bed_origin is not None:
            # Place beds in a grid from bed_origin; find the first
            # free 1x1 the daemon will verify (site check happens in
            # the action). Queue one placement per tick.
            idx = beds
            pos = [bed_origin[0] + (idx % 5),
                   bed_origin[1] + (idx // 5),
                   bed_origin[2]]
            decisions.append(Decision(
                4, "production", "place a bed",
                f"{beds} beds for {s['citizens']} citizens; "
                f"{bed_items} bed item(s) in stock",
                "build_furniture",
                {"kind": "Bed", "pos": pos},
                goal_key="production:bed"))
        elif has_s and has_j and s["wood"] >= 1 \
                and _count_jobs(s, "CustomReaction") == 0:
            decisions.append(Decision(
                4, "production", "make beds at the carpenter",
                f"{beds} beds for {s['citizens']} citizens and no bed "
                f"items in stock; wood {s['wood']}u",
                "queue_job",
                {"building_id": carpenter["id"], "job": "make_bed",
                 "count": min(3, s["wood"])},
                goal_key="production:make_bed"))

    # -- 5. Expansion: digging for stone + farm space -------------------
    # The dig site is area-derived (digging.derive_dig_site), never
    # hardcoded: a down-stair on the Surface near the fort centre,
    # then a room one z-level below. The action is dig_to_completion
    # (check -> designate -> job -> terrain change), not a bare
    # designation. No site, no dig.
    if has_s and s["stone"] == 0 and dig_site is not None and not any(
            d.goal_key.startswith("drink:") and not _blocked(d.goal_key)
            for d in decisions):
        stairs = dig_site["stairs"]
        decisions.append(Decision(
            5, "expansion", "dig down for stone",
            "stone 0u — no mason/kitchen/still-from-stone until the "
            "fort digs below the surface",
            "dig_to_completion",
            {"box": [stairs[0], stairs[1], stairs[2],
                     stairs[0], stairs[1], stairs[2]],
             "mode": "down-stair",
             # The embark level rides with the site so the dig
             # action's site check can tell surface from cavern/dug
             # space (2026-11-27, external review Table 5 row 6).
             "surface_z": dig_site.get("surface_z")},
            goal_key="expansion:dig"))
    if has_b and s["building_summary"].get("Stockpile", 0) == 0 \
            and food_box is not None:
        # Programmatic stockpile (create_stockpile, constructBuilding
        # abstract=true) — the ui:create_stockpile keystroke route is
        # forbidden for game actions. The box is the verified 5x5
        # stockpile site from the daemon's placement cache.
        decisions.append(Decision(
            5, "expansion", "create a food stockpile",
            "no stockpile yet — food sits where it falls and rots; "
            "a food stockpile near the fort keeps it hauled in",
            "create_stockpile",
            {"category": "food",
             "pos": [food_box[0], food_box[1], food_box[2]],
             "width": food_box[3] - food_box[0] + 1,
             "height": food_box[4] - food_box[1] + 1},
            goal_key="expansion:food-stockpile"))
    # Farm plot once a still exists and seeds are on hand (surface
    # plot first; underground when the dug room exists).
    farm_plots = s["building_summary"].get("FarmPlot", 0)
    if has_b and has_s and farm_plots == 0 and s["seeds"] >= 5 \
            and still is not None and farm_site is not None:
        decisions.append(Decision(
            5, "expansion", "build a farm plot",
            f"{s['seeds']} seeds in stock and no farm plot — surface "
            f"plot first (underground when dug)",
            "build_farm_plot",
            {"x": farm_site[0], "y": farm_site[1], "z": farm_site[2],
             "width": 3, "height": 3},
            goal_key="expansion:farm"))

    decisions.sort(key=lambda d: (d.priority, d.domain))
    # Dedup identical actions (same act + kwargs): the drink-gather
    # and food-gather rules can both fire on the same box in one
    # tick — running designate_gather twice is a no-op re-mark, so
    # keep only the first (highest-priority) copy.
    seen: set[tuple[str, str]] = set()
    deduped: list[Decision] = []
    for d in decisions:
        key = (d.action, json.dumps(d.kwargs, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(d)
    return [d for d in deduped if d.goal_key not in blocked]


# ----------------------------------------------------------------------
# Journal (SQLite): every decision + outcome, queryable by the daemon
# ----------------------------------------------------------------------

class Journal:
    """Append-only SQLite journal for planner decisions and daemon
    events. One file in the daemon state dir (``journal.db``)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        tick INTEGER,
        year INTEGER,
        priority INTEGER NOT NULL,
        domain TEXT NOT NULL,
        decision TEXT NOT NULL,
        reason TEXT NOT NULL,
        action TEXT NOT NULL,
        goal_key TEXT NOT NULL,
        ok INTEGER,
        result TEXT,
        took_ms INTEGER
    );
    CREATE TABLE IF NOT EXISTS daemon_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        tick INTEGER,
        kind TEXT NOT NULL,
        detail TEXT
    );
    CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        expression TEXT NOT NULL,
        task TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 5,
        created_at REAL NOT NULL,
        done INTEGER NOT NULL DEFAULT 0
    );
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.executescript(self.SCHEMA)
        self._db.commit()

    def log_decision(self, decision: Decision, tick: Optional[int],
                     year: Optional[int], ok: Optional[bool] = None,
                     result: Optional[str] = None,
                     took_ms: Optional[int] = None) -> int:
        cur = self._db.execute(
            "INSERT INTO decisions (at, tick, year, priority, domain, "
            "decision, reason, action, goal_key, ok, result, took_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), tick, year, decision.priority, decision.domain,
             decision.decision, decision.reason, decision.action,
             decision.goal_key,
             None if ok is None else (1 if ok else 0),
             result, took_ms))
        self._db.commit()
        return cur.lastrowid

    def log_event(self, kind: str, detail: str = "",
                  tick: Optional[int] = None) -> int:
        cur = self._db.execute(
            "INSERT INTO daemon_events (at, tick, kind, detail) "
            "VALUES (?, ?, ?, ?)",
            (time.time(), tick, kind, detail))
        self._db.commit()
        return cur.lastrowid

    def recent_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT at, tick, year, priority, domain, decision, reason, "
            "action, goal_key, ok, result, took_ms FROM decisions "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        keys = ("at", "tick", "year", "priority", "domain", "decision",
                "reason", "action", "goal_key", "ok", "result", "took_ms")
        return [dict(zip(keys, r)) for r in rows]

    def decisions_in_range(self, tick_start: int,
                           tick_end: int) -> list[dict[str, Any]]:
        """Decisions whose tick falls in [tick_start, tick_end],
        oldest first. The fortress-history season record counts
        jobs/buildings from these (docs/HISTORY.md wiring point 1).
        """
        rows = self._db.execute(
            "SELECT at, tick, year, priority, domain, decision, reason, "
            "action, goal_key, ok, result, took_ms FROM decisions "
            "WHERE tick >= ? AND tick <= ? ORDER BY id ASC",
            (tick_start, tick_end)).fetchall()
        keys = ("at", "tick", "year", "priority", "domain", "decision",
                "reason", "action", "goal_key", "ok", "result", "took_ms")
        return [dict(zip(keys, r)) for r in rows]

    def recent_events(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT at, tick, kind, detail FROM daemon_events "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        keys = ("at", "tick", "kind", "detail")
        return [dict(zip(keys, r)) for r in rows]

    def decision_counts(self) -> dict[str, int]:
        rows = self._db.execute(
            "SELECT domain, COUNT(*) FROM decisions GROUP BY domain"
            ).fetchall()
        return {d: n for d, n in rows}

    # -- goals -----------------------------------------------------------
    def create_goal(self, name: str, expression: str, task: str,
                    priority: int = 5) -> int:
        cur = self._db.execute(
            "INSERT INTO goals (name, expression, task, priority, "
            "created_at) VALUES (?, ?, ?, ?, ?)",
            (name, expression, task, priority, time.time()))
        self._db.commit()
        return cur.lastrowid

    def list_goals(self) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, name, expression, task, priority, created_at, "
            "done FROM goals ORDER BY priority, id").fetchall()
        keys = ("id", "name", "expression", "task", "priority",
                "created_at", "done")
        return [dict(zip(keys, r)) for r in rows]

    def get_goal(self, goal_id: int) -> Optional[dict[str, Any]]:
        row = self._db.execute(
            "SELECT id, name, expression, task, priority, created_at, "
            "done FROM goals WHERE id = ?", (goal_id,)).fetchone()
        if row is None:
            return None
        keys = ("id", "name", "expression", "task", "priority",
                "created_at", "done")
        return dict(zip(keys, row))

    def mark_goal_done(self, goal_id: int) -> bool:
        cur = self._db.execute(
            "UPDATE goals SET done = 1 WHERE id = ?", (goal_id,))
        self._db.commit()
        return cur.rowcount > 0

    def delete_goal(self, goal_id: int) -> bool:
        cur = self._db.execute(
            "DELETE FROM goals WHERE id = ?", (goal_id,))
        self._db.commit()
        return cur.rowcount > 0

    def close(self) -> None:
        self._db.close()


# ----------------------------------------------------------------------
# Planner: decide + execute (stateful: backoff, cooldowns)
# ----------------------------------------------------------------------

class Planner:
    """Runs :func:`decide` against live state and executes the top
    decisions through the verified action layer.

    ``execute`` takes at most ``max_actions_per_tick`` decisions per
    tick (default 2), skipping goals in backoff (a failure waits
    ``backoff_s`` before retry) and decisions whose action is "log"
    (recorded, not executed). The game is left paused by the action
    layer after every action; the daemon owns unpausing.
    """

    def __init__(self, client: DFHackClient, journal: Journal,
                 backoff_s: float = DEFAULT_BACKOFF_S,
                 max_actions_per_tick: int = 2,
                 display: str = ":99",
                 ui_appoint: Optional[Callable[..., dict]] = None,
                 ui_stockpile: Optional[Callable[..., dict]] = None,
                 lock: Optional[threading.RLock] = None,
                 ) -> None:
        self.client = client
        self.journal = journal
        self.backoff_s = backoff_s
        self.max_actions_per_tick = max_actions_per_tick
        self.display = display
        self._ui_appoint = ui_appoint
        self._ui_stockpile = ui_stockpile
        # The daemon's RPC lock, for the postcondition verifier's
        # paused read (R2-2): paused_read requires the caller to
        # hold the lock so no other thread can unpause between the
        # pause check and the read. None (tests, standalone use)
        # means verification is skipped (unverifiable), never an
        # unsafe read.
        self._lock = lock
        self._last_attempt: dict[str, float] = {}
        self._last_failure: dict[str, float] = {}
        # R2-1 loop detector: one instance per daemon run, fed once
        # per executed action. _loop_logged maps (kind, goal_key) to
        # the highest severity already journalled, so a verdict is
        # logged once per episode and again on each escalation.
        self._loop_detector = LoopDetector()
        self._loop_logged: dict[tuple[str, str], int] = {}
        self.ticks = 0
        self.decisions_made = 0
        self.actions_ok = 0
        self.actions_failed = 0

    # -- one tick --------------------------------------------------------
    def tick(self, state: dict[str, Any],
             events: Optional[list[dict[str, Any]]] = None,
             manager: Optional[bool] = None,
             dig_site: Optional[dict[str, Any]] = None,
             sites: Optional[dict[str, Any]] = None,
             gather_box: Optional[tuple[int, ...]] = None,
             placement: Optional[dict[str, Any]] = None,
             from_pos: Optional[tuple[int, int, int]] = None
             ) -> list[dict[str, Any]]:
        """Decide + execute. Returns one journal-ready record per
        decision considered (executed, logged, or skipped).
        ``dig_site`` is the area-derived dig site, ``sites`` the
        area-derived site dict, ``gather_box`` the shrub-probed
        gather box (see decide). ``placement`` is the daemon's
        verified-site cache and ``from_pos`` the walkable origin —
        both are forwarded to the placement-aware build actions so
        a site-not-free failure names a verified alternative.
        """
        self.ticks += 1
        s = _summary(state)
        tick = s["tick"]
        year = s["year"]
        records: list[dict[str, Any]] = []
        now = time.time()
        blocked = frozenset(
            k for k, t in self._last_failure.items()
            if now - t < self.backoff_s)
        try:
            decisions = decide(state, events, manager=manager,
                               blocked=blocked, dig_site=dig_site,
                               sites=sites, gather_box=gather_box)
        except Exception as exc:  # noqa: BLE001 - planner must not die
            self.journal.log_event(
                "planner_error", f"decide() failed: {exc}", tick=tick)
            return records
        executed = 0
        for d in decisions:
            if executed >= self.max_actions_per_tick:
                records.append({**d.to_dict(), "status": "deferred",
                                "ok": None})
                continue
            now = time.time()
            last_fail = self._last_failure.get(d.goal_key, 0.0)
            if now - last_fail < self.backoff_s:
                records.append({**d.to_dict(), "status": "backoff",
                                "ok": None})
                continue
            self.decisions_made += 1
            if d.action == "log":
                self.journal.log_decision(d, tick, year, ok=True,
                                          result="logged")
                records.append({**d.to_dict(), "status": "logged",
                                "ok": True})
                continue
            if d.action == "pause":
                try:
                    from .actions import set_paused
                    set_paused(self.client, bool(d.kwargs.get("paused")))
                    self.journal.log_decision(d, tick, year, ok=True,
                                              result="paused")
                    records.append({**d.to_dict(), "status": "executed",
                                    "ok": True})
                    executed += 1
                except Exception as exc:  # noqa: BLE001
                    self._last_failure[d.goal_key] = now
                    self.journal.log_decision(d, tick, year, ok=False,
                                              result=str(exc))
                    records.append({**d.to_dict(), "status": "failed",
                                    "ok": False})
                continue
            if d.action.startswith("ui:"):
                ok, result = self._run_ui(d)
                self._record(d, tick, year, ok, result, now, records)
                self._feed_loop_detector(d, ok, tick, now)
                if ok:
                    executed += 1
                continue
            started = time.monotonic()
            result = act(self.client, d.action, state=state,
                         placement=placement, from_pos=from_pos,
                         **d.kwargs)
            took_ms = round((time.monotonic() - started) * 1000)
            # The recorded result carries the fix (layer 4) so the
            # journal shows cause AND fix, and the loop detector can
            # see whether the next attempt changed approach.
            recorded = result.reason
            if result.fix:
                recorded = f"{result.reason} {result.fix}"
            # R2-2: verify the claimed effect against a fresh
            # paused state. A fail means the action reported ok but
            # its effect is absent — journal it and treat the
            # action as failed for backoff / loop-detector purposes.
            # A pass or unverifiable leaves the action's own ok.
            verdict = self._verify_postcondition(d, state)
            postcondition_failed = (
                verdict is not None and verdict.outcome == "fail")
            effective_ok = result.ok and not postcondition_failed
            if postcondition_failed:
                recorded = (f"{recorded} [postcondition failed: "
                            f"{verdict.reason}]")
                self.journal.log_event(
                    "postcondition_failed",
                    f"{d.action} {d.kwargs} :: {verdict.reason}",
                    tick=tick)
            self._record(d, tick, year, effective_ok, recorded, now,
                         records, took_ms=took_ms)
            self._feed_loop_detector(d, effective_ok, tick, now)
            self._last_attempt[d.goal_key] = now
            if effective_ok:
                self.actions_ok += 1
                executed += 1
            else:
                self.actions_failed += 1
                # A failed attempt waits out the backoff; a
                # transport failure (unknown outcome) does not count
                # as a goal failure — the next tick re-reads. (The
                # old code listed the three non-transport kinds and
                # then re-checked != "transport" inside — dead, since
                # the outer tuple already excluded it. 2026-11-27,
                # external review Table 4 row 9.) A postcondition
                # fail backs off even on a transport error: the
                # verifier independently confirmed the effect absent.
                if (result.error_kind != "transport"
                        or postcondition_failed):
                    self._last_failure[d.goal_key] = now
        return records

    def _verify_postcondition(self, d: Decision,
                              state_before: dict[str, Any]
                              ) -> Optional[Any]:
        """Verify one executed action's claimed effect (R2-2).

        Collects a fresh PAUSED state right after the action and
        checks the effect against the tick's before-state. Returns
        the Verdict, or None when verification could not run (no
        RPC lock, read refused, malformed input) — the caller
        treats None as unverifiable, never as a failure.
        """
        if self._lock is None:
            return None
        try:
            from . import observe
            from .postcondition import verify as verify_postcondition
            from .read_safety import paused_read
            with self._lock:
                state_after = paused_read(
                    self.client,
                    lambda: observe.collect(self.client))
            return verify_postcondition(d.action, d.kwargs,
                                        state_before, state_after)
        except Exception:  # noqa: BLE001 - verification is advisory;
            # a failed check must not turn a good action bad, and a
            # refused read means the effect is simply unverifiable.
            return None

    def _feed_loop_detector(self, d: Decision, ok: bool,
                            tick: Optional[int], now: float) -> None:
        """Feed one executed action to the loop detector (R2-1)
        and act on any verdict it returns."""
        self._handle_loop_verdict(
            self._loop_detector.observe(
                d.action, d.kwargs, d.reason,
                ok=ok, tick=tick, goal_key=d.goal_key),
            tick, now)

    def _handle_loop_verdict(self, verdict: Optional[dict[str, Any]],
                             tick: Optional[int], now: float) -> None:
        """Act on a loop-detector verdict (R2-1).

        Severity 1 logs once per episode; severity >= 2 also puts
        the goal into backoff and tells the detector an intervention
        happened, so a later recurrence escalates instead of
        re-warning. A verdict is never allowed to end the tick or
        the run — a loop is a planning failure, not a game failure.
        """
        if verdict is None:
            return
        kind = str(verdict.get("kind", ""))
        goal_key = str(verdict.get("goal_key", ""))
        severity = int(verdict.get("severity", 1))
        key = (kind, goal_key)
        if self._loop_logged.get(key, 0) >= severity:
            return  # same open episode, already logged at this level
        self._loop_logged[key] = severity
        detail = (f"{kind} loop: {verdict.get('action')} "
                  f"goal={goal_key or '-'} "
                  f"count={verdict.get('count')} "
                  f"severity={severity} "
                  f"ticks={verdict.get('ticks')} :: "
                  f"{verdict.get('suggestion')}")
        self.journal.log_event("loop_detected", detail, tick=tick)
        if severity >= 2 and goal_key:
            self._last_failure[goal_key] = now
            self._loop_detector.note_intervention(goal_key)

    def _record(self, d: Decision, tick: Optional[int],
                year: Optional[int], ok: bool, result: str, now: float,
                records: list[dict[str, Any]],
                took_ms: Optional[int] = None) -> None:
        self.journal.log_decision(d, tick, year, ok=ok, result=result,
                                  took_ms=took_ms)
        records.append({**d.to_dict(),
                        "status": "executed" if ok else "failed",
                        "ok": ok, "result": result})

    def _run_ui(self, d: Decision) -> tuple[bool, str]:
        """Run a ui: action (keystroke menu). Returns (ok, reason)."""
        name = d.action[3:]
        try:
            if name == "appoint_noble" and self._ui_appoint is not None:
                out = self._ui_appoint(
                    self.client, d.kwargs["position"],
                    d.kwargs["unit_id"], display=self.display)
                return bool(out.get("ok")), str(out.get("reason"))
            if name == "create_stockpile" and self._ui_stockpile is not None:
                out = self._ui_stockpile(
                    self.client, tuple(d.kwargs["box"]),
                    d.kwargs.get("category", "f"),
                    display=self.display)
                return bool(out.get("ok")), str(out.get("reason"))
        except Exception as exc:  # noqa: BLE001 - UI failure is a result
            return False, f"ui action {name} failed: {exc}"
        return False, f"no UI handler for {name}"

    # -- status ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {"ticks": self.ticks,
                "decisions_made": self.decisions_made,
                "actions_ok": self.actions_ok,
                "actions_failed": self.actions_failed,
                "goals_in_backoff": len(self._last_failure)}
