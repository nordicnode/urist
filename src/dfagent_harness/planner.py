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
military squads (UI-only, unimplemented), temple/tavern zones (UI-only,
deferred), trade (no caravan on this fort yet), metal industry
(no ore/forge inputs on this fort yet). Hospital zones ARE built
by the planner (rule 2e, R2-11: create_zone with zone_type
"hospital" on a verified site, then staffing, then supplies).
"""

from __future__ import annotations

import functools
import json
import re
import sqlite3
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from dfhack_rpc import DFHackClient

from .actions import (ActionResult, WORKSHOP_CONSTRUCTION_LABORS,
                      act)
from .clock import absolute_tick_from_state
from .death_backfill import parse_refuted_death_detail
from .events import same_fort_save
from .loop_detector import LoopDetector
from .military import (assess_threat, doors_in_state, locked_doors,
                       select_response, unlocked_doors)
from .moods import (INSANE_MOOD_ID_TO_NAME, INSANE_MOOD_NAMES,
                    detect_moods, is_insane as _is_mood_insane,
                    plan_mood_response)
from .justice import (crime_discovered, crime_is_open,
                      jail_inventory, mandate_watch,
                      occupied_from_punishments, parse_justice_probe,
                      punishment_readiness, staffing)
from .store import TICKS_PER_DAY, TICKS_PER_YEAR
from .wood_supply import WOOD_FLOOR
from .stone_supply import STONE_FLOOR
from .stone_supply import stone_stockpile_state as _stone_stockpile_state
from .wood_supply import wood_stockpile_state as _wood_stockpile_state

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
    "DEATH_RECENT_TICKS",
    "KITCHEN_BUFFER",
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

#: R3-P2-2: how recent a death must be for the planner to act on
#: it — 14 in-game days. A death older than that has already had
#: its response (or the fort survived it); acting on it all year
#: would brew forever on one old death. The year filter in
#: :func:`recent_death_needs` is the other guard: the deaths
#: table spans forts and years, and a pre-LP-14 year-local tick
#: (< one year) can never pass it.
DEATH_RECENT_TICKS = 14 * TICKS_PER_DAY

#: VG-52: the brewable buffer floor. A still standing with this
#: many brewable plant units or fewer (but more than zero) is a
#: thin buffer worth topping up by gathering before it hits 0 —
#: one brew batch is 1 plant and one Still brews ~2.5/day, so 5 is
#: ~2 days of brewing. Zero is rule 2's gather, not this rule's.
KITCHEN_BUFFER = 5

#: Empty-barrel floor for the drink chain (brew-warn-priority,
#: live scratch 2026-12-12): one warn brew batch is x3 at a
#: Still and each brew holds one empty barrel, so fewer than 3
#: empty barrels means the next warn batch cannot fully land.
#: The barrel step tops empty + already-queued MakeBarrel jobs
#: up to this floor in PARALLEL with the brew, instead of the
#: old shape where barrels were only made at drink critical
#: with exactly 0 empty — at warn with 0 barrels the planner
#: emitted no drink decision at all (scratch tick 1: drink 18u,
#: 0 empty barrels, 9 brewable stacks, second-Still build
#: executed, no brew and no barrel step proposed).
EMPTY_BARREL_FLOOR = 3

#: Standing empty-barrel supply floor (barrel-throughput, live
#: journal 2026-12-13): the floor above only fired inside the
#: drink warn/critical/trend/death branches, and under the LLM
#: decider the rule engine runs only as the safety net — so at
#: drink 331u (warn ~25) no barrel step ever fired while the
#: model brewed opportunistically in batches sized to the
#: empties on hand (x3/x5/x6, decisions 959/967/970/976),
#: draining them to 0; the next brew was BLOCKED (973/980/989:
#: 0 empty barrels, 109-150 brewable plants, 12 wood, idle
#: carpenter) until the model improvised make_barrel itself.
#: An empty barrel is a consumable: a brew holds it until the
#: drink is drunk, so empties return far slower than a batch
#: spends them. The supply step therefore stands like the wood
#: floor: whenever a Still and brewable plants exist, top
#: empties + queued barrel jobs up to one full brew batch per
#: Still (critical queues x5/Still; model batches reached x6),
#: capped so a many-Still fort does not burn its whole wood
#: reserve on barrels in one order. It rides the safety net so
#: model ticks cannot starve it.
BARREL_SUPPLY_PER_STILL = 5
BARREL_SUPPLY_CAP = 10

#: Barrel refill rate (RR3-11 live leg, 2026-12-13): the
#: standing floor fires live (decisions 1124-1212, empties
#: 0-7, drink 567-798u, brews executing), but refill is one
#: workshop serial: scratch proof with 3 CARPENTER holders
#: and 6 queued barrel jobs at one Carpenters showed exactly
#: one job claimed at a time, ~1 barrel per ~2000 ticks
#: (jobs 1349-1351, claimed ~2000 ticks apart) — extra holders at the same workshop do
#: not parallelize. A model brew batch (x5-x7 live) therefore
#: drains the floor faster than one carpenter refills it.
#: The top-up now splits across every Carpenters workshop,
#: and the standing step builds a SECOND carpenter when the
#: deficit is deep (want >= BARREL_PARALLEL_MIN_WANT: most of
#: a batch missing behind one serial workshop) on a fort big
#: enough to staff it, plus the CARPENTER toggle that staffs
#: the parallel shop (holders want = shops, cap 2).
BARREL_PARALLEL_MIN_WANT = 4
BARREL_PARALLEL_MIN_CITIZENS = 8
BARREL_CARPENTER_HOLDER_CAP = 2

#: LP-26 Run B: the GatherPlants backlog caps. One designate_gather
#: box marks ~15 shrubs; the gate (below) drops every new
#: designate_gather while GATHER_BACKLOG_CAP or more GatherPlants
#: jobs are already queued — the queue must drain before more work
#: joins it. The HERBALIST want rises from 2 to 4 while the backlog
#: is at least GATHER_HERBALIST_BACKLOG (one full box waiting): two
#: herbalists who also farm, cook and brew work one gather at a
#: time, so a box-deep queue with idle dwarves standing by means
#: more hands, not more designations. Live 2026-12-02: 220 queued
#: GatherPlants jobs (182 of them duplicates on 13 shrubs), 2
#: herbalists, 8 idle dwarves, 1 gather in progress.
GATHER_BACKLOG_CAP = 20
GATHER_HERBALIST_BACKLOG = 15
HERBALIST_WANT_BACKLOG = 4

#: Professions that cannot hold labors or offices: children and
#: babies. LP-13, 2026-11-29 (live, decision at tick 277777): the
#: miner rule toggled MINE on Kikrost, a baby — the exclusion only
#: named "Dwarven Child" and babies are "Dwarven Baby" (snapshot
#: 128-09-22). Babies are always idle, so the idle-first candidate
#: sort picks them over working adults. The toggle returned ok=1
#: but did nothing useful and left Logem — the dwarf actually
#: taking jobs — without MINE. Every labor/office candidate filter
#: must use this tuple, not a bare "Dwarven Child" check.
_NONWORKING_PROFESSIONS = ("Dwarven Child", "Dwarven Baby")

#: The forge construction labors — the forge entry of
#: actions.WORKSHOP_CONSTRUCTION_LABORS (the single source of
#: truth; METALWORKING.md §6.2, wiki Metalsmith's forge infobox):
#: a forge's ConstructBuilding job is claimed only by a dwarf
#: holding one of these — MASON does not claim it (live
#: 2026-12-04: sat unclaimed 15+ min with MASON only, claimed
#: 20 s after FORGE_WEAPON was enabled). FORGE_WEAPON is the
#: labor the planner enables first: it is the one proven live to
#: unstick the job.
_FORGE_LABORS = WORKSHOP_CONSTRUCTION_LABORS["forge"]
_FORGE_ENABLE_LABOR = "FORGE_WEAPON"

#: Goal keys that already put a survival action on the table this
#: tick (LP-21): the level rules (2, 2b), the trend rules (2b2),
#: the death rule (2d, R3-P2-2 — the :death keys) and the
#: no-able-worker rule (1d) share them, so a failed gather or
#: brew backs off under one key whichever rule proposed it. The
#: 1d rule also checks the set before firing (belt-and-braces for
#: a future rule move — at 1d no survival decision can exist yet
#: in the tick).
_SURVIVAL_GOAL_KEYS = frozenset({
    "drink:brew", "drink:gather", "food:cook", "food:gather",
    "drink:brew:trend", "drink:gather:trend",
    "food:cook:trend", "food:gather:trend",
    "drink:brew:death", "drink:gather:death",
    "drink:still:death",
    "food:cook:death", "food:gather:death",
})

#: Threat tiers (tiles, Chebyshev distance hostile -> nearest citizen).
#: <= critical: hold the game paused until the threat moves away.
#: <= near: watch — log, and never send work designations near it.
THREAT_NEAR_TILES = 15
THREAT_CRITICAL_TILES = 5

#: Siege-scale hostile count: at/above this the shelter rule
#: fires regardless of distance. The distance tiers alone read
#: a siege spawning at the map edge as "far" (no decision), and
#: the next planner tick can be thousands of game ticks later
#: (long task waits run unpaused) — Zokunthob 2026-12-12: 28
#: undead spawned ~99 tiles out at tick 303966, no threat
#: decision fired, and by the next decide (tick 318224) 8
#: citizens were dead and the nearest hostile was 9 tiles out.
#: 3 is ambush scale; 1-2 hostiles keep the watch/hold tiers
#: (a lone eagle must not confine the fort).
SHELTER_HOSTILE_COUNT = 3
SHELTER_BURROW_NAME = "Shelter"
SHELTER_ALERT_NAME = "Shelter Alert"

#: Farm crops the planner recognises as brewable, keyed by plant
#: raw id: the seasons the crop grows (0-3 spring..winter) and
#: whether it grows underground. Every row is brewable — the
#: crop's job is drink first (food second: bilberry, raspberry
#: and turnip are also edible raw). Brewability + seasons verified
#: against the DF wiki Crop table ([Drink] column) 2026-11-29.
#: This table no longer PICKS the crop (planner-farm-rule-
#: alignment, 2026-12-04): the pick is the season plan's
#: (farm_plan.compute_season_plan, threaded in as ``farm_plan``),
#: the same plan the farm task plants from — the old most-seeds
#: pick disagreed with the task in front of the model. The table
#: is still the "already planted with a brewable" check, so a plot
#: growing one of these is left alone; the set_farm_crop action
#: re-verifies seasons, light, biome and seeds against the live
#: plant raws before anything is written, so a wrong row here is
#: refused with a named cause, never planted. Twin of
#: farm_plan.SURFACE_CANDIDATES (same surface set, plus the
#: underground staple) — the two lists must agree; test_planner
#: pins it.
_FARM_CROPS: dict[str, tuple[frozenset, bool]] = {
    # Underground staple: drink + food, every season.
    "MUSHROOM_HELMET_PLUMP": (frozenset((0, 1, 2, 3)), True),
    # Surface brewables, every season, any temperate biome.
    "BILBERRY": (frozenset((0, 1, 2, 3)), False),
    "RASPBERRY": (frozenset((0, 1, 2, 3)), False),
    "TURNIP": (frozenset((0, 1, 2, 3)), False),
    "FINGER_MILLET": (frozenset((0, 1, 2, 3)), False),
    "KANIWA": (frozenset((0, 1, 2, 3)), False),
    "REED_ROPE": (frozenset((0, 1, 2, 3)), False),
    "GRASS_LONGLAND": (frozenset((0, 1, 2, 3)), False),
}

#: How long a failed goal waits before the planner retries it (s).
DEFAULT_BACKOFF_S = 180.0

#: Marker phrase for the craft-futility block reason (audit #12).
#: _cause_still_holds matches on it and parses the "fell from <a>
#: to <b>" focus pair out of the same reason, so keep the phrase
#: and the reason format in _craft_futility_observe in sync.
CRAFT_FUTILE_REASON = "craft relief is futile"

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
#: Gather area (surface shrubs — phase-2 verified tiles): the last
#: stale Athelunol constant, GATHER_BOX (70, 87, 42, 92, 98, 42),
#: was removed 2026-11-29 (LP-4): the daemon derives the box from a
#: shrub probe and passes it in as ``gather_box``; when none is
#: available the planner does not gather rather than designating a
#: box on the wrong fort at the wrong level.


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
    # Who decided THIS row: None means the tick's decider (the
    # _decide_tick return). Set only by the safety net — a
    # rule-guardrail decision that fired alongside a model tick
    # credits the rule engine (decider "rule", fallback_reason
    # SAFETY_NET_REASON), never the model that decided the
    # tick. Journal-only metadata: to_dict() keeps the six core
    # fields, so tick records are unchanged.
    decider: Optional[str] = None
    fallback_reason: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"priority": self.priority, "domain": self.domain,
                "decision": self.decision, "reason": self.reason,
                "action": self.action, "kwargs": self.kwargs,
                "goal_key": self.goal_key}


# ----------------------------------------------------------------------
# Snapshot interpretation (pure functions over an observe state)
# ----------------------------------------------------------------------

def _stock_int(value: Any) -> Optional[int]:
    """A stocks int, or None when the value is missing or
    malformed. None is the unknown shape (the same discipline as
    events._coerced_int and materials.brewable_plant_stacks): a
    malformed stock must never read as 0 (a critical shortage)
    and never as 1 (a bool drink). Bool is not an int —
    ``type(value) is int`` is what excludes it. Callers that
    compare a level treat None as \"unknown, abstain\"; callers
    that count an affordable amount treat None as 0 affordable
    (fail closed)."""

    return value if type(value) is int else None


def _reachable_stock(stocks: Any, key: str) -> Optional[int]:
    """Reachable units of a probed headline (RR4-4), headline
    fallback when reach unknown, None when unreadable."""
    from .thread_reach import reachable_stock
    return reachable_stock(stocks, key)


def _unreachable_stock(stocks: Any, key: str) -> Optional[int]:
    """Stranded units of a probed headline, None when the
    reach is unknown (never a guessed zero)."""
    from .thread_reach import unreachable_stock
    return unreachable_stock(stocks, key)


def _as_list(value: Any) -> list[Any]:
    """A list read, or [] when the value is not a list. A
    malformed section list reads as empty, never a raise."""

    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    """A dict read, or {} when the value is not a dict. A
    malformed section reads as empty, never a raise."""

    return value if isinstance(value, dict) else {}


def _picks_summary(raw: Any) -> dict[str, int]:
    """Validate a stocks.lua ``items.picks`` value for the summary.

    A missing/malformed value reads as {} ("unknown"), never as
    zeros — the dig hold and the no-pick block check both fail
    closed on it, so a collect predating the picks key never holds
    the dig or clears a block by accident. Each count must be a
    real int (bools are not ints here); a single bad count voids
    the whole value rather than mixing good counts with a guessed
    zero.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for key in ("in_play", "on_ground", "held_by_citizen", "forbidden"):
        v = raw.get(key)
        if not isinstance(v, int) or isinstance(v, bool):
            return {}
        out[key] = v
    return out


def food_stockpile_state(buildings: Any) -> Optional[bool]:
    """Does the fort have a FOOD stockpile? True / False / None.

    Food never rots in a stockpile and rots everywhere else
    (wiki Miasma), so this is the storage half of the food
    chain. ``buildings`` is the collect's buildings list.
    True: a Stockpile whose ``stockpile_categories``
    (buildings.lua settings.flags) includes "food". False: the
    list is known and no stockpile accepts food — including
    "stockpiles exist but none is food" (a wood pile stores no
    food). None: unknown — no list, or a stockpile entry from a
    collect predating the categories field (its category cannot
    be told, so it is never read as "not food" and never as
    "food": the rule abstains, the pre-existing behaviour for
    old collects). Malformed entries are skipped, never raise.
    """
    if not isinstance(buildings, list):
        return None
    unknown = False
    for b in buildings:
        if not isinstance(b, dict) or b.get("type") != "Stockpile":
            continue
        cats = b.get("stockpile_categories")
        if not isinstance(cats, list):
            unknown = True
            continue
        if any(isinstance(c, str) and c == "food" for c in cats):
            return True
    return None if unknown else False


#: goal_key of the food-stockpile step (kept from the old
#: expansion rule so deferred aging / backoff / journal history
#: carry over the promotion to survival).
FOOD_STOCKPILE_GOAL = "expansion:food-stockpile"


def food_stockpile_decision(summary: dict[str, Any],
                            food_box: Any) -> Optional[Decision]:
    """The food-storage step, or None when storage exists /
    is unknown / no site is verified.

    Survival (needs P2), not expansion: live embark fort,
    decisions 690-701 — edible food hovered 12-14u against the
    15u threshold with 10-13 rotten plant stacks, because the
    fort had NO stockpile at all (scratch probe of the live
    save at tick 267926: zero stockpiles, 12 rotten stacks /
    25u on the ground where they were gathered, ~55 tiles from
    the kitchen). The old rule proposed the stockpile at
    expansion P5; the journal shows it proposed 6 times in 701
    decisions and deferred every time by the non-survival
    budget cap, and on model ticks decide() never runs at all,
    so it could only ever fire on a rule tick that also had a
    free non-survival slot. Gathered plants therefore sat on
    the ground, rotted/withered, and the cook fetched each
    stack from the gather site — one PrepareMeal job still
    running after 4,028 ticks in the baseline advance. The
    step rides decide() AND the safety net (the burial / well /
    manager precedent) so a model tick cannot starve it.
    """
    if not summary.get("has_buildings"):
        return None
    if summary.get("food_stockpile") is not False:
        return None
    # A known-dead fort (units present, zero citizens) gets no
    # storage; units absent/blind is unknown, not dead — the
    # buildings + site reads this step needs are still known.
    if summary.get("has_units") and not summary.get("citizens"):
        return None
    if not (isinstance(food_box, (list, tuple))
            and len(food_box) == 6
            and all(isinstance(v, int) and not isinstance(v, bool)
                    for v in food_box)):
        return None
    return Decision(
        2, "needs", "create a food stockpile",
        "no food stockpile — gathered food sits where it falls "
        "and rots (food never spoils in a stockpile); a food "
        "stockpile near the fort gets it hauled in, stored, and "
        "fetched by the cook/brewer from one place",
        "create_stockpile",
        {"category": "food",
         "pos": [food_box[0], food_box[1], food_box[2]],
         "width": food_box[3] - food_box[0] + 1,
         "height": food_box[4] - food_box[1] + 1},
        goal_key=FOOD_STOCKPILE_GOAL)


def _summary(state: dict[str, Any]) -> dict[str, Any]:
    """Headline numbers the rules read (all from the snapshot)."""
    status = state.get("status")
    status = status if isinstance(status, dict) else {}
    stocks = state.get("stocks")
    stocks = stocks if isinstance(stocks, dict) else {}
    units = state.get("units")
    units = units if isinstance(units, dict) else {}
    buildings = state.get("buildings")
    buildings = buildings if isinstance(buildings, dict) else {}
    jobs = state.get("jobs")
    jobs = jobs if isinstance(jobs, dict) else {}
    items = state.get("items")
    items = items if isinstance(items, dict) else {}
    citizens = _as_list(units.get("citizens"))
    # VG-14: the structural ghosts list (units.ghosts) — a
    # non-list value reads as no ghosts, never a raise.
    ghosts = units.get("ghosts")
    ghosts = ghosts if isinstance(ghosts, list) else []
    # VG-15: the structural dead-not-risen list (units.dead),
    # same rule — killed citizens who have not risen as ghosts.
    dead = units.get("dead")
    dead = dead if isinstance(dead, list) else []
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
        # VG-52: the kitchen section (cook/brew exclusions). A
        # missing section means "unknown", never "nothing
        # forbidden" — the kitchen rules skip when it is absent,
        # and the clear rule only fires on what the section
        # actually reports.
        "has_kitchen": "kitchen" in state,
        "kitchen": (state.get("kitchen")
                    if isinstance(state.get("kitchen"), dict) else {}),
        "tick": status.get("year_tick"),
        "year": status.get("year"),
        # Current season 0-3 (spring..winter). status.lua emits
        # season_index; older collects lack it, so derive it from
        # year_tick (a season is 100800 ticks) rather than
        # guessing spring.
        "season": _season_index(status),
        "paused": status.get("paused"),
        "citizens": len(citizens),
        "animals": _stock_int(
            _as_dict(status.get("population")).get("animals")) or 0,
        "hostiles": _as_list(units.get("hostiles")),
        # Stock levels are _stock_int (None when missing or
        # malformed, never 0): a malformed drink/food must not
        # read as a critical shortage, and a bool drink must not
        # read as 1. The rules below treat None as unknown and
        # abstain from the level comparisons.
        "drink": _stock_int(stocks.get("drink_units")),
        "food": _stock_int(stocks.get("food_units")),
        # VG-17: "food" is the legacy total — it counts
        # process-only plants (rotten/forbidden units are
        # excluded by stocks.lua's usable definition since
        # 2026-12-13) and, before the fix, missed fruit and
        # meals entirely. No "will the dwarves go hungry" rule
        # may key on it. "edible_raw" is
        # stocks.lua's IN_PLAY ∩ ANY_EDIBLE_RAW count and
        # "eat_now" is that plus prepared meals (see
        # materials.eat_now_units); the survival rules below read
        # eat_now. A collect predating edible_raw falls back to
        # the legacy total, so old snapshots keep their old
        # behavior instead of reading as starving.
        "edible_raw": _stock_int(stocks.get("edible_raw_units")),
        "eat_now": _eat_now_units(stocks, items),
        # RR4-4: wood/stone are REACHABLE stock when the
        # probe has run — cavern logs/boulders must not
        # suppress felling/digging or cover a build. Totals
        # ride alongside so reasons can name the stranded
        # remainder; unknown reach = headline (transient).
        "wood": _reachable_stock(stocks, "wood_units"),
        "wood_total": _stock_int(stocks.get("wood_units")),
        "wood_unreachable": _unreachable_stock(
            stocks, "wood_units"),
        # R2-21 remainder: potash/ash (fertilizer chain) and
        # loose nest box items (egg route); None on old
        # collects, never guessed zero.
        "potash_units": _stock_int(stocks.get("potash_units")),
        "ash_units": _stock_int(stocks.get("ash_units")),
        "nest_box_units": _stock_int(
            stocks.get("nest_box_units")),
        # R2-21 remainder3: empty buckets (milk/lye gate),
        # lye and milk LIQUID_MISC headlines; None on old
        # collects, never guessed zero.
        "bucket_units": _stock_int(
            stocks.get("bucket_units")),
        "lye_units": _stock_int(stocks.get("lye_units")),
        "milk_units": _stock_int(stocks.get("milk_units")),
        "stone": _reachable_stock(stocks, "stone_units"),
        "stone_total": _stock_int(stocks.get("stone_units")),
        "stone_unreachable": _unreachable_stock(
            stocks, "stone_units"),
        "seeds": _stock_int(stocks.get("seeds_units")),
        # Barrels for brewing are EMPTY barrels (stocks.lua counts
        # them since 2026-11-27): a barrel holding drink cannot take
        # a brew. Fall back to the total when an older collect has
        # no empty_barrels key.
        "barrels": _stock_int(stocks.get(
            "empty_barrels", stocks.get("barrels"))),
        # LP-26: distinct food stacks (stocks.lua counts them) —
        # a missing key reads as 0, never as "enough", and a
        # malformed value reads the same way. food_stacks counts
        # prepared meals too, so it is NOT the cookable count:
        # "raw_food_stacks" is stocks.lua's food_stacks sum minus
        # FOOD (prepared meals) — _cook_affordable reads it first
        # and falls back to food_stacks only on a collect that
        # predates the key.
        "food_stacks": _stock_int(stocks.get("food_stacks")) or 0,
        "raw_food_stacks": _stock_int(
            stocks.get("raw_food_stacks")),
        # Cookable stacks (stocks.lua 2026-12-12): edible-raw
        # minus cook-excluded species + unrotten meat/fish/
        # cheese/egg. raw_food_stacks counts process-only and
        # rotten plants (live Zokunthob raw 1 = RYE, inedible);
        # _cook_affordable reads cookable first.
        "cookable_stacks": _stock_int(
            stocks.get("cookable_stacks")),
        # Meal-value gate (2026-12-14): stocks.lua's good-meal
        # and valuable-ingredient reads for the EatGoodMeal
        # relief route (stress_relief.meal_value_gate). None on
        # an old collect / malformed value — unknown, never
        # zero, so the gate abstains instead of guessing.
        "good_meal_units": _stock_int(
            stocks.get("good_meal_units")),
        "valuable_cookable_stacks": _stock_int(
            stocks.get("valuable_cookable_stacks")),
        "best_cookable_meal_value": _stock_int(
            stocks.get("best_cookable_meal_value")),
        "cookable_value_unknown_stacks": _stock_int(
            stocks.get("cookable_value_unknown_stacks")),
        # Brewable stacks (stocks.lua, 2026-12-03): one brew job
        # consumes one whole plant stack, so the brews the plants
        # support are the stacks, not the units. Kept raw (None
        # when an old collect lacks the key) — _brew_affordable
        # caps by it only when known, so old snapshots keep
        # their old units cap instead of reading as zero brews.
        "brewable_stacks": stocks.get("brewable_stacks"),
        "buildings": _as_list(buildings.get("list")),
        "building_summary": {
            e.get("type"): _stock_int(e.get("count")) or 0
            for e in _as_list(buildings.get("summary"))
            if isinstance(e, dict)},
        # Food storage (food-buffer-rot): True/False/None, see
        # food_stockpile_state. Only meaningful with the
        # buildings section present; absent section = unknown.
        "food_stockpile": (
            food_stockpile_state(_as_list(buildings.get("list")))
            if "buildings" in state else None),
        # Wood storage (wood-supply): same contract, wood
        # category — see wood_supply.wood_stockpile_state.
        "wood_stockpile": (
            _wood_stockpile_state(_as_list(buildings.get("list")))
            if "buildings" in state else None),
        # Stone storage (stone-supply): same contract, stone
        # category — see stone_supply.stone_stockpile_state.
        "stone_stockpile": (
            _stone_stockpile_state(_as_list(buildings.get("list")))
            if "buildings" in state else None),
        "jobs": _as_list(jobs.get("list")),
        "manager_orders": _as_list(jobs.get("manager_orders")),
        # Usable units, not raw inventory (stocks-forbidden-
        # audit): by_type units count forbidden/rotten/placed
        # items — a placed slab/door or forbidden meal read as
        # stock the slab/door/food rules could take. stocks.lua
        # emits usable_units per type; an old collect without
        # it falls back to the raw count (old behaviour).
        "items_by_type": {
            e.get("type"): _stock_int(
                e.get("usable_units", e.get("units", 0))) or 0
            for e in _as_list(items.get("by_type"))
            if isinstance(e, dict)},
        # Picks (stocks.lua, 2026-12-02): WEAPON subtype-7 counts in
        # play. A malformed value reads as "unknown" ({}), never as
        # zeros — the dig hold and the no-pick block check both fail
        # closed on it, so a collect predating the picks key never
        # holds the dig or clears a block by accident.
        "picks": _picks_summary(items.get("picks")),
        "by_material": _as_list(stocks.get("by_material")),
        "citizen_list": citizens,
        # Livestock count (units.lua partitions tame animals):
        # the outcome-escalation butcher route reads it. Missing
        # units section / list reads None (unknown), never 0.
        "livestock": (len(units["livestock"])
                      if isinstance(units.get("livestock"), list)
                      else None),
        # VG-14 (LP-23): ghosts are NOT citizens. The collect
        # partitions them into units.ghosts (isGhost) — the
        # citizen list is living-only, and every rule below reads
        # living counts. The ghost list rides along so the
        # last-dwarf-insane branch (1d2) and the slab route can
        # name them; a state without it (pre-VG-14 collect)
        # reads as no ghosts, never as an error. VG-15: the
        # dead-not-risen ride along the same way (units.dead,
        # isDead) — killed citizens who will become ghosts; no
        # rule counts them as living, and a state without the
        # list reads as no dead, never as an error.
        "ghosts": ghosts,
        "ghost_count": len(ghosts),
        "dead": dead,
        "dead_count": len(dead),
    }
    # Usable beds (stocks.lua bed_units, 2026-12-02): placed beds
    # are in_building items that by_type still counts, so the old
    # items_by_type BED read proposed placements with zero loose
    # beds (live decision 3806, tick 295115: "3 bed item(s) in
    # stock" while the action found none placeable). A collect
    # predating the key, or a malformed key, falls back to by_type
    # BED (old behavior for old snapshots); a present key — even
    # 0 — is never overridden by the phantom-prone by_type count.
    bed_units = stocks.get("bed_units")
    summary["bed_items"] = (
        bed_units if isinstance(bed_units, int)
        and not isinstance(bed_units, bool)
        else summary["items_by_type"].get("BED", 0))
    # Burial ledger inputs (G1/VG-37, burial.py): loose coffins
    # and loose corpses from stocks.lua. Unlike beds there is
    # NO by_type fallback — by_type COFFIN counts placed
    # coffins and by_type CORPSE counts contained corpses, so
    # a fallback would read buried as unburied forever. An
    # absent/malformed key stays None (unknown); burial.py
    # caps production by supply either way.
    for _key in ("coffin_units", "corpse_units"):
        _v = stocks.get(_key)
        summary[_key] = (_v if isinstance(_v, int)
                         and not isinstance(_v, bool) and _v >= 0
                         else None)
    # RR4-4: burial need reads REACHABLE loose corpses — a
    # corpse stranded in the caverns cannot be hauled to a
    # coffin, so it must not order coffin production (the
    # ghost/slab route owns that dwarf). Total + unreachable
    # ride alongside for the snapshot line.
    if summary["corpse_units"] is not None:
        summary["corpse_total"] = summary["corpse_units"]
        summary["corpse_units"] = _reachable_stock(
            stocks, "corpse_units")
        summary["corpse_unreachable"] = _unreachable_stock(
            stocks, "corpse_units")
    # Well ledger inputs (R2-12, wells.py): loose components
    # from stocks.lua, same unknown discipline — no by_type
    # fallback (placed/reserved components are not stock).
    for _key in ("blocks_units", "bucket_units", "chain_units",
                 "mechanism_units", "pipe_units",
                 "corkscrew_units"):
        _v = stocks.get(_key)
        summary[_key] = (_v if isinstance(_v, int)
                         and not isinstance(_v, bool) and _v >= 0
                         else None)
    # RR4-4: blocks are the ashery/well build material —
    # cavern blocks are not buildable stock.
    if summary["blocks_units"] is not None:
        summary["blocks_units"] = _reachable_stock(
            stocks, "blocks_units")
    return summary


def state_summary(state: dict[str, Any]) -> dict[str, Any]:
    """Public wrapper for :func:`_summary` (tests + daemon)."""
    return _summary(state)


def _workshop(summary: dict[str, Any], subtype: str) -> Optional[dict]:
    for b in summary["buildings"]:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "Workshop" and b.get("subtype") == subtype:
            return b
    return None


def _workshop_or_furnace(summary: dict[str, Any],
                         subtype: str) -> Optional[dict]:
    """A workshop OR a furnace of one subtype (R2-20): furnaces
    read back as type "Furnace" (buildings.lua), so the
    Workshop-only _workshop never finds a WoodFurnace or a
    Smelter. Matches on subtype alone — subtypes are unique
    across Workshop and Furnace in the catalog."""
    for b in summary["buildings"]:
        if not isinstance(b, dict):
            continue
        if b.get("type") in ("Workshop", "Furnace") \
                and b.get("subtype") == subtype:
            return b
    return None


def _workshops(summary: dict[str, Any], subtype: str) -> list[dict]:
    """ALL workshops of a subtype (LP-11: brewing scales per
    Still, so the drink rule needs the whole list, not the
    first)."""
    return [b for b in summary["buildings"]
            if isinstance(b, dict)
            and b.get("type") == "Workshop"
            and b.get("subtype") == subtype]


def _queued_at(summary: dict[str, Any], building: dict[str, Any],
               job_type: str) -> int:
    """Jobs of ``job_type`` whose pos falls inside the building's
    rect (x1..x2, y1..y2, z) — LP-11: a brew queued at one Still
    must not block brewing at another. A job pos counts only when
    it is a 3-list of ints (bools are not ints here); a malformed
    or missing pos is skipped, never counted, never raises (fail
    closed). A building with a malformed rect matches nothing."""
    x1 = building.get("x1")
    y1 = building.get("y1")
    x2 = building.get("x2")
    y2 = building.get("y2")
    z = building.get("z")
    if any(not isinstance(v, int) or isinstance(v, bool)
           for v in (x1, y1, x2, y2, z)):
        return 0
    count = 0
    for job in summary["jobs"]:
        if not isinstance(job, dict):
            continue
        if job.get("type") != job_type:
            continue
        pos = job.get("pos")
        if not isinstance(pos, list) or len(pos) != 3:
            continue
        if any(not isinstance(v, int) or isinstance(v, bool)
               for v in pos):
            continue
        if x1 <= pos[0] <= x2 and y1 <= pos[1] <= y2 and pos[2] == z:
            count += 1
    return count


def _count_jobs(summary: dict[str, Any], job_type: str) -> int:
    return sum(1 for j in summary["jobs"]
               if isinstance(j, dict) and j.get("type") == job_type)


def _barrel_floor(summary: dict[str, Any]) -> int:
    """The empty-barrel supply floor for this fort: one full
    brew batch per Still (BARREL_SUPPLY_PER_STILL), at least
    the warn batch (EMPTY_BARREL_FLOOR), capped at
    BARREL_SUPPLY_CAP so barrel orders cannot burn the whole
    wood reserve at once."""
    stills = len(_workshops(summary, "Still"))
    return min(BARREL_SUPPLY_CAP,
               max(EMPTY_BARREL_FLOOR,
                   BARREL_SUPPLY_PER_STILL * stills))


def _barrel_queued(summary: dict[str, Any]) -> int:
    """Queued MakeBarrel jobs (live shape: CustomReaction /
    "MAKE WOODEN BARREL", scratch jobs 893-895; the type name
    only appears in dwarves.py's display map)."""
    return sum(
        1 for j in summary["jobs"]
        if isinstance(j, dict)
        and (j.get("type") == "MakeBarrel"
             or j.get("reaction") == "MAKE WOODEN BARREL"))


def _carpenter_labor_step(summary: dict[str, Any],
                          shops: int, priority: int,
                          why: str) -> Optional["Decision"]:
    """The CARPENTER toggle that staffs parallel barrel
    refill: sane holders want = Carpenters shops (cap
    BARREL_CARPENTER_HOLDER_CAP), because one holder cannot
    work two workshops and the second shop otherwise sits
    idle while the queue drains serially at the first.
    Candidate ranking mirrors rule 1b (stress band first,
    category 0 and insane excluded). None when staffed or
    no candidate."""
    want = min(BARREL_CARPENTER_HOLDER_CAP, shops)
    citizens = summary.get("citizen_list") or []
    holders = [c for c in citizens
               if isinstance(c, dict)
               and isinstance(c.get("labors"), list)
               and "CARPENTER" in c["labors"]
               and not _is_mood_insane(c)]
    if len(holders) >= want:
        return None
    candidates = [c for c in citizens
                  if isinstance(c, dict)
                  and isinstance(c.get("id"), int)
                  and not isinstance(c.get("id"), bool)
                  and isinstance(c.get("labors"), list)
                  and "CARPENTER" not in c["labors"]
                  and c.get("profession")
                  not in _NONWORKING_PROFESSIONS]
    if not candidates:
        return None
    from .stress import rank_candidates
    candidates = rank_candidates(candidates)
    if not candidates:
        return None
    chosen = candidates[0]
    name = chosen.get("name") or f"#{chosen['id']}"
    return Decision(
        priority, "needs", f"enable CARPENTER on {name}",
        f"{why} — {shops} carpenter workshop(s) refill "
        f"barrels in parallel but only {len(holders)} "
        f"citizen(s) hold CARPENTER (want {want}); {name} "
        f"lacks it",
        "labor_toggle",
        {"unit": chosen["id"], "labor": "CARPENTER",
         "on": True},
        goal_key=f"labor:CARPENTER:{chosen['id']}")


def _barrel_steps(summary: dict[str, Any],
                  decisions: list["Decision"],
                  workshop_sites: Any, priority: int,
                  why: str,
                  goal_key: str = "drink:barrels",
                  parallel: bool = False
                  ) -> list["Decision"]:
    """The barrel-supply steps shared by the drink rules.

    Tops empty barrels + already-queued MakeBarrel jobs up to
    the supply floor (_barrel_floor: one brew batch per Still),
    SPLIT across every Carpenters workshop — one workshop
    works one barrel job at a time however many holders it
    has (scratch jobs 1349-1351: 3 holders, exactly one
    claimed, ~1/2000 ticks), so queueing the whole want at
    the first shop serializes refill behind a single bench.
    Split copies carry per-shop goal keys
    (``drink:barrels:<id>``) so one shop's failure backoff
    cannot stall the other's refill; a single-shop fort
    keeps the plain ``drink:barrels`` key. With
    ``parallel`` (the standing supply step), a deep deficit
    behind exactly one shop also builds a second carpenter
    and toggles the CARPENTER labor that staffs it. No
    carpenter at all builds the first, as before. Empty when
    the floor is met counting queued jobs, and when no
    carpenter and no verified site exist (never a guessed
    site)."""
    empty = summary.get("barrels")
    if not isinstance(empty, int) or isinstance(empty, bool):
        return []
    queued = _barrel_queued(summary)
    floor = _barrel_floor(summary)
    want = floor - empty - queued
    # Wood cap: queue_job's material precondition counts
    # already-queued barrel jobs against the wood stock
    # (scratch decision 1: want 3 behind 5 queued with 7
    # wood failed "need 8 in total, have 7"), so queueing
    # past wood - queued is a guaranteed failure that only
    # buys failure backoff. Cap at what can actually queue;
    # wood supply refills and the next tick tops up again.
    carpenters = [b for b in _workshops(summary, "Carpenters")
                  if isinstance(b.get("id"), int)
                  and not isinstance(b.get("id"), bool)]
    wood = summary.get("wood")
    if carpenters and isinstance(wood, int) \
            and not isinstance(wood, bool):
        want = min(want, wood - queued)
    if want <= 0:
        return []
    if not carpenters:
        site = _first_free_site(workshop_sites, decisions)
        if site is None:
            return []
        return [Decision(
            priority, "needs",
            "build a carpenter (no barrels)",
            f"{why} — {empty} empty barrels and no carpenter "
            f"to make them; build one at {list(site)}",
            "build_workshop",
            {"kind": "carpenter", "pos": list(site)},
            goal_key=goal_key)]
    out: list[Decision] = []
    shops = len(carpenters)
    base, extra = divmod(want, shops)
    for i, shop in enumerate(carpenters):
        count = base + (1 if i < extra else 0)
        if count <= 0:
            continue
        key = (goal_key if shops == 1
               else f"{goal_key}:{shop['id']}")
        split = (f" (split {count} of {want} across {shops} "
                 f"carpenters — one bench works one barrel "
                 f"at a time)" if shops > 1 else "")
        out.append(Decision(
            priority, "needs", "make barrels for brewing",
            f"{why} — {empty} empty barrel"
            f"{'s' if empty != 1 else ''} and {queued} barrel "
            f"job{'s' if queued != 1 else ''} queued, below "
            f"the {floor}-barrel floor one brew batch per "
            f"Still needs; make {count} at carpenter "
            f"#{shop['id']}{split}",
            "queue_job",
            {"building_id": shop["id"],
             "job": "make_barrel", "count": count},
            goal_key=key))
    if parallel:
        citizens = summary.get("citizens")
        build_second = (
            shops == 1
            and want >= BARREL_PARALLEL_MIN_WANT
            and isinstance(citizens, int)
            and citizens >= BARREL_PARALLEL_MIN_CITIZENS
            and summary.get("wood") != 0
            and not any(
                d.action == "build_workshop"
                and isinstance(d.kwargs, dict)
                and d.kwargs.get("kind") == "carpenter"
                for d in decisions))
        built_second = False
        if build_second:
            site = _first_free_site(
                workshop_sites, decisions + out)
            if site is not None:
                built_second = True
                out.append(Decision(
                    priority, "needs",
                    "build a second carpenter (barrel refill)",
                    f"{why} — {want} barrels short of the "
                    f"{floor}-barrel floor behind one "
                    f"carpenter workshop, which works one "
                    f"barrel job at a time (~1 per 2000 "
                    f"ticks) however many holders it has; a "
                    f"second carpenter at {list(site)} "
                    f"refills in parallel",
                    "build_workshop",
                    {"kind": "carpenter", "pos": list(site)},
                    goal_key="drink:barrels:parallel"))
        staff = _carpenter_labor_step(
            summary, shops + (1 if built_second else 0),
            priority, why)
        if staff is not None and not any(
                d.action == "labor_toggle"
                and isinstance(d.kwargs, dict)
                and d.kwargs.get("labor") == "CARPENTER"
                for d in decisions):
            out.append(staff)
    return out


def _barrel_step(summary: dict[str, Any],
                 decisions: list["Decision"],
                 workshop_sites: Any, priority: int, why: str,
                 goal_key: str = "drink:barrels"
                 ) -> Optional["Decision"]:
    """Single-decision form of _barrel_steps for callers that
    return one step (the outcome escalation route): the
    first split copy; the queued-job guard tops the rest up
    next tick."""
    steps = _barrel_steps(summary, decisions, workshop_sites,
                          priority, why, goal_key=goal_key)
    return steps[0] if steps else None


def _barrel_supply_steps(summary: dict[str, Any],
                         decisions: list["Decision"],
                         workshop_sites: Any
                         ) -> list["Decision"]:
    """The standing empty-barrel supply steps
    (barrel-throughput + RR3-11 refill rate).

    Fire at needs P2 whenever the drink chain could brew —
    a Still stands, brewable plants are in stock, citizens
    live — and empties + queued barrel jobs sit below the
    supply floor, WHATEVER the drink level: at drink 331u
    the warn/critical/trend branches never ran, model brew
    batches drained the empties to 0, and brewing blocked
    with plants, wood and an idle carpenter all on hand
    (live decisions 973/980/989). Known wood 0 stands down:
    the queue would fail its precondition every tick while
    the wood-supply steps refill the reserve the barrels
    draw on. Unknown wood does not block (the action's own
    precondition is the honest check). Parallel refill
    (split queue, second carpenter, staffing toggle) rides
    here: the live leg showed the floor firing but one
    serial bench refilling at ~1/2000 ticks behind x5-x7
    brew batches."""
    if not _workshops(summary, "Still"):
        return []
    citizens = summary.get("citizens")
    if not isinstance(citizens, int) or citizens <= 0:
        return []
    if _brewable_plants(summary) <= 0:
        return []
    if summary.get("wood") == 0:
        return []
    drink = summary.get("drink")
    why = (f"drink {drink}u" if isinstance(drink, int)
           else "drink level unknown")
    return _barrel_steps(
        summary, decisions, workshop_sites, 2,
        f"{why}, brewable plants in stock — standing barrel "
        f"supply, not gated on the drink level",
        parallel=True)


def _first_free_site(workshop_sites: Any,
                     decisions: list[Decision]
                     ) -> Optional[tuple[int, int, int]]:
    """The first workshop site no earlier decision this tick
    claimed for a build_workshop, or None.

    The site list is area-derived free ground (re-derived per
    tick), so "free" here means only "not already claimed this
    tick" — a site an earlier rule's build decision took. Every
    build rule that runs after another build rule must take its
    site through here: a fixed index (workshop_sites[0] for the
    still, [1] for the carpenter) collides with an earlier
    relief/slab build that took the same tile, and the later
    build then fails at the action (site-not-free) — the LP-26
    stress fix made this live: the relief rules run first and
    take [0] then [1], so a drink-rule still at fixed [0] or a
    barrels-carpenter at fixed [1] would order a second build
    on the same tile. Malformed site entries are skipped, never
    returned; a non-list sites value returns None."""
    if not isinstance(workshop_sites, (list, tuple)):
        return None
    # A site claimed this tick by a build_workshop OR a
    # create_zone decision is taken: a zone is abstract but
    # occupies its tiles, so a later workshop build on the
    # same origin would overlap it (the meeting-area rule 1h
    # claims through here too).
    # Claimed footprints, not just origins: workshop sites are
    # overlapping 3x3 origins (live scratch 2026-12-14: sites
    # (97,104,175) and (97,103,175) both derived free, craft
    # relief took the first and meal relief the second in the
    # same tick, and the kitchen build failed site-not-free
    # on the craftsdwarf workshop's tiles). A site whose 3x3
    # footprint overlaps a claimed footprint is taken.
    claimed: list[tuple[int, int, int, int, int]] = []
    for d in decisions:
        if d.action not in ("build_workshop", "create_zone"):
            continue
        pos = d.kwargs.get("pos")
        if not (isinstance(pos, (list, tuple)) and len(pos) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool)
                        for v in pos)):
            continue
        width = d.kwargs.get("width")
        height = d.kwargs.get("height")
        claimed.append((
            pos[0], pos[1], pos[2],
            width if isinstance(width, int)
            and not isinstance(width, bool) and width > 0 else 3,
            height if isinstance(height, int)
            and not isinstance(height, bool) and height > 0 else 3))
    for site in workshop_sites:
        if not isinstance(site, (list, tuple)) or len(site) != 3:
            continue
        if any(not isinstance(v, int) or isinstance(v, bool)
               for v in site):
            continue
        x, y, z = site
        if any(z == cz and x < cx + cw and cx < x + 3
               and y < cy + ch and cy < y + 3
               for cx, cy, cz, cw, ch in claimed):
            continue
        return tuple(site)
    return None


def _eat_now_units(stocks: dict[str, Any], items: dict[str, Any]
                   ) -> Optional[int]:
    """Eat-now units for the summary: materials.eat_now_units,
    or the legacy food total when the helper has nothing to work
    with — or None when neither yields a real int. None is the
    unknown shape (see _stock_int): a malformed food reading must
    not invent a 0 shortage, so the level rules abstain on it
    instead of firing critical. (The old fallback returned
    ``stocks.get("food_units") or 0`` uncoerced: a str food
    passed through and raised on the first comparison, and a
    bool True read as 1.)"""
    from . import materials as _materials
    n = _materials.eat_now_units(stocks, items)
    if isinstance(n, int) and not isinstance(n, bool):
        return n
    if not isinstance(stocks, dict):
        return None
    return _stock_int(stocks.get("food_units"))


def _brewable_plants(summary: dict[str, Any]) -> int:
    """Brewable plant units in stock — see materials.brewable_plants.
    The rule lives there so it cannot drift across the three copies
    again (2026-11-27, external review C3)."""
    from . import materials as _materials
    return _materials.brewable_plants(
        {"by_material": summary.get("by_material") or []})


def _held_brews(summary: dict[str, Any]) -> int:
    """Brews already HELD — queued in the world job list OR in
    progress on a citizen — the same count materials.brews_held
    computes over the full state, read here off the summary's
    own sections (``jobs`` + ``citizen_list``). A claimed brew
    stays in the world job list until it starts, so the queued
    count alone misses brews already in progress — and they hold
    the same stock: live 2026-12-05 the model queued 6 more
    brews against 6 stacks while 6 brews were already in flight,
    because the planner's remaining-brews number only ever saw
    the unassigned list. Both reactions count, exactly as
    brews_held does (a fruit brew holds a barrel the same way),
    and a claimed-but-not-started brew counts once, by job id —
    materials.held_count, the same function brews_held uses, so
    the planner can never drift from it again. A
    missing/unreadable section reads as 0 held, never an invented
    shortage (the fail-open convention brews_held itself uses) —
    a summary without a citizen list (an old collect, or a
    hand-built test summary) simply counts queued brews, as
    before."""
    from . import materials as _materials
    jobs = {"list": summary.get("jobs") or []}
    citizens = {"citizens": summary.get("citizen_list") or []}
    return (_materials.held_count(
                jobs, citizens, 211, "BREW_DRINK_FROM_PLANT")
            + _materials.held_count(
                jobs, citizens, 211,
                "BREW_DRINK_FROM_PLANT_GROWTH"))


def _brewer_count(summary: dict[str, Any]) -> Optional[int]:
    """Sane BREWER holders in the summary's citizen list, or
    None when the summary carries no labor info at all
    (stuck-brew-jobs, 2026-12-06).

    The count drives the held-brew cap in :func:`_brew_affordable`
    (2 held brews per brewer). An insane-mood holder is excluded:
    he takes no jobs, so he is not brewing capacity. Fail-open:
    a summary with no citizen list, or with citizens that carry
    no ``labors`` list at all (an old collect, or a hand-built
    summary), returns None — no labor info means no cap, exactly
    as before. But a summary WITH labor info and zero brewers
    returns 0: nobody can brew, so no brew is affordable.
    Malformed citizen rows (non-dict, non-list labors) are
    skipped, never counted — the same fail-open convention
    :func:`_held_brews` uses."""
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, list):
        return None
    has_labor_info = False
    count = 0
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        labors = citizen.get("labors")
        if not isinstance(labors, list):
            continue
        has_labor_info = True
        if "BREWER" in labors and not _is_mood_insane(citizen):
            count += 1
    if not has_labor_info:
        return None
    return count


#: Held brews allowed per sane BREWER holder (stuck-brew-jobs,
#: 2026-12-06): brewers are the bottleneck, not the queue — a
#: brew takes ~1500–2800 ticks once taken, so a queue deeper than
#: 2 per brewer adds no throughput, only wait time (past the
#: diagnoser's 2400-tick gate: the live false-stuck rows) and rot
#: exposure (live batch 2: plants rotted while jobs waited, and
#: Aban cancelled two brews for rotten plants). With 2 brewers
#: the fort-wide cap is 4 held brews; live batches were 4–6.
_BREWS_PER_BREWER = 2


def _brew_affordable(summary: dict[str, Any]) -> int:
    """Brew copies queueable right now (VG-47): queue_job's
    fail-fast needs 1 brewable plant + 1 empty barrel per copy,
    counting copies already HELD — queued or in flight (they
    hold the same stock — run #12 for queued, 2026-12-05 for
    in-flight). A rule that asks for more than this fails fast
    every tick and never lands a brew: live, 1 brewable plant
    against a x3 ask logged 11 identical postcondition 0 -> 0
    rows. The arithmetic mirrors the fail-fast's own
    (materials.check_job: per_job * (count + already_queued)),
    so a count at or under this number passes it. The summary's
    ``barrels`` is EMPTY barrels (stocks.lua counts them since
    2026-11-27); a barrel holding drink cannot take a brew.
    The stacks cap (2026-12-03): a brew consumes one whole
    plant STACK, so the brews the plants support are the
    brewable stacks, not the units — 57 units in 3 stacks brew
    3 drinks. The cap applies only when the summary carries
    the count (an old collect without it keeps the units cap,
    exactly as the fail-fast does for the same collect). The
    brewer cap (stuck-brew-jobs, 2026-12-06): total HELD brews
    (queued + in flight) at most ``_BREWS_PER_BREWER`` per sane
    BREWER holder — the queue must not run ahead of the dwarves
    who work it. Fail-open when the summary carries no labor
    info (see :func:`_brewer_count`)."""
    held = _held_brews(summary)
    caps = [_brewable_plants(summary) - held,
            (summary.get("barrels") or 0) - held]
    stacks = summary.get("brewable_stacks")
    if isinstance(stacks, int) and not isinstance(stacks, bool):
        caps.append(stacks - held)
    brewers = _brewer_count(summary)
    if brewers is not None:
        caps.append(_BREWS_PER_BREWER * brewers - held)
    return max(0, min(caps))


def _brew_short_on_plants(summary: dict[str, Any]) -> bool:
    """True when no further brew can land AND the binding
    constraint is brewable plants (units or stacks), not empty
    barrels — the brew-short step rule (2026-12-05): the drink
    step is then the gather for the actual blocker, not another
    brew.

    The arithmetic is _brew_affordable's own, split by row: a
    brew needs 1 brewable plant unit AND 1 brewable plant stack
    AND 1 empty barrel, less copies already HELD — queued or in
    flight (they hold the same stock — run #12 for queued,
    2026-12-05 for in-flight). Plants bind when the units row
    or the known stacks row is at or below zero for one more
    copy; barrels must leave room, so a barrel shortage keeps
    the make_barrel step (rule 2's barrels branch) instead of
    a gather. A missing brewable_stacks key reads as unknown —
    the units row alone decides, exactly as the fail-fast does
    for the same collect (an old collect without the key never
    invents a stack shortage). The signal is the true
    brewable-stack count, not the ok=0 shortage result: the
    failure text is count-relative (\"need 9 in total, have
    6\" says THIS ask was too big, not that no brew can land),
    while the count answers the binary step question — can ANY
    brew land — and the ladder's own brew ask is already capped
    at _brew_affordable, so when the count says a brew can land
    the ladder's brew does land.
    """
    held = _held_brews(summary)
    units_left = _brewable_plants(summary) - held
    barrels_left = (summary.get("barrels") or 0) - held
    stacks = summary.get("brewable_stacks")
    stacks_left = (stacks - held
                   if isinstance(stacks, int)
                   and not isinstance(stacks, bool) else None)
    plant_short = (units_left <= 0
                   or (stacks_left is not None and stacks_left <= 0))
    return plant_short and barrels_left > 0


def _brew_stock_txt(summary: dict[str, Any]) -> str:
    """Brew stock in the form the brew reasons cite — stacks-led.

    One brew job consumes one whole plant STACK (DF wiki Still
    page, 2026-12-03), so the decision-relevant quantity is
    stacks, not units: "12 brewable plant units" told the model
    the fort had 12 plants when only 3 brews could land (live
    scratch fort, 2026-12-07: 12u in 3 stacks). An old collect without
    the stacks key degrades to the units-only form — the
    numbers it cites are still true, just less precise.
    """
    units = _brewable_plants(summary)
    stacks = summary.get("brewable_stacks")
    if isinstance(stacks, int) and not isinstance(stacks, bool):
        return (f"{stacks} brewable plant stack"
                f"{'s' if stacks != 1 else ''} ({units} units)")
    return f"{units} brewable plant units"


def _brew_short_why(summary: dict[str, Any]) -> str:
    """Why no further brew can land, for the brew-short reasons.

    "0 brews affordable (5u in stock)" is true but explains
    nothing — the stock is there, the brews cannot land (live
    2026-12-07: 5u in 1 stack, the stack held by a queued brew,
    so 0 affordable). The parenthetical names the binding
    constraint: stacks and how many are held, falling back to
    units alone on an old collect without the stacks key.
    """
    held = _held_brews(summary)
    units = _brewable_plants(summary)
    stacks = summary.get("brewable_stacks")
    if isinstance(stacks, int) and not isinstance(stacks, bool):
        return (f"({stacks} stack{'s' if stacks != 1 else ''}, "
                f"{held} held by queued/in-progress brews; "
                f"{units}u in stock)")
    return f"({units}u in stock)"


def _pending_manager_order_amount(summary: dict[str, Any],
                                  job_type_name: str) -> int:
    """Total amount_left on pending manager orders of one job
    type in the planner summary (0 when the summary carries no
    manager orders). A pending order holds the same stock its
    jobs will consume, and a pending PrepareMeal order is a meal
    already in flight — the planner must not order a second one
    on the same tick."""
    total = 0
    for order in summary.get("manager_orders") or []:
        if not isinstance(order, dict):
            continue
        name = order.get("job_type_name")
        if not isinstance(name, str):
            continue
        if name.lower() != job_type_name.lower():
            continue
        left = order.get("amount_left")
        if isinstance(left, int) and not isinstance(left, bool):
            total += left
    return total


def _meal_in_flight(summary: dict[str, Any]) -> bool:
    """True when a meal is already being made: a PrepareMeal job
    in the jobs list, or a pending PrepareMeal manager order
    (dispatched but not yet finished — the order's amount_left
    has not run out). Either one means the next cook waits."""
    return (_count_jobs(summary, "PrepareMeal") > 0
            or _pending_manager_order_amount(summary, "PrepareMeal")
            > 0)


def _cook_decision(priority: int, title: str, reason: str,
                   count: int, goal_key: str) -> "Decision":
    """One cook decision: a manager order for PrepareMeal, never
    a direct queue_job cook — a direct PrepareMeal job runs its
    timer and vanishes producing nothing (live 2026-12-04), while
    the manager-order job cooks. ``count`` is already capped at
    what the fort can cook (see _cook_affordable)."""
    return Decision(
        priority, "needs", title, reason,
        "manager_order_create",
        {"job_type": "PrepareMeal", "amount": count},
        goal_key=goal_key)


def _cook_affordable(summary: dict[str, Any]) -> int:
    """Cook copies affordable right now (live 2026-12-04): a
    manager-order meal consumes ONE raw food stack — six meals
    on the scratch fort, one raw stack each, meal stack size = the
    consumed stack's size — NOT two (the wiki easy-meal recipe
    and the queue_job fail-fast's 2-stack figure belong to the
    disproved direct-job route). The count reads
    raw_food_stacks, NOT food_stacks: food_stacks counts
    prepared meals too (stocks.lua sums FOOD in), so a fort on 6
    meals and 1 raw stack would read as 7 cookable and
    over-order. A collect predating raw_food_stacks falls back
    to food_stacks (the old number — the best old data has),
    exactly like eat_now's fallback to food_units. Copies
    already queued or ordered hold the same stock (run #12's brew
    lesson, VG-47): a queued PrepareMeal job and a pending
    PrepareMeal order each hold one stack. A malformed
    raw_food_stacks value reads as 0 (never a phantom meal),
    and a missing jobs list reads as 0 queued: a missing stocks
    key reads the same way in _summary, so the two agree."""
    queued = _count_jobs(summary, "PrepareMeal") \
        if isinstance(summary.get("jobs"), list) else 0
    queued += _pending_manager_order_amount(summary, "PrepareMeal")
    # Cookable first (2026-12-12): raw_food_stacks counts
    # process-only/rotten plants a meal cannot take, so orders
    # created against it pend forever and hold the fort's whole
    # raw count hostage (live Zokunthob: orders 28/29/30,
    # amount_left 12 against raw 1, cook blocked at "-11 free").
    stacks = summary.get("cookable_stacks")
    if not isinstance(stacks, int) or isinstance(stacks, bool):
        stacks = summary.get("raw_food_stacks")
    if not isinstance(stacks, int) or isinstance(stacks, bool):
        stacks = summary.get("food_stacks")
    if not isinstance(stacks, int) or isinstance(stacks, bool):
        return 0
    return max(0, stacks - queued)


def _season_index(status: dict[str, Any]) -> Optional[int]:
    """Current season 0-3 (spring..winter) from the status section,
    or derived from year_tick when the collect predates the
    season_index field. None when neither is available — the
    caller treats that as "unknown", never as spring."""
    idx = status.get("season_index")
    if isinstance(idx, int) and not isinstance(idx, bool) \
            and 0 <= idx <= 3:
        return idx
    tick = status.get("year_tick")
    if isinstance(tick, int) and not isinstance(tick, bool) \
            and tick >= 0:
        return (tick // 100800) % 4
    return None


#: The need-naming reason the farm rule logs when no season plan
#: is on hand at all (a direct caller, or the daemon's probe
#: failed): the rule defers to the farm task instead of guessing
#: a crop by seed count. The string is the dedup key in
#: logged_farm_fallow, so it must stay one fixed literal.
_FARM_NO_PLAN_WHY = (
    "no season plan on hand — plant the season plan's crop "
    "(run the farm task)")


def _farm_plan_entry(farm_plan: Any,
                     plot_id: Any) -> Optional[dict[str, Any]]:
    """One plot's season-plan entry, or None when the plan has
    none for it / the entry is malformed.

    ``farm_plan`` is compute_season_plan's ``{plot_id: {"plant":
    raw | None, "why": str}}``. Keys are ints in-process; a str
    key is honoured too (a plan that crossed JSON). A non-dict
    entry, a plant that is neither None nor a non-empty str, or
    a why that is not a non-empty str is not an entry — the
    caller fails closed on it, never plants a guessed crop."""
    if not isinstance(farm_plan, dict):
        return None
    entry = farm_plan.get(plot_id)
    if entry is None and not isinstance(plot_id, str):
        entry = farm_plan.get(str(plot_id))
    if not isinstance(entry, dict):
        return None
    if "plant" not in entry or "why" not in entry:
        return None
    plant = entry.get("plant")
    if plant is not None and (not isinstance(plant, str)
                              or not plant):
        return None
    why = entry.get("why")
    if not isinstance(why, str) or not why:
        return None
    return entry


def _brewable_plant_units(
        summary: dict[str, Any],
        include_excluded: bool = False) -> dict[str, int]:
    """Brewable plant units in stock, per plant raw id — see
    materials.brewable_plant_units. The rule lives there so it
    cannot drift across the copies again (2026-11-27, external
    review C3). The summary carries the same by_material list
    the stocks section does, so it is passed straight through.
    Brew-excluded species are out by default (they cannot be
    brewed); the kitchen rules pass include_excluded where
    they decide about the ban itself."""
    from . import materials as _materials
    return _materials.brewable_plant_units(
        summary, include_excluded=include_excluded)


def _kitchen_excluded(summary: dict[str, Any]) -> set[tuple[str, str]]:
    """(plant, exc_type) pairs the kitchen section says are
    forbidden (exc_type lowercased: \"cook\" / \"brew\").

    A missing or malformed kitchen section reads as an empty set —
    the forbid rules then cannot tell what is already forbidden
    (they re-fire, and the action is idempotent, so the cost is one
    wasted slot, not a wrong write), and the clear rule only fires
    on what the section actually reports, so an unknown section
    never clears an exclusion the planner cannot see.
    """
    out: set[tuple[str, str]] = set()
    kitchen = summary.get("kitchen")
    if not isinstance(kitchen, dict):
        return out
    for e in kitchen.get("brewable") or []:
        if not isinstance(e, dict):
            continue
        plant = e.get("plant")
        etype = e.get("type")
        if isinstance(plant, str) and isinstance(etype, str):
            out.add((plant, etype.lower()))
    return out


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
    # A non-list section never raises out of the hold read
    # either (a malformed collect reads as "unknown", never
    # as near or far) — see the non-dict guards below.
    if not isinstance(hostiles, list) \
            or not isinstance(citizens, list):
        return None
    best: Optional[int] = None
    for h in hostiles:
        # A malformed entry never raises out of the hold read:
        # a non-dict hostile/citizen, or a pos that is not a
        # 3-tuple, is skipped (the LP-21 fail-open shape — an
        # unknown position is never read as near or far).
        if not isinstance(h, dict):
            continue
        hp = h.get("pos") or []
        if len(hp) != 3:
            continue
        for c in citizens:
            if not isinstance(c, dict):
                continue
            cp = c.get("pos") or []
            if len(cp) != 3:
                continue
            d = max(abs(hp[0] - cp[0]), abs(hp[1] - cp[1]))
            if hp[2] != cp[2]:
                d += 10  # different z-level: not an immediate threat
            if best is None or d < best:
                best = d
    return best


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _pos3_or_none(v: Any) -> Optional[tuple[int, int, int]]:
    if isinstance(v, (list, tuple)) and len(v) == 3 \
            and all(_is_int(c) for c in v):
        return (v[0], v[1], v[2])
    return None


def _shelter_rect(state: dict[str, Any]) -> Optional[list[int]]:
    """Rect for a new Shelter burrow, from verified state only.

    Bounding box (padded 2, clamped to 25x25 around the median)
    of building centres on their modal z-level, farm plots
    excluded (a shelter that includes the fields keeps sending
    civilians to the field edge); with fewer than two such
    buildings, the citizens' own positions. None when neither
    source yields a point — never a blind rect.
    """
    points: list[tuple[int, int, int]] = []
    buildings = state.get("buildings")
    if isinstance(buildings, dict):
        for b in buildings.get("list") or []:
            if not isinstance(b, dict) \
                    or b.get("type") == "FarmPlot":
                continue
            p = _pos3_or_none(b.get("center"))
            if p is not None:
                points.append(p)
    if len(points) < 2:
        points = []
        units = state.get("units")
        if isinstance(units, dict):
            for c in units.get("citizens") or []:
                if isinstance(c, dict):
                    p = _pos3_or_none(c.get("pos"))
                    if p is not None:
                        points.append(p)
    if not points:
        return None
    z = max({p[2] for p in points},
            key=lambda zz: sum(1 for p in points if p[2] == zz))
    pts = [p for p in points if p[2] == z]
    xs = sorted(p[0] for p in pts)
    ys = sorted(p[1] for p in pts)
    x0, x1 = xs[0] - 2, xs[-1] + 2
    y0, y1 = ys[0] - 2, ys[-1] + 2
    if x1 - x0 > 24:
        mid = xs[len(xs) // 2]
        x0, x1 = mid - 12, mid + 12
    if y1 - y0 > 24:
        mid = ys[len(ys) // 2]
        y0, y1 = mid - 12, mid + 12
    return [max(0, x0), max(0, y0), z, x1, y1, z]


def _shelter_decisions(state: dict[str, Any],
                       assessment: dict[str, Any]
                       ) -> list[Decision]:
    """Deterministic civilian-shelter rule (siege defense).

    Fires on siege-scale hostiles (>= SHELTER_HOSTILE_COUNT) at
    ANY distance, on a near/critical tier with 2+ hostiles, and
    on any single building destroyer (seal-limits — one
    forgotten beast is a siege a door cannot stop):
    create the Shelter burrow if missing (unassigned — the
    civilian alert restricts everyone, and a per-citizen
    assignment would keep restricting jobs after stand-down),
    then raise the civilian alert on it. When the map is clear
    and the alert is still up on Shelter, lower it. A missing
    or malformed burrows section reads as unknown: no decision,
    never a duplicate create. The burrow is not a fence (it
    restricts jobs, not movement, and stops no hostile) — it
    keeps civilians from walking out to gather/haul into the
    siege and gathers them at the fort core while the seal /
    muster response runs.

    Sealable-shelter half: on the same trigger, lock each
    unlocked door once every citizen is inside the room
    behind it, or when hostiles close on the doorway itself
    (see _shelter_lock_decisions — hostile-to-citizen tier
    alone sealed empty rooms when the near citizen was a
    far-out gatherer).
    The lock fires even when the alert is already up: citizens
    need ticks to path inside after the alert, and the tick
    they are all in is the tick the door must shut. Goal keys
    are threat:seal:bldg_<id>, so the Planner's sealed set and
    the clear-map stand-down unlock cover these locks too.
    """
    section = state.get("burrows")
    if not isinstance(section, dict):
        return []
    burrows = section.get("burrows")
    alerts = section.get("alerts")
    idx = section.get("civ_alert_idx")
    if not isinstance(burrows, list) \
            or not isinstance(alerts, list) or not _is_int(idx):
        return []
    shelter = next((b for b in burrows if isinstance(b, dict)
                    and b.get("name") == SHELTER_BURROW_NAME
                    and _is_int(b.get("id"))), None)
    active = alerts[idx] if 0 <= idx < len(alerts) else None
    alert_up = bool(shelter is not None
                    and isinstance(active, dict)
                    and isinstance(active.get("burrows"), list)
                    and shelter["id"] in active["burrows"])
    hostiles = assessment.get("hostiles") or []
    count = len(hostiles)
    if count == 0:
        if alert_up:
            out = [Decision(
                3, "threat",
                "lower the civilian alert: map clear",
                "No hostiles remain; lift the Shelter alert so "
                "civilians can work outside the burrow again.",
                "set_civilian_alert", {"burrow_name": None},
                goal_key="threat:shelter_stand_down")]
            # Remove the siege wall-seal (room tile beside
            # the door) after lowering the alert — the
            # removal job is outside-burrow work. Idempotent
            # no-op when no wall was built.
            bbox = shelter.get("bbox") if shelter else None
            if isinstance(bbox, (list, tuple)) \
                    and len(bbox) == 6 \
                    and all(_is_int(v) for v in bbox):
                for door in doors_in_state(state) or []:
                    pos = _pos3_or_none(door.get("pos"))
                    if pos is None or pos[2] != bbox[2]:
                        continue
                    dx = (1 if bbox[0] > pos[0]
                          else -1 if bbox[3] < pos[0] else 0)
                    dy = (1 if bbox[1] > pos[1]
                          else -1 if bbox[4] < pos[1] else 0)
                    if dx == 0 and dy == 0:
                        continue
                    wall_pos = [pos[0] + dx, pos[1] + dy,
                                pos[2]]
                    if bbox[0] <= wall_pos[0] <= bbox[3] \
                            and bbox[1] <= wall_pos[1] <= bbox[4]:
                        out.append(Decision(
                            3, "threat",
                            "remove the shelter wall-seal",
                            "map clear; remove the wall at "
                            f"{wall_pos} beside the shelter "
                            "door so citizens can leave",
                            "remove_wall", {"pos": wall_pos},
                            goal_key="threat:unseal_wall:"
                            f"bldg_{door['id']}"))
                        break
            return out
        return []
    tier = assessment.get("tier")
    # A lone building destroyer seals too (seal-limits): the
    # count tiers alone never fired for one forgotten beast /
    # demon / werebeast / troll — exactly the hostile a locked
    # door does not stop — so the fort gathered outside until
    # it arrived. The flag comes from the caste raw
    # (assess_threat), so generated destroyers count; a lone
    # goblin thief still does not trigger the seal.
    destroyer = any(
        isinstance(h, dict)
        and isinstance(h.get("flags"), list)
        and "building_destroyer" in h["flags"]
        for h in hostiles)
    if count < SHELTER_HOSTILE_COUNT and not destroyer \
            and not (count >= 2 and tier in ("near", "critical")):
        return []
    dist = assessment.get("nearest_distance")
    locks = _shelter_lock_decisions(
        state, tier, count, dist, hostiles, alert_up=alert_up)
    if alert_up:
        return locks
    reason = (
        f"{count} hostile(s) on the map"
        + (f", nearest {dist} tiles from a citizen"
           if _is_int(dist) else "")
        + "; confine civilians to the Shelter burrow now, "
        "before outside jobs walk them into the siege.")
    out: list[Decision] = []
    if shelter is None:
        rect = _shelter_rect(state)
        if rect is None:
            return []
        out.append(Decision(
            1, "threat", "create the Shelter burrow", reason,
            "create_burrow",
            {"burrow_name": SHELTER_BURROW_NAME, "rect": rect,
             "assign_all_citizens": False},
            goal_key="threat:shelter_burrow"))
    out.append(Decision(
        1, "threat", "raise the civilian alert", reason,
        "set_civilian_alert",
        {"burrow_name": SHELTER_BURROW_NAME,
         "alert_name": SHELTER_ALERT_NAME},
        goal_key="threat:shelter_alert"))
    out.extend(locks)
    return out


#: Shelter direction vectors. The daemon picks the direction
#: whose doorway+room tiles pass the dig gate (a hilltop stair
#: can breach open sky east while west stays capped); east is
#: the default when no direction was derived.
SHELTER_DIRS = {"east": (1, 0), "west": (-1, 0),
                "south": (0, 1), "north": (0, -1)}


def _shelter_geometry(stairs: tuple[int, int, int],
                      direction: Any = "east"
                      ) -> tuple[tuple[int, int, int], list[int]]:
    """(doorway, room rect) for a stair and shelter direction.

    Geometry (one definition, shared by the build route, the
    burrow, and the inside check): stair landing one level
    below the surface stair, a single doorway tile beside it,
    then a 3x3 room behind the doorway. The tiles flanking
    the doorway stay solid wall, so the doorway is the room's
    only entrance — a door built in an open 7x7 room seals
    nothing, hostiles walk around it. 3x3 (not bigger): a
    4x5 room east of the clean-base stair breaches open sky
    on the hill slope and the dig gate refuses it (live
    2026-12-12, tile (97,93,174))."""
    dx, dy = SHELTER_DIRS.get(direction, (1, 0)) \
        if isinstance(direction, str) else (1, 0)
    sx, sy, sz = stairs
    doorway = (sx + dx, sy + dy, sz - 1)
    px, py = abs(dy), abs(dx)  # perpendicular unit
    xs = [doorway[0] + dx * i + px * j
          for i in (1, 2, 3) for j in (-1, 0, 1)]
    ys = [doorway[1] + dy * i + py * j
          for i in (1, 2, 3) for j in (-1, 0, 1)]
    room = [min(xs), min(ys), sz - 1, max(xs), max(ys), sz - 1]
    return doorway, room


def _shelter_inside_count(state: dict[str, Any],
                          doorway: tuple[int, int, int]
                          ) -> tuple[int, int, Optional[list]]:
    """(inside, total, room) for the room behind a doorway.

    Any of the four directions (the door alone does not say
    which); the direction with the most citizens inside wins.
    A citizen whose position will not read counts as outside:
    locking on an unreadable position could trap him out.
    (0, 0, None) when the citizen list will not read."""
    units = state.get("units")
    if not isinstance(units, dict):
        return (0, 0, None)
    citizens = units.get("citizens")
    if not isinstance(citizens, list) or not citizens:
        return (0, 0, None)
    positions = []
    for c in citizens:
        p = _pos3_or_none(c.get("pos")) \
            if isinstance(c, dict) else None
        positions.append(p)
    # The Shelter burrow bbox names the real room; direction
    # rooms overlap at corners, so a tie (everyone in a
    # corner) must not pick a walk-around direction for the
    # wall-seal tile.
    preferred = None
    section = state.get("burrows")
    if isinstance(section, dict) \
            and isinstance(section.get("burrows"), list):
        for b in section["burrows"]:
            if isinstance(b, dict) \
                    and b.get("name") == "Shelter":
                bbox = b.get("bbox")
                if isinstance(bbox, (list, tuple)) \
                        and len(bbox) == 6 \
                        and all(_is_int(v) for v in bbox):
                    preferred = list(bbox)
    best = -1
    best_room = None
    for name in SHELTER_DIRS:
        dx, dy = SHELTER_DIRS[name]
        _door, room = _shelter_geometry(
            (doorway[0] - dx, doorway[1] - dy, doorway[2] + 1),
            name)
        inside = sum(
            1 for p in positions
            if p is not None and p[2] == room[2]
            and room[0] <= p[0] <= room[3]
            and room[1] <= p[1] <= room[4])
        if inside > best or (inside == best
                             and room == preferred):
            best, best_room = inside, room
    return (best, len(positions), best_room)


def _citizens_inside_shelter(state: dict[str, Any],
                             doorway: tuple[int, int, int]
                             ) -> bool:
    inside, total, _room = _shelter_inside_count(state, doorway)
    return total > 0 and inside == total


#: Hostile-to-doorway distance at which the shelter door locks
#: even with stragglers out, provided at least half the
#: citizens are already inside. The advance window between
#: decides is 1200 ticks (150 under the daemon's siege
#: shortening) and a hostile covers ~1 tile per 10 ticks, so
#: waiting for the last gatherer past this line lets the
#: siege follow the citizens through the open doorway.
SHELTER_LOCK_DOORWAY_TILES = 25
#: Hostile this close to the doorway: seal whoever is inside,
#: no fraction asked — the next decide may be after entry.
SHELTER_SEAL_DOORWAY_TILES = 8
#: Admission (seal-hardening RR3-6/9): a citizen outside the
#: seal (straggler cut off by a lock tier, or a migrant who
#: arrived mid-siege) this close to the doorway, with every
#: hostile beyond SHELTER_LOCK_DOORWAY_TILES, gets the seal
#: opened for him — wall removed, door unlocked — and the
#: all-inside rule re-walls once he is in. Closer hostiles
#: than that keep the seal shut: opening it would trade the
#: room for one citizen, and a forbidden door alone leaks
#: (citizens clear its bit, hostiles follow them in).
SHELTER_ADMIT_DOORWAY_TILES = 12


def _shelter_lock_decisions(state: dict[str, Any], tier: Any,
                            count: int, dist: Any,
                            hostiles: Any = None,
                            alert_up: bool = False
                            ) -> list[Decision]:
    """Lock / wall / admit at the shelter doorway.

    The metric is hostile distance to the DOORWAY plus how
    many citizens are already inside — not hostile distance
    to the nearest citizen: a gatherer far out with hostiles
    10 tiles from HIM used to lock the door at once (near
    tier) while the camp was still pathing in, sealing an
    empty room with everyone outside. Lock when: every
    citizen is inside; or hostiles are within
    SHELTER_LOCK_DOORWAY_TILES of the doorway and at least
    half the citizens are inside; or hostiles are within
    SHELTER_SEAL_DOORWAY_TILES of the doorway at all.

    Wall-seal (the real seal — a forbidden door alone leaks,
    live scratch 2026-12-12) when: every citizen is inside;
    or hostiles are within SHELTER_SEAL_DOORWAY_TILES with at
    least one citizen inside (seal-hardening RR3-6: at that
    range waiting for the straggler loses the room, not just
    the straggler); or a building-destroyer hostile is
    within SHELTER_LOCK_DOORWAY_TILES and at least half are
    inside (RR3-7: destroyers smash doors of any material at
    level 2, wooden at level 1, but a completed constructed
    wall is terrain to them — the wall must not wait for the
    last straggler while a troll eats the door).

    Admission (RR3-6/9): alert up, someone inside, a citizen
    outside within SHELTER_ADMIT_DOORWAY_TILES of the
    doorway, and every hostile beyond
    SHELTER_LOCK_DOORWAY_TILES — remove the wall-seal and
    unlock the door so the straggler / mid-siege migrant can
    enter; the all-inside rule re-walls behind him. Gated on
    evidence a seal exists (door forbidden, or the outsider
    is at the door itself — touching it clears the forbidden
    bit, so a waiting citizen beside a standing wall reads
    unlocked) so the gathering phase does not spam verified
    no-op removals. Malformed buildings read as no plannable
    doors (doors_in_state is tolerant)."""
    hostile_pos = []
    destroyer = False
    if isinstance(hostiles, list):
        for h in hostiles:
            if isinstance(h, dict):
                hp = _pos3_or_none(h.get("pos"))
                if hp is not None:
                    hostile_pos.append(hp)
                flags = h.get("flags")
                if isinstance(flags, list) \
                        and "building_destroyer" in flags:
                    destroyer = True
    out: list[Decision] = []
    # Every door, not just unlocked: the wall-seal must keep
    # being emitted after the lock lands (or the door is
    # captured) until the wall stands; only the lock step
    # itself is gated on unlocked + not captured.
    for door in doors_in_state(state) or []:
        pos = _pos3_or_none(door.get("pos"))
        if pos is None:
            continue
        inside, total, room = _shelter_inside_count(state, pos)
        if total == 0 or room is None:
            continue
        door_dist = min(
            (max(abs(hp[0] - pos[0]), abs(hp[1] - pos[1]),
                 abs(hp[2] - pos[2])) for hp in hostile_pos),
            default=None)
        dx = (1 if room[0] > pos[0]
              else -1 if room[3] < pos[0] else 0)
        dy = (1 if room[1] > pos[1]
              else -1 if room[4] < pos[1] else 0)
        wall_pos = [pos[0] + dx, pos[1] + dy, pos[2]]
        if inside == total:
            why = ("every citizen is inside the shelter room "
                   "— seal the doorway before the siege arrives")
        elif door_dist is not None and \
                door_dist <= SHELTER_SEAL_DOORWAY_TILES:
            why = (f"hostiles {door_dist} tiles from the "
                   f"shelter doorway with {inside}/{total} "
                   "citizens inside — seal now or the siege "
                   "walks in behind them")
        elif door_dist is not None and \
                door_dist <= SHELTER_LOCK_DOORWAY_TILES and \
                inside * 2 >= total:
            why = (f"hostiles {door_dist} tiles from the "
                   f"shelter doorway and {inside}/{total} "
                   "citizens inside — seal before the siege "
                   "reaches the doorway; stragglers are cut off")
        else:
            why = None
        if why is None:
            # Admission: open the seal for a citizen outside
            # while the siege is still far from the doorway.
            if not alert_up or inside == 0 \
                    or inside == total \
                    or (door_dist is not None and door_dist
                        <= SHELTER_LOCK_DOORWAY_TILES):
                continue
            units = state.get("units")
            citizens = units.get("citizens") \
                if isinstance(units, dict) else None
            outsider_dist = None
            if isinstance(citizens, list):
                for c in citizens:
                    cp = _pos3_or_none(c.get("pos")) \
                        if isinstance(c, dict) else None
                    if cp is None:
                        continue
                    if cp[2] == room[2] \
                            and room[0] <= cp[0] <= room[3] \
                            and room[1] <= cp[1] <= room[4]:
                        continue
                    d = max(abs(cp[0] - pos[0]),
                            abs(cp[1] - pos[1]),
                            abs(cp[2] - pos[2]))
                    outsider_dist = d if outsider_dist is None \
                        else min(outsider_dist, d)
            if outsider_dist is None \
                    or outsider_dist > SHELTER_ADMIT_DOORWAY_TILES:
                continue
            if door.get("forbidden") is not True \
                    and outsider_dist > 2:
                continue
            bid = door["id"]
            out.append(Decision(
                1, "threat", "admit the citizen outside the seal",
                f"{total - inside} citizen(s) outside the "
                f"shelter seal, nearest {outsider_dist} tiles "
                f"from the doorway, hostiles "
                f"{door_dist if door_dist is not None else 'far'}"
                " tiles away — remove the wall-seal so he can "
                "enter; it re-walls once everyone is inside",
                "remove_wall", {"pos": wall_pos},
                goal_key=f"threat:admit_wall:bldg_{bid}"))
            if door.get("forbidden") is True \
                    and door.get("captured") is not True:
                out.append(Decision(
                    1, "threat", "unlock the shelter door to admit",
                    "citizen outside the seal and the siege is "
                    "far from the doorway — unlock for entry",
                    "unlock_door", {"building_id": bid},
                    goal_key=f"threat:admit_unlock:bldg_{bid}"))
            continue
        bid = door["id"]
        wall = inside == total or (
            inside >= 1 and door_dist is not None and (
                door_dist <= SHELTER_SEAL_DOORWAY_TILES
                or (destroyer
                    and door_dist <= SHELTER_LOCK_DOORWAY_TILES
                    and inside * 2 >= total)))
        if wall:
            # Material from the room's wood reserve in the
            # normal case; build_wall takes the nearest
            # accessible log/block either way.
            stocks = state.get("stocks")
            # RR4-4: reachable only — a wall gated on cavern
            # wood/stone never gets built.
            wood = (_reachable_stock(stocks, "wood_units")
                    if isinstance(stocks, dict) else None)
            stone = (_reachable_stock(stocks, "stone_units")
                     if isinstance(stocks, dict) else None)
            if (_is_int(wood) and wood >= 1) or \
                    (_is_int(stone) and stone >= 1):
                out.append(Decision(
                    1, "threat", "wall the shelter doorway",
                    f"{count} hostile(s) on the map; {why} — "
                    f"wall the room tile beside the door at "
                    f"{wall_pos}: a forbidden door alone leaks "
                    "(citizens clear its bit, hostiles follow"
                    + (", and a building destroyer smashes the "
                       "door itself" if destroyer else "")
                    + "); a completed constructed wall stops "
                    "both",
                    "build_wall", {"pos": wall_pos},
                    goal_key=f"threat:seal_wall:bldg_{bid}"))
        if door.get("forbidden") is not False \
                or door.get("captured") is True:
            continue
        out.append(Decision(
            1, "threat", "lock the shelter door",
            f"{count} hostile(s) on the map"
            + (f", nearest {dist} tiles from a citizen"
               if _is_int(dist) else "")
            + "; " + why + ".",
            "lock_door", {"building_id": bid},
            goal_key=f"threat:seal:bldg_{bid}"))
    return out

def _shelter_stockpile_decision(
        state: dict[str, Any],
        doorway: tuple[int, int, int],
        room: list[int]) -> Optional[Decision]:
    """Siege reserve: a food stockpile inside the shelter
    room, so a sealed fort drinks/eats without opening the
    door, plus a 1x1 wood pile as wall-seal material.
    Complete (None) when both piles overlap the room (or a
    pile's categories will not read — unknown never
    duplicates). The food pile is 2x2
    anchored at the room corner farthest from the doorway,
    leaving the doorway side clear to stand in."""
    buildings = state.get("buildings")
    if not isinstance(buildings, dict) \
            or not isinstance(buildings.get("list"), list):
        return None
    have = {"food": False, "wood": False}
    for b in buildings["list"]:
        if not isinstance(b, dict) \
                or b.get("type") != "Stockpile":
            continue
        if not all(_is_int(b.get(k))
                   for k in ("x1", "y1", "x2", "y2", "z")):
            continue
        if b["z"] != room[2] or b["x2"] < room[0] \
                or b["x1"] > room[3] or b["y2"] < room[1] \
                or b["y1"] > room[4]:
            continue
        cats = b.get("stockpile_categories")
        if cats is None:
            return None
        if isinstance(cats, list):
            for cat in have:
                if cat in cats:
                    have[cat] = True
    if have["food"] and have["wood"]:
        return None
    if have["food"]:
        # Wall material reserve: one log inside the room so
        # the siege wall-seal builds without opening the
        # door to haul material in.
        wx = room[0] if doorway[0] <= room[0] else room[3]
        wy = room[1] if doorway[1] <= room[1] else room[4]
        if doorway[0] > room[3]:
            wx = room[3]
        if doorway[1] > room[4]:
            wy = room[4]
        return Decision(
            2, "threat", "stock wall material in the shelter",
            "shelter holds food/drink but no wall material: "
            "the siege seal walls the doorway from inside "
            "(a forbidden door alone leaks — citizens clear "
            "its bit and hostiles follow), and hauling a log "
            "in mid-siege opens the door — place a wood "
            "stockpile in the room now",
            "create_stockpile",
            {"category": "wood", "pos": [wx, wy, room[2]],
             "width": 1, "height": 1},
            goal_key="threat:shelter_route:woodpile")
    # 2x2 at the far corner from the doorway.
    x0 = room[3] - 1 if doorway[0] <= room[0] else room[0]
    y0 = room[4] - 1 if doorway[1] <= room[1] else room[1]
    if doorway[0] > room[3]:
        x0 = room[0]
    if doorway[1] > room[4]:
        y0 = room[1]
    return Decision(
        2, "threat", "stock the shelter room",
        "shelter sealed and burrowed but holds no food or "
        "drink: a sealed siege would thirst citizens to the "
        "locked door (clearing its forbidden bit) — place a "
        "food stockpile in the room so haulers stock the "
        "reserve before any siege",
        "create_stockpile",
        {"category": "food", "pos": [x0, y0, room[2]],
         "width": 2, "height": 2},
        goal_key="threat:shelter_route:stockpile")


def _shelter_doorway_from_room(
        state: dict[str, Any], room: list[int],
        dig_site: Optional[dict[str, Any]]
        ) -> Optional[tuple[int, int, int]]:
    """Doorway tile for a burrowed shelter room whose door is
    gone. The route places the food stockpile at the corner
    farthest from the doorway, so the pile's offset inside
    the room names the doorway side; failing that, the dig
    site's shelter direction (room lies that way from the
    doorway). None when neither reads — never guess a tile
    to build a door in."""
    cx = (room[0] + room[3]) // 2
    cy = (room[1] + room[4]) // 2
    buildings = state.get("buildings")
    if isinstance(buildings, dict) \
            and isinstance(buildings.get("list"), list):
        for b in buildings["list"]:
            if not isinstance(b, dict) \
                    or b.get("type") != "Stockpile" \
                    or b.get("z") != room[2]:
                continue
            cats = b.get("stockpile_categories")
            if not isinstance(cats, list) or "food" not in cats:
                continue
            if not all(_is_int(b.get(k))
                       for k in ("x1", "y1", "x2", "y2")):
                continue
            if b["x1"] > room[0]:
                return (room[0] - 1, cy, room[2])
            if b["x2"] < room[3]:
                return (room[3] + 1, cy, room[2])
            if b["y1"] > room[1]:
                return (cx, room[1] - 1, room[2])
            if b["y2"] < room[4]:
                return (cx, room[4] + 1, room[2])
    direction = dig_site.get("shelter_dir") \
        if isinstance(dig_site, dict) else None
    if direction in SHELTER_DIRS:
        dx, dy = SHELTER_DIRS[direction]
        return (cx - dx * 2, cy - dy * 2, room[2])
    return None


def _shelter_make_door_decision(
        summary: dict[str, Any],
        reason: str) -> Optional[Decision]:
    """Queue a shelter door item: wooden at the carpenter
    first, stone at the mason when the carpenter (or wood) is
    gone (seal-limits: a destroyer that smashes the shelter
    door often rampages the surface workshops next — the
    seal-hardening live troll destroyed the carpenter — and
    the rebuild then waited on workshop recovery while the
    room stood doorless). Either door seals the same doorway;
    the wall-seal is the destroyer-proof half either way.
    Unknown stocks/jobs abstain, never guess."""
    if not summary.get("has_jobs") \
            or not summary.get("has_stocks"):
        return None
    carpenter = _workshop(summary, "Carpenters")
    if carpenter is not None \
            and _is_int(carpenter.get("id")) \
            and summary.get("wood") is not None \
            and summary["wood"] >= 1:
        if _count_jobs(summary, "CustomReaction") > 0:
            # A wooden door may already be on the bench;
            # wait for it rather than also queueing stone.
            return None
        return Decision(
            2, "threat", "make a door for the shelter",
            reason + f"; wood {summary['wood']}u — queue a "
            "wooden door at the carpenter",
            "queue_job",
            {"building_id": carpenter["id"],
             "job": "make_door", "count": 1},
            goal_key="threat:shelter_route:make_door")
    mason = _workshop(summary, "Masons")
    if mason is not None and _is_int(mason.get("id")) \
            and summary.get("stone") is not None \
            and summary["stone"] >= 1 \
            and _count_jobs(summary, "ConstructDoor") == 0:
        return Decision(
            2, "threat", "make a stone door for the shelter",
            reason + f"; no carpenter/wood for a wooden door, "
            f"stone {summary['stone']}u — queue a stone door "
            "at the mason so the room can seal again",
            "queue_job",
            {"building_id": mason["id"],
             "job": "make_stone_door", "count": 1},
            goal_key="threat:shelter_route:make_stone_door")
    return None


def _sealable_shelter_decision(
        state: dict[str, Any], summary: dict[str, Any],
        dig_site: Optional[dict[str, Any]],
        no_pick: bool) -> Optional[Decision]:
    """Early sealable-shelter route (Zokunthob follow-up).

    The siege rule confines civilians, but a surface camp has
    nothing to seal: no door, no underground. This route
    builds the seal BEFORE any siege, one step per tick, from
    the daemon-derived dig site: down-stair, up-stair, doorway
    tile, offset room (see _shelter_geometry), wooden door
    in the doorway, Shelter burrow over the room. It fires
    regardless of stone stock — the §5 dig waits for stone 0,
    which is how a fort with stone on hand stayed a doorless
    camp until the undead arrived.

    Stage comes from dig_site: "stairs"/"upstairs"/"room"
    (daemon staging) plus "shelter_stage"
    ("doorway"/"room"/"dug", daemon column reads of the
    doorway and room-centre tiles). deep=True (the §5 room
    dug out) says NOTHING about the shelter doorway: reading
    it as dug sent the live fort's door build at a wall tile
    (decision 548) and the doorway was never dug. Unknown
    inputs abstain, never guess:
    no dig site, unreadable buildings, no able miner, no pick,
    no carpenter, or no wood each return None and the other
    rules (workshop build, gather, labor) close the gap.
    Complete when a Door stands in the doorway, the Shelter
    burrow's bbox is the room (a pre-existing surface Shelter
    burrow is retargeted underground, never read as done),
    and a food stockpile stands in the room (the siege
    reserve: without drink/food inside, thirst walks
    citizens to the locked door and clears its forbidden
    bit — observed live 2026-12-12).
    """
    if not summary.get("has_buildings") \
            or not summary.get("has_units"):
        return None
    # At least two sane citizens with readable positions: a
    # sole/insane/malformed citizen list is a dying fort (the
    # slab/survival rules own it) or an unreadable collect —
    # the route must not queue work there.
    citizens = summary.get("citizen_list") or []
    if any(not isinstance(c, dict)
           or _pos3_or_none(c.get("pos")) is None
           for c in citizens):
        return None
    sane = [c for c in citizens if not _is_mood_insane(c)]
    if len(sane) < 2:
        return None
    # Completion is read from the fort itself, not the dig
    # site: once the deep dig advances, the derived stairs
    # move a level down and the built door no longer sits in
    # a derived doorway — the route then dug an up-stair
    # below the finished shelter (live scratch 2026-12-12).
    # Shelter burrow bbox + a Door on a tile adjacent to it
    # (same z) is the seal; only the stockpile step may
    # remain.
    section = state.get("burrows")
    if isinstance(section, dict) \
            and isinstance(section.get("burrows"), list):
        shelter = next(
            (b for b in section["burrows"]
             if isinstance(b, dict)
             and b.get("name") == SHELTER_BURROW_NAME), None)
        bbox = shelter.get("bbox") if shelter else None
        if isinstance(bbox, (list, tuple)) and len(bbox) == 6 \
                and all(_is_int(v) for v in bbox) \
                and bbox[2] == bbox[5] \
                and bbox[3] - bbox[0] <= 4 \
                and bbox[4] - bbox[1] <= 4:
            doors = doors_in_state(state)
            if doors is not None:
                for d in doors:
                    pos = _pos3_or_none(d.get("pos"))
                    if pos is None or pos[2] != bbox[2]:
                        continue
                    adjacent = (
                        (pos[0] in (bbox[0] - 1, bbox[3] + 1)
                         and bbox[1] <= pos[1] <= bbox[4])
                        or (pos[1] in (bbox[1] - 1, bbox[4] + 1)
                            and bbox[0] <= pos[0] <= bbox[3]))
                    if adjacent:
                        return _shelter_stockpile_decision(
                            state, pos, list(bbox))
                # Room burrowed but no door beside it: the door
                # was destroyed (building destroyer, RR3-7
                # live scratch 2026-12-13: troll smashed the
                # locked wooden door) or never placed. Rebuild
                # it in the doorway derived from the room
                # itself — the dig site's stairs may have
                # moved below the shelter, and deriving the
                # doorway from them dug an up-stair under the
                # room instead of replacing the door.
                doorway = _shelter_doorway_from_room(
                    state, list(bbox), dig_site)
                if doorway is None:
                    return None
                reason = ("shelter room stands but its door is "
                          "gone (destroyed or never placed) — "
                          "the room cannot seal without it")
                if summary.get("has_items") \
                        and summary["items_by_type"].get(
                            "DOOR", 0) >= 1:
                    return Decision(
                        2, "threat", "rebuild the shelter door",
                        reason + f"; place the door in the "
                        f"doorway at {doorway}",
                        "build_furniture",
                        {"kind": "Door", "pos": list(doorway)},
                        goal_key="threat:shelter_route:"
                        "build_door")
                return _shelter_make_door_decision(
                    summary, reason)
    if not isinstance(dig_site, dict):
        return None
    stairs = _pos3_or_none(dig_site.get("stairs"))
    if stairs is None or stairs[1] < 2:
        return None
    sx, sy, sz = stairs
    doorway, room = _shelter_geometry(
        stairs, dig_site.get("shelter_dir"))
    doors = doors_in_state(state)
    if doors is None:
        return None
    doorways = {_shelter_geometry(stairs, name)[0]
                for name in SHELTER_DIRS}
    built_door = next(
        (d for d in doors
         if _pos3_or_none(d.get("pos")) in doorways), None)
    door_built = built_door is not None
    # Open doorway flank: the §5 room was dug around the
    # doorway first, so a door there seals nothing — wall
    # the flank before any later step (daemon records the
    # open flank tiles; malformed reads abstain from the
    # wall step, never guess a tile).
    flank_open = dig_site.get("shelter_flank_open")
    if isinstance(flank_open, list) and flank_open:
        flank = _pos3_or_none(flank_open[0])
        if flank is not None and (
                (summary.get("wood") or 0) >= 1
                or (summary.get("stone") or 0) >= 1):
            return Decision(
                2, "threat", "wall the shelter doorway flank",
                "the shelter doorway at "
                f"{doorway} has an open flank at {flank} "
                "(the §5 room was dug around it) — hostiles "
                "would walk around the door; build a wall "
                "there so the doorway is the only entrance",
                "build_wall", {"pos": list(flank)},
                goal_key="threat:shelter_route:wall")
    if door_built:
        # Burrow rect follows the built door's direction.
        for name in SHELTER_DIRS:
            cand_door, cand_room = _shelter_geometry(stairs, name)
            if cand_door == _pos3_or_none(built_door.get("pos")):
                doorway, room = cand_door, cand_room
                break
    if door_built:
        section = state.get("burrows")
        if not isinstance(section, dict) \
                or not isinstance(section.get("burrows"), list):
            return None
        shelter = next(
            (b for b in section["burrows"]
             if isinstance(b, dict)
             and b.get("name") == SHELTER_BURROW_NAME), None)
        if shelter is None:
            return Decision(
                2, "threat",
                "create the Shelter burrow underground",
                "shelter door built in the doorway at "
                f"{doorway}; confine civilians to the "
                "underground room behind it on a siege alert, "
                "not the surface camp",
                "create_burrow",
                {"burrow_name": SHELTER_BURROW_NAME,
                 "rect": room, "assign_all_citizens": False},
                goal_key="threat:shelter_route:burrow")
        bbox = shelter.get("bbox")
        if not (isinstance(bbox, (list, tuple))
                and len(bbox) == 6
                and all(_is_int(v) for v in bbox)):
            # No bbox read: cannot tell the underground room
            # burrow from a surface one — abstain, never read
            # existence as completion.
            return None
        if list(bbox) != list(room):
            return Decision(
                2, "threat",
                "retarget the Shelter burrow underground",
                "a Shelter burrow exists but covers "
                f"{list(bbox)}, not the shelter room {room} — "
                "a surface burrow confines civilians to the "
                "camp the siege walks into; move it behind "
                f"the door at {doorway}",
                "retarget_burrow",
                {"burrow_name": SHELTER_BURROW_NAME,
                 "rect": room},
                goal_key="threat:shelter_route:retarget")
        return _shelter_stockpile_decision(state, doorway, room)
    stage = dig_site.get("stage")
    shelter_stage = dig_site.get("shelter_stage")
    dig_kwargs = {
        "surface_z": dig_site.get("surface_z")
        if _is_int(dig_site.get("surface_z")) else sz,
        "buildings": summary["buildings"],
        "entrance": [sx, sy],
    }
    reason = ("no sealable shelter: the fort is a surface camp "
              "with no door to lock against a siege — build "
              "the underground shelter now, before hostiles "
              "arrive")
    if stage == "room" and shelter_stage not in (
            "doorway", "room", "dug"):
        # Landing dug but the daemon found no direction whose
        # doorway+room tiles pass the dig gate (slope breach
        # every way, or unreadable): abstain, never dig blind.
        return None
    if shelter_stage != "dug" and (
            stage in ("stairs", "upstairs", "room")
            or shelter_stage in ("doorway", "room")):
        from .stress import dig_allowed as _dig_allowed_fn
        miners = [c for c in summary["citizen_list"]
                  if isinstance(c, dict)
                  and isinstance(c.get("labors"), list)
                  and "MINE" in c["labors"]]
        try:
            able = _dig_allowed_fn(miners)
        except TypeError:
            able = False
        if not able or no_pick:
            return None
        if stage == "stairs":
            box = [sx, sy, sz, sx, sy, sz]
            mode, step = "down-stair", "dig_stairs"
            what = "dig the shelter stair down"
        elif stage == "upstairs":
            box = [sx, sy, sz - 1, sx, sy, sz - 1]
            mode, step = "up-stair", "dig_upstairs"
            what = "carve the shelter up-stair below"
        elif shelter_stage == "room":
            box, mode, step = room, "dig", "dig_room"
            what = "dig out the underground shelter room"
        else:
            box = [doorway[0], doorway[1], doorway[2],
                   doorway[0], doorway[1], doorway[2]]
            mode, step = "dig", "dig_doorway"
            what = "dig the shelter doorway tile"
        return Decision(
            2, "threat", what, reason, "dig_to_completion",
            {"box": box, "mode": mode, **dig_kwargs},
            goal_key=f"threat:shelter_route:{step}")
    if shelter_stage != "dug":
        return None
    # Room dug: door item -> place it; no item -> make one.
    if summary.get("has_items") \
            and summary["items_by_type"].get("DOOR", 0) >= 1:
        return Decision(
            2, "threat", "build the shelter door",
            reason + f"; place the door in the doorway at "
            f"{doorway}, the room's only entrance",
            "build_furniture",
            {"kind": "Door", "pos": list(doorway)},
            goal_key="threat:shelter_route:build_door")
    return _shelter_make_door_decision(
        summary, reason + " for the shelter doorway")


def _wounded(summary: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in summary["citizen_list"]
            if (c.get("wound_count") or 0) > 0]


def _distressed(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """Citizens past a measured distress line (EVENTS.md)."""
    out = []
    for c in summary["citizen_list"]:
        # LP-21: a malformed citizen record never raises out of
        # decide() — a non-dict entry is skipped, and a non-dict
        # counters/stress section reads as empty (the same
        # fail-open shape the rule already used for a missing
        # section: unknown is never read as distressed).
        if not isinstance(c, dict):
            continue
        counters = c.get("counters")
        counters = counters if isinstance(counters, dict) else {}
        stress = c.get("stress")
        stress = stress if isinstance(stress, dict) else {}
        kinds = []
        # Per-value coercion (events per-value track): a
        # malformed counter reads as 0 (that kind does not fire —
        # a malformed reading must not invent distress), never a
        # raise. Bool is not an int.
        hunger = counters.get("hunger")
        if type(hunger) is int and hunger >= 50_000:
            kinds.append("starving")
        thirst = counters.get("thirst")
        if type(thirst) is int and thirst >= 30_000:
            kinds.append("thirsty")
        sleepiness = counters.get("sleepiness")
        if type(sleepiness) is int and sleepiness >= 60_000:
            kinds.append("exhausted")
        cat = stress.get("category")
        if type(cat) is int and cat in (0, 1):
            kinds.append("stressed")
        if kinds:
            out.append({"id": c.get("id"), "name": c.get("name"),
                        "kinds": kinds})
    return out


def recent_death_needs(deaths: Any, refuted: Any,
                       now_tick: Optional[int],
                       year: Any,
                       fort_save_dir: str = "") -> dict[str, Any]:
    """Recent, diagnosed, unrefuted thirst/hunger deaths.

    R3-P2-2: the planner's read of the Store's death diagnoses
    (``store.diagnose_death``: "died of thirst (...)", "died of
    hunger (...)"). Returns ``{"thirst": n, "hunger": n,
    "thirst_tick": latest | None, "hunger_tick": latest | None}``
    — the counts rule 2d acts on, plus the latest tick of each
    kind for the reason text.

    Guards (a death that fails any of them never counts):
    - the record must be a dict with a strict-int ``unit_id``
      (bools rejected) and ``tick`` and a str ``cause`` —
      anything else is skipped, never a raise;
    - the (unit_id, tick) pair must not be in ``refuted`` — the
      Journal's durable ``death_refuted`` rows (see
      ``death_backfill.journal_refuted_deaths``) or a set of
      such pairs; a malformed refuted mapping reads as empty,
      never as a refutation;
    - the death must be in the state's calendar ``year``
      (``tick // TICKS_PER_YEAR``) — the deaths table spans
      forts and years, and a pre-LP-14 year-local tick reads as
      year 0, so it can never pass;
    - the death must belong to this fort: when both the row's
      ``fort`` (the save dir it was recorded under, c562f1d)
      and ``fort_save_dir`` are known non-empty strings, the
      row counts only when :func:`same_fort_save` says so (a
      dated-backup reload and a -dup/-clean aside are the same
      fort). An unattributed row (pre-column, unknown save dir)
      or an unknown current dir fails OPEN — the row counts,
      as the year filter alone did before;
    - the death must be within DEATH_RECENT_TICKS of
      ``now_tick`` and not in the future (a future tick is a
      rewound-timeline report, not a death that happened).
      Without a usable clock (``now_tick`` None / non-int, or
      ``year`` non-int) the function abstains entirely — unknown
      is never read as recent.
    - the cause must start with "died of thirst" / "died of
      hunger" (case-insensitive): only the diagnosed need-deaths
      count. Wounds ("died of wounds"), exhaustion, and the
      "unknown cause — ..." rows have no brew/cook response and
      stay silent here — a report-derived "unknown cause — last
      report: ... died of thirst" is still unknown, not a
      diagnosis, and does not count.
    - a need-death on an insane dwarf never counts:
      diagnose_death marks it "while insane" (the dwarf would
      not eat/drink, however much was in stock — Stukos
      Unollorbam, thirst 73909, drink 29 in stock), so it is an
      insanity death, not a supply failure. Rule 2d, the survival
      escalation's immediacy check, and the SURVIVAL block's
      death line all read these counts, so all three stop
      brewing/cooking for a dwarf who will never eat or drink.
      The diagnosis itself names the slab route instead.
    """
    out: dict[str, Any] = {"thirst": 0, "hunger": 0,
                           "thirst_tick": None, "hunger_tick": None}
    if type(now_tick) is not int or type(year) is not int:
        return out
    refuted_pairs: set[tuple[int, int]] = set()
    if isinstance(refuted, dict):
        _items = refuted.keys()
    elif isinstance(refuted, (set, frozenset, list, tuple)):
        _items = refuted
    else:
        _items = []
    for _pair in _items:
        if (isinstance(_pair, tuple) and len(_pair) == 2
                and type(_pair[0]) is int
                and type(_pair[1]) is int):
            refuted_pairs.add(_pair)
    if not isinstance(deaths, (list, tuple)):
        return out
    for _death in deaths:
        if not isinstance(_death, dict):
            continue
        _uid = _death.get("unit_id")
        _tick = _death.get("tick")
        _cause = _death.get("cause")
        if type(_uid) is not int or type(_tick) is not int \
                or not isinstance(_cause, str):
            continue
        if (_uid, _tick) in refuted_pairs:
            continue
        if _tick // TICKS_PER_YEAR != year:
            continue
        _fort = _death.get("fort")
        if (isinstance(_fort, str) and _fort
                and isinstance(fort_save_dir, str)
                and fort_save_dir
                and not same_fort_save(_fort, fort_save_dir)):
            continue
        if _tick > now_tick or now_tick - _tick > DEATH_RECENT_TICKS:
            continue
        _low = _cause.strip().lower()
        # Insanity, not supply: a need-death diagnose_death marked
        # "while insane" is a dwarf who would not eat/drink, not a
        # chain that failed — it never counts here (see the
        # docstring). The cause string is the only channel: the
        # deaths rows carry no mood field.
        if "insane" in _low and (_low.startswith("died of thirst")
                                 or _low.startswith("died of hunger")):
            continue
        if _low.startswith("died of thirst"):
            out["thirst"] += 1
            if out["thirst_tick"] is None or _tick > out["thirst_tick"]:
                out["thirst_tick"] = _tick
        elif _low.startswith("died of hunger"):
            out["hunger"] += 1
            if out["hunger_tick"] is None or _tick > out["hunger_tick"]:
                out["hunger_tick"] = _tick
    return out


def _insane_mood_label(citizen: Any) -> str:
    """'Melancholy' / 'Raving' / 'Berserk' for an insane citizen,
    'insane' when the mood cannot be named. The name-first
    order is deliberate (kept from the pre-unification copy):
    on a record whose id and name disagree, the name wins —
    moods.insane_mood_name reads id-first, so the two differ
    only on such inconsistent records, which the collect never
    produces (both labels come from one df.mood_type). The
    sets/map are the canonical moods ones (lp21-shared-helper).
    """
    if not isinstance(citizen, dict):
        return "insane"
    name = citizen.get("mood_name")
    if isinstance(name, str) and name in INSANE_MOOD_NAMES:
        return name
    mood = citizen.get("mood")
    if isinstance(mood, int) and not isinstance(mood, bool):
        return INSANE_MOOD_ID_TO_NAME.get(mood, "insane")
    return "insane"


def _able_workers(citizens: Any) -> list[dict[str, Any]]:
    """Citizens who can work (LP-21): dict records, not
    mood-insane, stress category in 2..6.

    Never raises on malformed records: a non-dict citizen, a
    missing/non-dict stress dict, or a non-int/out-of-range
    category reads as NOT able — the same fail-closed direction
    as stress.classify (an unreadable dwarf is never counted as
    hands because his stress could not be read). The survival
    rule then fires instead of silently assuming workers exist.
    """
    if not isinstance(citizens, (list, tuple)):
        return []
    able: list[dict[str, Any]] = []
    for c in citizens:
        if not isinstance(c, dict):
            continue
        if _is_mood_insane(c):
            continue
        stress = c.get("stress")
        category = (stress.get("category")
                    if isinstance(stress, dict) else None)
        if (isinstance(category, int)
                and not isinstance(category, bool)
                and 2 <= category <= 6):
            able.append(c)
    return able


def _able_holder(citizen: Any) -> bool:
    """True when a citizen holding a labor counts as hands:
    sane (LP-21) and not at breaking point (VG-49: a
    category-0 dwarf takes no work jobs, so counting him
    reads a labor want as met while queued work sits
    handless). Category 1 counts — a highly stressed dwarf
    works. Unreadable stress fails closed (not a holder),
    the _able_workers direction. Never raises."""
    if not isinstance(citizen, dict):
        return False
    if _is_mood_insane(citizen):
        return False
    stress = citizen.get("stress")
    category = (stress.get("category")
                if isinstance(stress, dict) else None)
    return (isinstance(category, int)
            and not isinstance(category, bool)
            and 1 <= category <= 6)


def _site_occupied(buildings: list, site: tuple) -> bool:
    """True when any building's rect overlaps the site (a pos
    of 3 ints, or a box of 6). A building carries x1/y1/x2/y2/z.
    This mirrors postcondition._rect_overlap (same validation,
    same overlap rule) — if that rule changes, change this one
    too; a malformed entry never counts as an overlap. One rule
    for both callers: the bed rule in decide() (skip verified bed
    sites a building already stands on) and Planner._cause_still_holds
    (a blocked site is free only when no building overlaps it)."""
    if len(site) == 3:
        x, y, z = site
        w, h = 1, 1
    elif len(site) == 6:
        x, y, z = site[0], site[1], site[2]
        w = site[3] - site[0] + 1
        h = site[4] - site[1] + 1
    else:
        return False
    for b in buildings:
        if not isinstance(b, dict):
            continue
        try:
            x1, y1, x2, y2, bz = (b["x1"], b["y1"], b["x2"],
                                 b["y2"], b["z"])
        except (KeyError, TypeError):
            continue
        if any(isinstance(v, bool) or not isinstance(v, int)
               for v in (x1, y1, x2, y2, bz)):
            continue
        if (bz == z and x1 <= x + w - 1 and x2 >= x
                and y1 <= y + h - 1 and y2 >= y):
            return True
    return False


def _bed_sites(raw: Any) -> list[tuple[int, int, int]]:
    """Verified bed sites from the sites dict, validated.

    The daemon derives bed_sites from placement.find_sites
    ("furniture", 1x1, subtype "bed") — every entry is a verified
    free + reachable tile. A malformed entry (not [x, y, z] ints)
    raises ValueError rather than silently proposing a bad tile:
    decide() is pure over the sites it is given, so bad sites in
    means a loud failure, not a doomed build.
    """
    sites: list[tuple[int, int, int]] = []
    for entry in raw or []:
        if (isinstance(entry, (list, tuple)) and len(entry) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in entry)):
            sites.append((entry[0], entry[1], entry[2]))
        else:
            raise ValueError(
                f"bad bed site {entry!r} in sites['bed_sites'] "
                "(want [x, y, z] ints)")
    return sites


# ----------------------------------------------------------------------
# Throughput step B: per-domain budgets + aging + domain tiebreak
# (action-throughput-design.md §3 Option B).
# ----------------------------------------------------------------------

def _is_model_decider(decider: Any) -> bool:
    """True for a model-class decider label: ``llm:<model>``
    or ``hal``. The survival ladder, its landed counting, and
    the exact-target credit treat HAL ticks like model ticks
    — HAL is an external decider that can ignore a survival
    need exactly the way the model can, so a HAL tick must
    not silently reset the ladder a model tick built. Rule
    ticks return False."""
    return decider == "hal" or (
        isinstance(decider, str) and decider.startswith("llm:"))


#: Explicit domain order for the decide() tiebreak. The old sort key
#: (priority, domain) compared domains alphabetically, which ranked
#: expansion above threat at equal priority — a P1 dig outranked a
#: P1 threat hold. An unknown domain sorts after every known one.
DOMAIN_RANK = {"threat": 0, "needs": 1, "production": 2,
               "nobles": 3, "expansion": 4}

#: Game ticks of deferral per effective-priority step: a decision
#: deferred 5 ticks runs one priority step hotter, floored at 1.
AGING_STEP_TICKS = 5

#: Deferral age (game ticks) at which a non-survival decision is
#: starved: it leaves the effective-priority order and queues
#: oldest-first ahead of every non-survival decision that is not
#: starved (see _decision_sort_key). ~8 game days — several
#: planner ticks at the observed 3k-13k tick advance, so normal
#: priority order gets its chance first, but the wait is bounded.
#: Live shape (THR-B bar 2): needs:craft P4 deferred at ages
#: 3215 -> 13712 -> 26544 behind fresh P1 production; at this
#: threshold it executes on the 13712 tick instead of deferring
#: a third time.
STARVED_AGE_TICKS = 10_000


def domain_rank(domain: Any) -> int:
    """Rank of a decision domain for the decide() tiebreak (lower
    runs first). Unknown or malformed domains sort last, never
    raise — decide() must never die on a bad domain string."""
    if not isinstance(domain, str):
        return len(DOMAIN_RANK)
    return DOMAIN_RANK.get(domain, len(DOMAIN_RANK))


def effective_priority(priority: Any, ticks_deferred: Any) -> int:
    """Priority after aging: ``priority - ticks_deferred // 5``,
    floored at 1. Non-int inputs raise TypeError (the caller
    passes rule priorities and journaled tick counts, both ints);
    a negative deferral reads as 0, never as a promotion."""
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise TypeError(
            f"priority must be int, got {priority!r}")
    if isinstance(ticks_deferred, bool) \
            or not isinstance(ticks_deferred, int):
        raise TypeError(
            f"ticks_deferred must be int, got {ticks_deferred!r}")
    return max(1, priority - max(0, ticks_deferred)
               // AGING_STEP_TICKS)


def _deferred_ages(deferred_first_seen: Any,
                   now_tick: Any) -> dict[str, int]:
    """goal_key -> game ticks deferred, for the sort's aging.
    The Planner's first-seen map (throughput step E, keyed by
    goal_key) against the absolute game-tick clock: a decision
    deferred N game ticks runs N // 5 priority steps hotter
    (effective_priority). Malformed aging input degrades to no
    aging: a non-dict map, a non-int clock, or a non-int
    first-seen entry all read as "never deferred" for that
    decision — decide() (and the safety-net merge) never die
    on the aging input."""
    ages: dict[str, int] = {}
    if isinstance(deferred_first_seen, dict) \
            and isinstance(now_tick, int) \
            and not isinstance(now_tick, bool):
        for _key, _first in deferred_first_seen.items():
            if not isinstance(_key, str):
                continue
            if isinstance(_first, int) \
                    and not isinstance(_first, bool):
                ages[_key] = max(0, now_tick - _first)
    return ages


def _decision_sort_key(
        d: "Decision",
        ages: dict[str, int]) -> tuple[int, int, int, int, int]:
    """Sort key: (tier, effective priority / age, static
    priority, domain, age).

    Tier 0 is survival (threat/needs P1/P2): it always runs
    first, in (effective, static, domain) order, so a P1 threat
    hold precedes everything and aging never promotes a
    non-survival decision ahead of survival work. Tier 2 is
    everything else in that same order. Tier 1, between them,
    is the starved queue: non-survival decisions deferred at
    least STARVED_AGE_TICKS, oldest first.

    The static-priority term is the R2-5 fix. Aging is 5 game
    ticks per step, but one planner tick advances the game
    thousands of ticks, so EVERY decision deferred once floors
    at effective priority 1 — and with domain rank as the only
    tiebreak, aged production (rank 2) then preempts the nobles
    appoints (rank 3) forever while any aged production want
    exists (live scratch 2026-12-08: manager P2 and broker P3
    deferred 8 straight ticks behind aged P4 clothing/bed
    wants, journal ids 16-66). Static priority restores the
    intended order among floored decisions.

    But static priority alone starves the aged row against a
    FRESH stream (THR-B bar 2, live 2026-12-13): an aged P4
    (effective P1) deferred at ages 3215 -> 13712 -> 26544
    because each tick's fresh P1 production also reads
    effective P1 and wins the static tiebreak 1 < 4, and the
    non-survival budget is one slot — promotion into execution
    never happened. Aging saturates at the floor, so no age
    ever outranks a fresh P1 in tier 2. The starved tier is
    the bound: past STARVED_AGE_TICKS the oldest starved
    decision takes the non-survival slot ahead of any fresh
    non-survival work, and oldest-first means a stream of
    newly-starved higher-priority rows queues BEHIND it, so
    every starved decision eventually executes. Survival is
    untouched: separate budget, tier 0 order."""
    age = ages.get(d.goal_key, 0)
    eff = effective_priority(d.priority, age)
    if _is_survival_decision(d):
        return (0, eff, d.priority, domain_rank(d.domain), -age)
    if age >= STARVED_AGE_TICKS:
        return (1, -age, d.priority, domain_rank(d.domain), 0)
    return (2, eff, d.priority, domain_rank(d.domain), -age)


def _is_survival_decision(d: "Decision") -> bool:
    """True when a decision spends a survival-budget slot:
    threat P1/P2 or needs P1/P2 (the design's survival set).
    Threat P2 joined in safety-net-threat: the sealable-
    shelter route (dig/door/burrow/reserve, all P2 threat)
    sat in the non-survival budget, where an aged craft-
    relief step (P4 needs, effective P1) took the single
    other slot ahead of building the seal. Static priority,
    not effective: aging promotes a decision inside its own
    budget, it never moves it into the survival budget."""
    return ((d.domain == "threat" and d.priority in (1, 2))
            or (d.domain == "needs"
                and d.priority in (1, 2)))


#: Collect sections the survival rules cannot decide without:
#: stocks (drink/food levels) and units (citizens + hostiles —
#: the threat read rides units.hostiles). A collect that
#: attempted either and failed (section timeout under CPU
#: contention: stocks.lua/units.lua measured ~30 s each on the
#: live fort, food-chain audit 2026-12-12) leaves the planner
#: blind on survival while buildings/jobs still read fine — the
#: old shape abstained on brew/gather and still emitted
#: expansion/production, spending the tick (and the dwarves)
#: on non-survival work over a possibly-starving fort.
SURVIVAL_SECTIONS = ("stocks", "units")

#: goal_key of the hold log the blindness gate emits.
COLLECT_BLIND_GOAL = "collect:blind-hold"


def survival_blind_sections(state: Any) -> list[str]:
    """Survival sections a collect attempted but did not deliver.

    A section is blind when the collect's ``errors`` names it
    (or, for stocks, its stocks.lua sibling ``items``), or when
    the state is a collect document (carries ``meta``/``errors``)
    and the section is missing or malformed in the fields the
    survival rules read (stocks drink/food ints; units
    citizens/hostiles lists). A partial hand-built state with no
    collect markers and no error entry is NOT blind — absence
    there means "not part of this state", the long-standing
    decide() contract the offline tests rely on; only a collect
    that tried and failed (the live path always collects the
    full fast set) triggers the gate. Malformed input never
    raises: a non-dict state is blind on both."""
    if not isinstance(state, dict):
        return list(SURVIVAL_SECTIONS)
    errors = state.get("errors")
    failed = {e.get("section") for e in errors
              if isinstance(e, dict)} \
        if isinstance(errors, list) else set()
    is_collect = "errors" in state or "meta" in state
    # A partial collect records the sections it attempted
    # (observe.collect meta.sections): absence of a section it
    # never asked for is not blindness. A collect document
    # without that record is a full collect (the tick path and
    # every pre-existing snapshot), so missing = failed there.
    meta = state.get("meta")
    attempted = meta.get("sections") \
        if isinstance(meta, dict) else None
    if isinstance(attempted, list):
        attempted = {s for s in attempted
                     if isinstance(s, str)}
    else:
        attempted = None

    def _attempted(section: str) -> bool:
        return is_collect and (attempted is None
                               or section in attempted)

    blind: list[str] = []
    stocks = state.get("stocks")
    if "stocks" in failed or "items" in failed or (
            _attempted("stocks") and not (
                isinstance(stocks, dict)
                and _stock_int(stocks.get("drink_units"))
                is not None
                and _stock_int(stocks.get("food_units"))
                is not None)):
        blind.append("stocks")
    units = state.get("units")
    if "units" in failed or (_attempted("units") and not (
            isinstance(units, dict)
            and isinstance(units.get("citizens"), list)
            and isinstance(units.get("hostiles"), list))):
        blind.append("units")
    return blind


def _blind_gate(decisions: list[Decision],
                state: Any) -> tuple[list[Decision],
                                     list[Decision]]:
    """(kept, held) under collect blindness.

    When no survival section is blind, everything is kept.
    When blind, only survival decisions (threat P1/P2, needs
    P1/P2 — the set whose own rule guards had enough data to
    fire) and log decisions (no game effect, honest
    journaling) survive; every expansion/production/nobles/
    lower-needs decision is held. The gate is idempotent and
    order-preserving, so decide(), the model-tick merge, and
    tick()'s post-injection pass can all apply it."""
    if not survival_blind_sections(state):
        return list(decisions), []
    kept: list[Decision] = []
    held: list[Decision] = []
    for d in decisions:
        if _is_survival_decision(d) or d.action == "log":
            kept.append(d)
        else:
            held.append(d)
    return kept, held


def _blind_hold_log(state: Any,
                    held: list[Decision]) -> Decision:
    """The honest hold row for a blind tick: names the blind
    sections and what was held, so the journal never reads as
    a quiet tick over a starving fort."""
    blind = survival_blind_sections(state)
    held_txt = ", ".join(
        f"{d.goal_key or d.action} ({d.domain} P{d.priority})"
        for d in held[:8])
    if len(held) > 8:
        held_txt += f", +{len(held) - 8} more"
    return Decision(
        1, "needs", "hold non-survival work: survival collect "
        "blind",
        f"collect failed/degraded on {', '.join(blind)} — "
        f"drink/food/citizen/threat state unknown, so only "
        f"survival decisions may fire this tick; held "
        f"{len(held)} non-survival decision(s)"
        + (f": {held_txt}" if held_txt else ""),
        "log", {}, goal_key=COLLECT_BLIND_GOAL)


def _coerce_budget(value: Any, name: str) -> int:
    """A per-tick slot budget from config: an int (or an integral
    float, e.g. ``2.0`` from JSON), clamped at 0. Anything else —
    a string, a bool, a fractional float, None — raises TypeError
    instead of silently capping the tick at a nonsense number."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be int, got {value!r}")
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float) and value.is_integer():
        return max(0, int(value))
    raise TypeError(f"{name} must be int, got {value!r}")


# ----------------------------------------------------------------------
# Rules: decide(state, events) -> ordered decisions (pure)
# ----------------------------------------------------------------------

def _manager_appoint_decision(
        citizen_list: list) -> Optional[Decision]:
    """Rule 3's manager-appoint decision, or None.

    Appoint the first sane adult citizen — the daemon resolves
    the unit id; the decision names the rule. An insane dwarf
    never appears in the appoint chooser (act_labor.lua is
    sane-only the same way), so naming one fails after 21
    advances and leaves the Appoint screen open, blocking the
    planner loop (live 2026-12-05, Udib Melancholy, first in
    observe order). The first working citizen is the default
    pick; when he is insane the pick falls to the next sane one
    and the reason names the skip. None means no sane candidate
    exists — decide() logs that case instead; the safety net
    stays silent (it must not log-spam every model tick).
    """
    _working = [c for c in citizen_list
                if isinstance(c, dict)
                and c.get("profession")
                not in _NONWORKING_PROFESSIONS]
    _first = _working[0] if _working else None
    leader = next((c for c in _working
                   if not _is_mood_insane(c)), None)
    if leader is None:
        return None
    _detail = ("no manager appointed — manager orders are "
               "never worked without one (verified live)")
    if _first is not None and _first is not leader:
        _detail += (f". {_first.get('name')} "
                    f"({_insane_mood_label(_first)}) skipped "
                    "— insane dwarves never appear in the "
                    "appoint chooser; appointing "
                    f"{leader.get('name')} instead")
    return Decision(
        2, "nobles", "appoint a manager",
        _detail,
        "ui:appoint_noble",
        {"position": "manager", "unit_id": leader["id"]},
        goal_key="nobles:manager")


def _broker_appoint_decision(
        citizen_list: list) -> Optional[Decision]:
    """The broker-appoint decision, or None (R2-5 trade route).

    Same candidate discipline as the manager appoint: the first
    sane working citizen, insane dwarves skipped (they never
    appear in the appoint chooser). The caller gates on a trade
    depot existing and no broker appointed — without a depot
    there is no trade screen for a broker to work, and the
    snapshot's "broker: none appointed" was previously a dead
    end: ui.appoint_noble supported "broker" (TRADE) but no
    rule ever proposed it, so a caravan could arrive at a depot
    with nobody whose Appraisal makes trade values accurate
    (TRADING.md section 8). Priority 3: below the manager (who gates
    all manager orders), above infrastructure — a caravan's
    window is finite once it is at the depot.
    """
    _working = [c for c in citizen_list
                if isinstance(c, dict)
                and c.get("profession")
                not in _NONWORKING_PROFESSIONS]
    _first = _working[0] if _working else None
    leader = next((c for c in _working
                   if not _is_mood_insane(c)), None)
    if leader is None:
        return None
    _detail = ("trade depot built but no broker appointed — "
               "trade values are estimates without a broker's "
               "Appraisal, and the trade screen needs a trader "
               "at the depot (TRADING.md section 8)")
    if _first is not None and _first is not leader:
        _detail += (f". {_first.get('name')} "
                    f"({_insane_mood_label(_first)}) skipped "
                    "— insane dwarves never appear in the "
                    "appoint chooser; appointing "
                    f"{leader.get('name')} instead")
    return Decision(
        3, "nobles", "appoint a broker",
        _detail,
        "ui:appoint_noble",
        {"position": "broker", "unit_id": leader["id"]},
        goal_key="nobles:broker")


def _merge_suspended_maps(*maps: Any) -> dict[int, set[int]]:
    """Union of resume maps (unit -> job-id set) for the
    boundary rules' ``other_suspended``: a unit suspended by
    ANY other rule is skipped, so no two rules double-claim
    one suspension. Malformed entries are dropped, never
    raised over (the survival rules validate again)."""
    out: dict[int, set[int]] = {}
    for m in maps:
        if not isinstance(m, dict):
            continue
        for uid, value in m.items():
            if not isinstance(uid, int) or isinstance(uid, bool):
                continue
            if isinstance(value, int) \
                    and not isinstance(value, bool):
                out.setdefault(uid, set()).add(value)
            elif isinstance(value, (set, list, tuple, frozenset)):
                ids = {j for j in value
                       if isinstance(j, int)
                       and not isinstance(j, bool)}
                if ids:
                    out.setdefault(uid, set()).update(ids)
    return out


def _farm_decisions(s: dict[str, Any],
                    sites: Optional[dict[str, Any]],
                    farm_site: Any,
                    farm_plan: Optional[dict[Any, Any]],
                    logged_farm_fallow: Optional[Any],
                    still: Any,
                    net: bool = False) -> list[Decision]:
    """The farm steps, shared by decide() and the safety net.

    One source of truth (safety-net-farm): decide() runs the
    full rule (underground staple build, surface plot build to
    target, season-plan crop set, fallow/held logs); the safety
    net (``net=True``, model ticks) carries every actionable
    step — the P2 needs steps (urgent underground build when
    the surface biome is dead or food/drink is critical, and
    the fallow seeded plot's crop set) and, since RR3-5
    remainder4, the P5 farm-scaling builds (surface plot to
    target, peacetime underground staple, its irrigation) at
    their decide() priorities. Only the held/fallow logs stay
    rule-tick work (the well/food-stockpile net precedent: a
    log every model tick is journal spam, not a safety net;
    the fallow dedup set is not threaded to the net). Before this
    the whole rule lived in decide() only, so on model ticks
    (qwen4 primary) no farm step ever fired deterministically:
    live food hit 0 edible with dwarves starving (decision
    860) while the farm route waited on the model noticing,
    and PLANT enablement was model-improvised (decision 859).

    The PLANT toggle rides both paths: planting work (a crop
    set / plot build this tick, or a plot already carrying a
    crop) with too few sane PLANT holders enables the labor on
    the best-ranked candidate (rule 1b's ranking and goal_key,
    so backoff and dedup are shared). Want is 2 while food or
    drink is critical (rule 1b's want), else 1 — one planter
    works a 3x3 plot; the second hand is the critical-fort
    redundancy. Callers suppress the toggle when a labor
    toggle already fired this tick (decide: one toggle per
    tick; net: the model already enabled PLANT).
    """
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    drink = s["drink"]
    _drink_crit = drink is not None and drink <= DRINK_CRITICAL
    _eat_crit = (s["eat_now"] is not None
                 and s["eat_now"] <= FOOD_CRITICAL)
    _drink_txt = f"{drink}u" if drink is not None else "unknown"
    _eat_txt = (f"{s['eat_now']}u" if s["eat_now"] is not None
                else "unknown")
    _food_txt = (f"{s['food']}u" if s["food"] is not None
                 else "unknown")
    out: list[Decision] = []
    # Farm plots scale with the fort (LP-3): one 3x3 plot yields
    # ~8 plants per ~25-day cycle (~0.3/day) against ~3/day
    # consumption at 13 citizens, so farming alone never feeds the
    # fort — it is the steady trickle under gathering. Target one
    # plot per 5 citizens (min 2: the staple + one surface plot).
    # The staple first (FARMING_PLAN rule 1): one underground plot
    # (plump helmet, all seasons) before more surface plots. The
    # underground site comes from the daemon (a verified farm_plot
    # rect in the dug room); a plot counts as underground when its
    # z is below the surface farm site's z. One build per tick.
    farm_plots = s["building_summary"].get("FarmPlot", 0)
    farm_target = max(2, -(-s["citizens"] // 5))
    # Underground staple urgency (animal-planner): the staple
    # plot is P5 expansion in peacetime, but a fort whose only
    # plot is biome-dead (the season plan's fallow carries
    # biome_biomes — Zokunthob plot #5, BIOME_GLACIER /
    # BIOME_SWAMP_TEMPERATE_SALTWATER grows none of the seeds on
    # hand) or whose food/drink is critical has NO working farm
    # route: the underground plot is survival (P2, needs), the
    # seeds>=5 + still gate relaxes to any seeds (the staple is
    # food as well as drink), a second surface plot in the dead
    # biome is not built, and a missing dug-room site is a held
    # log naming the soil/mud room it needs instead of silence.
    _biome_dead: tuple = ()
    if isinstance(farm_plan, dict):
        for _entry in farm_plan.values():
            if isinstance(_entry, dict):
                _bb = _entry.get("biome_biomes")
                if isinstance(_bb, (tuple, list)) and _bb and all(
                        isinstance(b, str) and b for b in _bb):
                    _biome_dead = tuple(_bb)
                    break
    _staple_urgent = bool(_biome_dead) or _eat_crit or _drink_crit
    _farm_gate = (has_b and has_s and s["seeds"] is not None
                  and (s["seeds"] >= 1 if _staple_urgent
                       else s["seeds"] >= 5 and still is not None))
    if _farm_gate:
        underground_farm_site = sites.get("underground_farm_site") \
            if isinstance(sites, dict) else None
        if not (isinstance(underground_farm_site, (list, tuple))
                and len(underground_farm_site) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool)
                        for v in underground_farm_site)):
            underground_farm_site = None
        # Surface z: the daemon's sites carry it now; the surface
        # farm site's z is the fallback. Without either, an
        # existing plot cannot be told underground from surface
        # — underground_plots stays 0 and the build below may
        # duplicate a plot the fort already has underground;
        # that is the pre-existing fail-open, kept: a duplicate
        # staple plot is harmless, a missing one starves.
        surface_z = sites.get("surface_z") \
            if isinstance(sites, dict) else None
        if not (isinstance(surface_z, int)
                and not isinstance(surface_z, bool)):
            surface_z = farm_site[2] \
                if farm_site is not None else None
        underground_plots = 0
        if surface_z is not None:
            for plot in s["buildings"]:
                if not isinstance(plot, dict):
                    continue
                if plot.get("type") != "FarmPlot":
                    continue
                z = plot.get("z")
                if isinstance(z, int) and not isinstance(z, bool) \
                        and z < surface_z:
                    underground_plots += 1
        if underground_plots == 0 \
                and underground_farm_site is not None:
            _why = (
                f"surface plot biome ({', '.join(_biome_dead)}) "
                f"grows none of the seeds on hand — the "
                f"underground plump-helmet staple is the only "
                f"farm route" if _biome_dead else
                f"edible food {_eat_txt} / drink {_drink_txt} "
                f"critical and no underground plot — the "
                f"plump-helmet staple (all seasons, food and "
                f"drink) goes in the dug room"
                if _staple_urgent else
                f"{s['seeds']} seeds in stock and no "
                f"underground plot — the plump-helmet staple "
                f"goes in the dug room")
            if _site_needs_irrigation(sites):
                # Stone rect: a plot build would cancel on dry
                # stone. Irrigate first — the action refuses
                # fast with the named fix (channel above, water
                # source, bucket) when the site is not ready,
                # and muddies it when it is; the derivation's
                # mud_tiles then flips this branch to the build.
                out.append(Decision(
                    2 if _staple_urgent else 5,
                    "needs" if _staple_urgent else "expansion",
                    "irrigate the underground farm site",
                    _why + " — the dug-room rect is stone, so "
                    "it must be muddied by bucket brigade "
                    "before a plot can build on it",
                    "irrigate",
                    {"x": underground_farm_site[0],
                     "y": underground_farm_site[1],
                     "z": underground_farm_site[2],
                     "width": 3, "height": 3},
                    goal_key="expansion:farm-underground"))
            else:
                out.append(Decision(
                    2 if _staple_urgent else 5,
                    "needs" if _staple_urgent else "expansion",
                    "build an underground farm plot", _why,
                    "build_farm_plot",
                    {"x": underground_farm_site[0],
                     "y": underground_farm_site[1],
                     "z": underground_farm_site[2],
                     "width": 3, "height": 3},
                    goal_key="expansion:farm-underground"))
        elif underground_plots == 0 and _staple_urgent:
            _held = (
                f"no underground farm plot and no verified "
                f"dug-room farm site on hand "
                f"({'biome-dead surface plot ' + ', '.join(_biome_dead) if _biome_dead else 'food/drink critical'}; "
                f"edible food {_eat_txt}, drink {_drink_txt}) "
                f"— the plump-helmet staple needs a dug room "
                f"on soil (or muddied stone) below the surface; "
                f"dig the room / derive the site, gather "
                f"surface shrubs meanwhile")
            out.append(Decision(
                2, "needs",
                "underground staple held: no dug-room site",
                _held, "log", {"message": _held},
                goal_key="expansion:farm-underground:held"))
        elif farm_plots < farm_target and farm_site is not None \
                and not _biome_dead:
            out.append(Decision(
                5, "expansion", "build a farm plot",
                f"{s['seeds']} seeds in stock and {farm_plots} farm "
                f"plot(s) for {s['citizens']} citizens (target "
                f"{farm_target})",
                "build_farm_plot",
                {"x": farm_site[0], "y": farm_site[1], "z": farm_site[2],
                 "width": 3, "height": 3},
                goal_key="expansion:farm"))

    # Set the crop on a built farm plot that has none for this
    # season (LP-2, 2026-11-29; planner-farm-rule-alignment,
    # 2026-12-04). The build rule above makes the plot; without
    # this one the plot grows nothing and the fort never brews —
    # that was the live state for weeks (plot #9 built, no crop,
    # drink 0). The crop comes from the season plan
    # (farm_plan.compute_season_plan, threaded in as ``farm_plan``
    # by the daemon — the same plan the farm task plants from),
    # never from a seed-count ranking here: the old most-seeds
    # pick disagreed with the task in front of the model (one
    # crop suggested, another planted). The plot's current crop
    # rides in the buildings section (buildings.lua crop_index/
    # crop); a missing crop_index means "unknown", never
    # "fallow", so the rule fails closed. set_farm_crop
    # re-verifies the real light, biome and season against the
    # live raws before writing, so a wrong plan entry is refused
    # with a named cause, never planted. One plot per tick; once
    # the crop is set the rule stops firing for it. A plot growing
    # a crop outside the brewable table is only overridden while
    # drink is critical — never destroy a growing food crop for a
    # marginal gain. When the plan names no crop for the plot (no
    # seeds, no days left, no workshop) the rule logs the fallow
    # with the plan's reason instead of guessing a crop (action
    # "log": journaled, never executed, never an action slot);
    # one log per (plot, reason) — ``logged_farm_fallow`` dedups
    # it, like rule 1e3's suspended-construction log. With no
    # plan on hand at all the rule only names the need and defers
    # to the farm task, never a seed-count guess. A plot the plan
    # has no entry for (built after the cached plan) gets no
    # decision — the next plan refresh covers it, never a guess.
    if has_b and has_s and farm_plots > 0:
        for plot in s["buildings"]:
            if not isinstance(plot, dict):
                continue
            if plot.get("type") != "FarmPlot":
                continue
            if plot.get("construction_stage") not in (None, 3):
                continue
            if "crop_index" not in plot:
                continue  # unknown crop state: fail closed
            current = plot.get("crop")
            if current is not None and current in _FARM_CROPS:
                continue  # already planted with a brewable
            if current is not None and not (
                    drink is not None
                    and drink <= DRINK_CRITICAL):
                continue  # growing food; override only when
                # drink is known-critical (unknown drink never
                # overrides a food crop)
            pid = plot.get("id")
            if not isinstance(pid, int) or isinstance(pid, bool):
                continue  # malformed plot entry: fail closed
            if farm_plan is not None:
                entry = _farm_plan_entry(farm_plan, pid)
                if entry is None:
                    continue  # no entry / malformed: fail closed
                plant = entry["plant"]
                why = entry["why"]
                if plant is None:
                    if logged_farm_fallow is not None and (
                            pid, why) in logged_farm_fallow:
                        continue  # this fallow already journaled
                    out.append(Decision(
                        5, "needs",
                        f"farm plot #{pid} lies fallow this season",
                        f"farm plot #{pid} has no brewable crop for "
                        f"this season; the season plan names no crop "
                        f"for it: {why} (drink {_drink_txt}, food "
                        f"{_food_txt})",
                        "log",
                        {"plot_id": pid, "why": why},
                        goal_key="needs:farm-fallow"))
                    break  # one plot per tick
                out.append(Decision(
                    2, "needs",
                    f"plant {plant} on farm plot",
                    f"farm plot #{pid} has no brewable crop for "
                    f"this season; the season plan names {plant} "
                    f"({why}) (drink {_drink_txt}, food "
                    f"{_food_txt})",
                    "set_farm_crop",
                    {"building_id": pid, "plant": plant},
                    goal_key="needs:farm-crop"))
                break  # one plot per tick
            # No plan on hand: name the need, never a crop.
            if logged_farm_fallow is not None and (
                    pid, _FARM_NO_PLAN_WHY) in logged_farm_fallow:
                continue  # this need already journaled
            out.append(Decision(
                5, "needs",
                f"farm plot #{pid} needs its season crop",
                f"farm plot #{pid} has no brewable crop for this "
                f"season; {_FARM_NO_PLAN_WHY} (drink {_drink_txt}, "
                f"food {_food_txt})",
                "log",
                {"plot_id": pid, "why": _FARM_NO_PLAN_WHY},
                goal_key="needs:farm-fallow"))
            break  # one plot per tick

    if net:
        # RR3-5 remainder4: the P5 scaling builds ride too;
        # only logs (held/fallow) stay rule-tick work.
        out = [d for d in out
               if d.action in ("set_farm_crop",
                               "build_farm_plot",
                               "irrigate")]
    # Crop set before plot build: the crop set is instant and
    # ripen-windowed (growdur 300 = 25 days left or the season
    # plan names no crop), the underground build is slow and
    # its execution wait burns game ticks — live scratch
    # 2026-12-13 the build executed first and the window
    # crossed before the crop step landed. Stable partition:
    # every other step keeps its order.
    out = ([d for d in out if d.action == "set_farm_crop"]
           + [d for d in out if d.action != "set_farm_crop"])
    # PLANT labor (safety-net-farm): a crop set with nobody
    # holding PLANT is a designation that never plants — the
    # same shape as rule 1c's dig with no miner. Fires when
    # planting work exists (this tick's farm step, or a built
    # plot already carrying a crop to plant/harvest) and sane
    # holders are below the want; unknown labors fail closed
    # (a citizen without a labors list is never read as
    # lacking it, rule 1b's discipline).
    _planting_work = any(
        d.action in ("set_farm_crop", "build_farm_plot")
        for d in out)
    _crop_standing = has_b and any(
        isinstance(plot, dict)
        and plot.get("type") == "FarmPlot"
        and plot.get("construction_stage") in (None, 3)
        and ((isinstance(plot.get("crop_index"), int)
              and not isinstance(plot.get("crop_index"), bool)
              and plot["crop_index"] >= 0)
             or plot.get("crop") is not None)
        for plot in s["buildings"])
    if s["has_units"] and (_planting_work or _crop_standing):
        _want = 2 if (_eat_crit or _drink_crit) else 1
        _holders = [c for c in s["citizen_list"]
                    if isinstance(c, dict)
                    and isinstance(c.get("labors"), list)
                    and "PLANT" in c["labors"]
                    and _able_holder(c)]
        if len(_holders) < _want:
            _candidates = [c for c in s["citizen_list"]
                           if isinstance(c, dict)
                           and isinstance(c.get("id"), int)
                           and not isinstance(c.get("id"), bool)
                           and isinstance(c.get("labors"), list)
                           and "PLANT" not in c["labors"]
                           and c.get("profession")
                           not in _NONWORKING_PROFESSIONS]
            if _candidates:
                from .stress import rank_candidates
                _candidates = rank_candidates(_candidates)
            if _candidates:
                _chosen = _candidates[0]
                _name = _chosen.get("name") or f"#{_chosen['id']}"
                _urgent = (_eat_crit or _drink_crit
                           or _crop_standing
                           or any(d.priority == 2 for d in out))
                out.append(Decision(
                    2 if _urgent else 5,
                    "needs" if _urgent else "expansion",
                    f"enable PLANT on {_name}",
                    f"farm planting work is on the table "
                    f"(edible food {_eat_txt}, drink "
                    f"{_drink_txt}) and only {len(_holders)} "
                    f"citizen(s) hold PLANT (want {_want}) — "
                    f"{_name} lacks it; a set crop with no "
                    f"planter never plants",
                    "labor_toggle",
                    {"unit": _chosen["id"], "labor": "PLANT",
                     "on": True},
                    goal_key=f"labor:PLANT:{_chosen['id']}"))
    return out


def _shelter_alert_up(state: dict[str, Any]) -> bool:
    """True when the civilian alert is up on the Shelter
    burrow. Malformed burrows section reads False (unknown
    never holds work)."""
    section = state.get("burrows") if isinstance(state, dict) \
        else None
    if not isinstance(section, dict):
        return False
    burrows = section.get("burrows")
    alerts = section.get("alerts")
    idx = section.get("civ_alert_idx")
    if not isinstance(burrows, list) \
            or not isinstance(alerts, list) or not _is_int(idx):
        return False
    shelter_ids = {b["id"] for b in burrows
                   if isinstance(b, dict)
                   and b.get("name") == SHELTER_BURROW_NAME
                   and _is_int(b.get("id"))}
    active = alerts[idx] if 0 <= idx < len(alerts) else None
    return bool(shelter_ids and isinstance(active, dict)
                and isinstance(active.get("burrows"), list)
                and shelter_ids.intersection(active["burrows"]))


def _route_held_by_alert(state: dict[str, Any],
                         route: Optional[Decision]) -> bool:
    """True when a sealable-shelter route work step must wait
    for stand-down: the civilian alert restricts citizens to
    the Shelter burrow, and the route's dig/build/queue/
    stockpile work sits outside it, so the job is never
    claimed (live scratch 2026-12-13: route dig_room under a
    raised alert failed "not claimed by any miner" while all
    18 citizens stood inside the burrow). Burrow create/
    retarget are instant writes, not jobs — retargeting the
    alerted burrow underground is itself a sealing step, so
    those still fire."""
    return (route is not None
            and route.action in ("dig_to_completion",
                                 "build_furniture",
                                 "build_wall",
                                 "queue_job",
                                 "create_stockpile")
            and _shelter_alert_up(state))


def _threat_decisions(state: dict[str, Any],
                      summary: dict[str, Any],
                      readiness: Optional[dict[str, Any]] = None,
                      threat_sealed_doors: Any = None,
                      dig_site: Optional[dict[str, Any]] = None,
                      net: bool = False) -> list[Decision]:
    """The threat/seal/shelter steps, shared by decide() and
    the safety net (safety-net-threat).

    One source of truth: decide() runs it whole (hold/watch/
    propose logs included, the sealable-shelter route at its
    own 1e position); the safety net runs it with net=True on
    model ticks, where decide() never runs — before this, no
    threat step could fire deterministically on a model tick
    (the daemon siege window only decided more often, and the
    survival-escalation ladder's candidates are food/drink
    only), so burrow/alert/lock/wall waited on the model
    choosing them while hostiles crossed the map. Net mode
    keeps only actionable steps: log rows (watch/propose/
    stand-down note) stay rule-tick work — a log every model
    tick is journal spam — and the pause hold stays out too
    (the daemon journals threat_hold itself and unpauses at
    tick end regardless; a pause row would spend a survival
    slot ahead of the alert/lock). Net mode also carries the
    sealable-shelter route step (decide()'s 1e), so the seal
    keeps building on model ticks. Duplicate creates/locks
    collapse to the first (highest-priority) copy: the siege
    burrow create and the route burrow create name the same
    burrow, and seal_and_wait + the shelter lock can name
    the same door.
    """
    out: list[Decision] = []
    # -- 1. Threats (safety) -------------------------------------------
    # Military assessment (military.py): the tier and the response
    # come from the module, so the planner's threat decisions and
    # the snapshot's Military section agree on the numbers. The
    # seal half of readiness comes from the buildings collect
    # (military.readiness_from_state, threaded by the daemon):
    # a critical unwinnable threat with an unlocked door seals
    # (one lock_door per door, goal_key threat:seal:bldg_<id>),
    # and a clear map re-opens the doors the seal locked
    # (unlock_door, threat:unseal:bldg_<id>). Squads, forge, and
    # stocks still need the phase-2 observation, so muster never
    # fires until it lands. The old inline
    # distance block is gone; _nearest_hostile_distance is still
    # used by the daemon's threat-hold in _planner_tick (it
    # journals "threat_hold" at dist <= 5 and the tick still
    # decides and unpauses at the end — the hold never skips
    # the tail since the 2026-12-02 S1 freeze). Note: the module's _chebyshev counts |dz| in the max,
    # the planner's did not — so a hostile many z-levels away can
    # read "far" (no decision) where the old code said "near"
    # (watch). The critical tier cannot diverge: a critical hold
    # needs dz == 0, where both distances are identical.
    #
    # Malformed units fail LOUDLY in military.py (_require_list /
    # _require_dict / _pos3) and that contract is deliberate for
    # direct callers — but a raise here used to escape decide()
    # and kill the whole tick (Planner.tick() catches it as
    # planner_error with ZERO decisions, survival rules included).
    # So the threat block degrades: a malformed units section
    # skips the threat decisions only, and the rest of the tick
    # still decides. The catch is narrow on purpose — only the
    # (TypeError, ValueError) the validation helpers raise; a
    # KeyError / AttributeError from a real bug still escapes to
    # the planner_error path. The skip is safe, not blind: the
    # daemon's threat-hold reads the same state through
    # _nearest_hostile_distance, which skips malformed entries
    # per element instead of raising, so a truly-near hostile
    # still holds the game paused through decide even on a tick
    # whose threat block skipped; and the snapshot's Military
    # section degrades to "unavailable" on the same raise
    # (assembler._military), so the malformation stays visible
    # to the model instead of reading as "no threat". Only the
    # game-data reads can raise here in practice: readiness
    # is daemon-derived (readiness_from_state) and
    # siege_reported is never passed, so a malformed
    # readiness / flag would be a caller bug — and it, too,
    # degrades to a skipped threat block rather than a dead
    # tick, which is the right trade for a pure function whose
    # caller cannot distinguish the two. select_response cannot
    # raise on its own given an assessment assess_threat just
    # built (its only raises are a non-dict assessment, which
    # assess_threat never returns, and a bad current_alert,
    # which is never passed) — it rides inside the same guard
    # so the pair degrades as one unit. See
    # tests/test_lp21_fix.py::test_malformed_units_never_raise_decide.
    if summary.get("has_units"):
        try:
            assessment = assess_threat(state, readiness=readiness)
            proposal = select_response(assessment)
            # The doors the seal can lock, read from the same
            # state (unlocked_doors is tolerant: a state without
            # a readable buildings list reads as no plannable
            # doors, never a raise — the seal branch below
            # degrades to the logged proposal).
            seal_doors = (
                unlocked_doors(state)
                if proposal["response"] == "seal_and_wait" else [])
        except (TypeError, ValueError):
            proposal = None
            seal_doors = []
        # proposal None -> malformed units: no threat decision
        # this tick; the rules below still decide.
        if proposal is not None:
            response = proposal["response"]
            if response == "hold_paused":
                out.append(Decision(
                    1, "threat",
                    "hold the fort: hostile within 5 tiles of a "
                    "citizen",
                    proposal["reason"],
                    "pause", {"paused": True},
                    goal_key="threat:hold"))
            elif response == "watch":
                out.append(Decision(
                    2, "threat",
                    "watch hostile, keep work away from it",
                    proposal["reason"],
                    "log", {"message": "hostile near, watching"},
                    goal_key="threat:watch"))
            elif response == "seal_and_wait":
                # The seal is real now (lock_door, verified by
                # read-back): one P1 lock per unlocked door, each
                # with its own goal key so a failed lock backs
                # off only that door. With no plannable door
                # (none unlocked, or the buildings section
                # unreadable) the proposal is logged for the
                # model, never auto-executed — the old behaviour.
                if seal_doors:
                    for _door in seal_doors:
                        _bid = _door["id"]
                        out.append(Decision(
                            1, "threat",
                            "lock the doors against the invasion",
                            proposal["reason"],
                            "lock_door", {"building_id": _bid},
                            goal_key=f"threat:seal:bldg_{_bid}"))
                else:
                    text = _proposal_text(proposal)
                    out.append(Decision(
                        1, "threat",
                        "seal the entrance and wait (proposal, "
                        "needs approval)",
                        text,
                        "log", {"message": text},
                        goal_key="threat:propose"))
            elif response == "muster_at_choke":
                # No harness action musters yet (MILITARY.md
                # phases 5/8/9): the proposal is logged for the model
                # to decide on, never auto-executed. commits_to_fight
                # is True only for muster — the model must approve it.
                text = _proposal_text(proposal)
                out.append(Decision(
                    1, "threat",
                    "muster at the choke point (proposal, needs "
                    "approval)",
                    text,
                    "log", {"message": text},
                    goal_key="threat:propose"))
            elif response == "stand_down":
                out.append(Decision(
                    3, "threat",
                    "stand down: no hostiles remain",
                    proposal["reason"],
                    "log", {"message": proposal["reason"]},
                    goal_key="threat:stand_down"))
            # "none" -> no decision.
            #
            # Stand-down, seal half: when the map is clear of
            # hostiles, re-open the doors the seal locked. Only
            # doors the threat response itself locked (the
            # Planner's sealed set, maintained from lock/unlock
            # outcomes) and that still read locked — a door the
            # model locked for its own reasons is never silently
            # re-opened, and a door already unlocked needs no
            # action. The hostile-count gate matters: "none" also
            # covers a far-tier threat, and the seal stays shut
            # while any hostile is on the map.
            if (not assessment["hostiles"]
                    and threat_sealed_doors):
                _still_locked = {
                    _d["id"]
                    for _d in locked_doors(state)}
                for _bid in sorted(threat_sealed_doors
                                   & _still_locked):
                    out.append(Decision(
                        3, "threat",
                        "re-open the doors: threat clear",
                        "No hostiles remain; lift the seal the "
                        "invasion response locked.",
                        "unlock_door", {"building_id": _bid},
                        goal_key=f"threat:unseal:bldg_{_bid}"))
            # Shelter half (siege defense, 2026-12-12): the
            # distance tiers read a map-edge siege as "far" and
            # proposed nothing while citizens kept gathering
            # outside; the model improvised a burrow 14k ticks
            # and 8 deaths later. The deterministic rule raises
            # the civilian alert on siege-scale hostiles at any
            # distance and lowers it when the map clears.
            out.extend(_shelter_decisions(state, assessment))
    if net:
        # Sealable-shelter route (decide() 1e): one P2 threat
        # step per tick building the seal before any siege.
        # The no-pick gate is stone_dig.dig_gate's, the same
        # read decide() threads in; a malformed gate read
        # abstains from the route, never the siege steps.
        try:
            from .stone_dig import dig_gate as _dig_gate_fn
            _no_pick = _dig_gate_fn(summary, dig_site)["no_pick"]
            _route = _sealable_shelter_decision(
                state, summary, dig_site, _no_pick)
        except Exception:  # noqa: BLE001 - route stays out
            _route = None
        if _route is not None \
                and not _route_held_by_alert(state, _route):
            out.append(_route)
        out = [d for d in out if d.action not in ("log", "pause")]
    seen: set[tuple[str, str]] = set()
    deduped: list[Decision] = []
    for d in out:
        if d.action == "create_burrow" and isinstance(
                d.kwargs, dict):
            key = ("create_burrow",
                   str(d.kwargs.get("burrow_name")))
        else:
            key = (d.action,
                   json.dumps(d.kwargs, sort_keys=True,
                              default=str))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(d)
    return deduped


def _survival_labor_decisions(s: dict[str, Any],
                              trends: dict[str, Any],
                              exclude: frozenset = frozenset(),
                              all_wants: bool = False
                              ) -> list[Decision]:
    """Rule 1b (survival hands), shared decide()/safety-net.

    decide() takes the first unmet want only (one toggle per
    tick, the LP-3 discipline); the safety net passes
    all_wants=True and exclude={"PLANT"} (the farm rule owns
    the PLANT toggle in the net) so every unmet survival labor
    is proposed on the model tick and the survival budget +
    deferred aging sequence their execution — one-per-tick
    derivation meant COOK waited behind HERBALIST/PLANT/
    BREWER for three extra planner ticks while the queued
    meal sat unworked. Distinct dwarves per labor in
    all_wants mode (_picked): stacking every labor on the
    best-ranked dwarf recreates the Mestthos single point of
    failure rule 1b exists to break.
    """
    out: list[Decision] = []
    _picked: set[int] = set()
    _drink = s["drink"]
    _eat_now = s["eat_now"]
    _drink_crit = _drink is not None and _drink <= DRINK_CRITICAL
    _eat_crit = _eat_now is not None and _eat_now <= FOOD_CRITICAL
    _drink_txt = f"{_drink}u" if _drink is not None else "unknown"
    _eat_txt = (f"{_eat_now}u" if _eat_now is not None
                else "unknown")
    _food_days = (trends.get("food") or {}).get("days_left")
    _drink_days = (trends.get("drink") or {}).get("days_left")
    # Warn lines too (safety-net-drink): the warn brew/cook
    # run at P2, but with zero BREWER holders _brew_affordable
    # caps at 0 and no brew row exists at all, and a queued
    # meal with zero COOK holders sits unworked — hands
    # enabled only at critical arrive after the warn chain
    # has already stalled for the whole warn band. Warn is
    # ~one unit per citizen; staffing then is the point of
    # the warn band.
    _citizens = max(s["citizens"], 1)
    _drink_warn = (_drink is not None
                   and _drink <= max(DRINK_WARN, _citizens))
    _eat_warn = (_eat_now is not None
                 and _eat_now <= max(FOOD_WARN, _citizens))
    if s["has_units"] and (_drink_crit
                  or _eat_crit
                  or _drink_warn
                  or _eat_warn
                  or (_food_days is not None and _food_days <= 7)
                  or (_drink_days is not None and _drink_days <= 7)):
        # LP-11: one brewer per Still (capped at 2) — a second
        # Still brews nothing without a second brewer to work it.
        # With 1 Still the want is 1, as before.
        # LP-26 Run B: the HERBALIST want scales with the queued
        # GatherPlants backlog. Two herbalists who also farm, cook
        # and brew work one gather at a time — live 2026-12-02,
        # 220 queued jobs with 8 idle dwarves standing by while
        # the want sat at 2 (met) and the rule stayed silent. A
        # box-deep backlog means more hands, not more designations
        # (the backlog gate below stops the designations). The
        # want falls back to 2 when the queue drains; labors are
        # never stripped, so the extra hands keep the labor.
        _still_count = len(_workshops(s, "Still"))
        _herbalist_want = (HERBALIST_WANT_BACKLOG
                           if _count_jobs(s, "GatherPlants")
                           >= GATHER_HERBALIST_BACKLOG else 2)
        _labor_wants = (("HERBALIST", _herbalist_want, None),
                        ("PLANT", 2, None),
                        ("BREWER", min(2, _still_count), "Still"),
                        ("COOK", 1, "Kitchen"),
                        # Animal routes (2b3): a milk/slaughter
                        # job nobody holds the labor for sits
                        # unclaimed while the fort starves.
                        ("MILK", 1, "Farmers"),
                        ("SHEARER", 1, "Farmers"),
                        ("GELD", 1, "Farmers"),
                        ("BUTCHER", 1, "Butchers"),
                        ("POTASH_MAKING", 1, "Ashery"))
        for _labor, _want, _shop in _labor_wants:
            if _labor in exclude:
                continue
            if _shop is not None and _workshop(s, _shop) is None:
                continue
            # LP-21: an insane holder counts as no holder — he
            # takes no orders, so the want is not met by him.
            _holders = [c for c in s["citizen_list"]
                        if isinstance(c, dict)
                        and isinstance(c.get("labors"), list)
                        and _labor in c["labors"]
                        and _able_holder(c)]
            if len(_holders) >= _want:
                continue
            _candidates = [c for c in s["citizen_list"]
                           if isinstance(c, dict)
                           and isinstance(c.get("id"), int)
                           and not isinstance(c.get("id"), bool)
                           and isinstance(c.get("labors"), list)
                           and _labor not in c["labors"]
                           and c.get("profession") not in _NONWORKING_PROFESSIONS
                           and c["id"] not in _picked]
            if not _candidates:
                continue
            # LP-stress: stress band first — a breaking dwarf
            # reads as idle, so idle-first alone picks him
            # first; category 0 is excluded entirely, and
            # insane citizens are excluded the same way
            # (stress.rank_candidates) — a Raving dwarf at
            # category 2 is no candidate either (VG-49's
            # case), so the ranking can empty the list.
            from .stress import rank_candidates
            _candidates = rank_candidates(_candidates)
            if not _candidates:
                continue
            _chosen = _candidates[0]
            _picked.add(_chosen["id"])
            _name = _chosen.get("name") or f"#{_chosen['id']}"
            out.append(Decision(
                2, "needs",
                f"enable {_labor} on {_name}",
                f"drink {_drink_txt} / edible food {_eat_txt} "
                f"and only {len(_holders)} citizen(s) hold {_labor} "
                f"(want {_want}) — {_name} lacks it",
                "labor_toggle",
                {"unit": _chosen["id"], "labor": _labor, "on": True},
                goal_key=f"labor:{_labor}:{_chosen['id']}"))
            if not all_wants:
                break  # one toggle per tick

    return out


def _miner_labor_decisions(s: dict[str, Any],
                           dig_site: Optional[dict[str, Any]]
                           ) -> list[Decision]:
    """Rule 1c (miner labor), shared decide()/safety-net."""
    out: list[Decision] = []
    _stone_txt = (f"{s['stone']}u"
                  if s["stone"] is not None else "unknown")
    if s["has_units"] and dig_site is not None and not (
            isinstance(s["stone"], int)
            and s["stone"] < STONE_FLOOR):
        # Below STONE_FLOOR the stone-supply rule (2a3) owns the
        # MINE toggle (same want, same goal key) and rides the
        # safety net; 1c covers the at/above-floor dig (shelter
        # route, stairwell) so the two never toggle twice.
        # LP-21: an insane MINE holder counts as no holder —
        # he takes no orders, so the want of two is not met
        # by him.
        _mine_holders = [c for c in s["citizen_list"]
                         if isinstance(c, dict)
                         and isinstance(c.get("labors"), list)
                         and "MINE" in c["labors"]
                         and _able_holder(c)]
        if len(_mine_holders) < 2:
            _candidates = [c for c in s["citizen_list"]
                           if isinstance(c, dict)
                           and isinstance(c.get("id"), int)
                           and not isinstance(c.get("id"), bool)
                           and isinstance(c.get("labors"), list)
                           and "MINE" not in c["labors"]
                           and c.get("profession") not in _NONWORKING_PROFESSIONS]
            if _candidates:
                # LP-stress: same stress-aware ranking as 1b —
                # the ranking can empty the list (category 0
                # and insane excluded), so re-check before
                # choosing.
                from .stress import rank_candidates
                _candidates = rank_candidates(_candidates)
            if _candidates:
                _chosen = _candidates[0]
                _name = _chosen.get("name") or f"#{_chosen['id']}"
                out.append(Decision(
                    2, "needs",
                    f"enable MINE on {_name}",
                    f"a dig is planned (stone {_stone_txt}) and "
                    f"only {len(_mine_holders)} citizen(s) hold "
                    f"MINE (want 2) — {_name} lacks it",
                    "labor_toggle",
                    {"unit": _chosen["id"], "labor": "MINE",
                     "on": True},
                    goal_key=f"labor:MINE:{_chosen['id']}"))

    return out


def _boundary_decisions(s: dict[str, Any],
                        eat_suspended: Any = None,
                        drink_suspended: Any = None,
                        construction_suspended: Any = None
                        ) -> list[Decision]:
    """Rules 1e/1e4 (eat/drink boundary), shared.

    The resume maps are the Planner's (threaded through both
    decide() and the safety net); landed suspend/resume rows
    update them in _finish_action by goal-key prefix, whichever
    path proposed them, so a net suspend resumes exactly like
    a rule-tick one.
    """
    out: list[Decision] = []
    _citizens_present = [c for c in s["citizen_list"]
                         if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_citizens_present) == 1
        and _is_mood_insane(_citizens_present[0]))
    if not _last_dwarf_insane:
        from .survival import eat_boundary_actions
        for _eb in eat_boundary_actions(
                _citizens_present, s["jobs"], s["eat_now"],
                eat_suspended=eat_suspended,
                other_suspended=_merge_suspended_maps(
                    construction_suspended, drink_suspended)):
            out.append(Decision(
                _eb["priority"], _eb["domain"], _eb["decision"],
                _eb["reason"], _eb["action"], _eb["kwargs"],
                goal_key=_eb["goal_key"]))

    # -- 1e4. Survival: drink boundary (hunger-preemption) -------
    # The thirst mirror of 1e: Drink does not preempt mid-job
    # (live scratch 2026-12-12: thirst 26001 -> 26935 across
    # GatherPlants #101, Drink2 only at the boundary), so a
    # thirsty dwarf on one very long suspendable job is freed
    # at thirst >= 30000 with drink in stock, chain links are
    # re-suspended, and all suspended jobs resume once he has
    # drunk (thirst below 5000). The Planner holds the resume
    # map (``drink_suspended``) exactly like the eat map; each
    # boundary rule skips units another rule suspended, so the
    # maps never double-claim one suspension. Gated on
    # not-_last_dwarf_insane like 1e.
    if not _last_dwarf_insane:
        from .survival import drink_boundary_actions
        for _db in drink_boundary_actions(
                _citizens_present, s["jobs"], s["drink"],
                drink_suspended=drink_suspended,
                other_suspended=_merge_suspended_maps(
                    construction_suspended, eat_suspended)):
            out.append(Decision(
                _db["priority"], _db["domain"], _db["decision"],
                _db["reason"], _db["action"], _db["kwargs"],
                goal_key=_db["goal_key"]))

    return out


def _drink_decisions(s: dict[str, Any],
                     gather: Optional[tuple[int, ...]],
                     workshop_sites: Any,
                     claimed: list[Decision]
                     ) -> list[Decision]:
    """Rule 2 (drink chain: critical, warn, second Still),
    shared decide()/safety-net. ``claimed`` is the decisions
    already taken this tick (site discipline for the Still /
    carpenter builds); the returned rows are not yet in it.
    Held logs are returned too — decide() journals them, the
    net filters them (well precedent: no log spam per model
    tick)."""
    out: list[Decision] = []
    has_s = s["has_stocks"]
    has_b = s["has_buildings"]
    has_j = s["has_jobs"]
    drink = s["drink"]
    _drink_crit = drink is not None and drink <= DRINK_CRITICAL
    citizens = max(s["citizens"], 1)
    drink_warn = max(DRINK_WARN, citizens)
    drink_warn_hit = drink is not None and drink <= drink_warn
    stills = _workshops(s, "Still")
    still = stills[0] if stills else None
    _wood_txt = f"{s['wood']}u" if s["wood"] is not None else "unknown"
    _stone_txt = (f"{s['stone']}u"
                  if s["stone"] is not None else "unknown")
    _living = [c for c in s["citizen_list"] if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1 and _is_mood_insane(_living[0]))
    if has_s and has_b and _drink_crit \
            and not _last_dwarf_insane:
        if still is not None:
            brewable = _brewable_plants(s)
            brewed = False
            if has_j and brewable > 0 and s["barrels"] is not None \
                    and s["barrels"] > 0:
                # LP-11: brew per Still — a brew queued at one
                # Still no longer blocks the other(s). One
                # decision per idle Still. VG-47: the count is
                # capped at what the fail-fast will accept
                # (_brew_affordable: plants AND barrels, less
                # copies already held, queued or in flight) — an
                # uncapped x5 per
                # Still against 1 plant fails fast every tick
                # and never lands a brew. The remaining count
                # is shared across the stills, so two idle
                # stills cannot over-ask between them.
                _remaining = _brew_affordable(s)
                for b in stills:
                    if _queued_at(s, b, "CustomReaction") == 0 \
                            and _remaining > 0:
                        _take = min(5, _remaining)
                        out.append(Decision(
                            1, "needs", "brew drink now",
                            f"drink {drink}u (critical <= "
                            f"{DRINK_CRITICAL}) with {_brew_stock_txt(s)} "
                            f"and {s['barrels']} empty "
                            f"barrels; still #{b['id']} idle",
                            "queue_job",
                            {"building_id": b["id"], "job": "brew",
                             "count": _take},
                            goal_key="drink:brew"))
                        _remaining -= _take
                        brewed = True
            if not brewed and brewable == 0 and gather is not None:
                out.append(Decision(
                    1, "needs", "gather plants for brewing",
                    f"drink {drink}u (critical) and no brewable plants "
                    f"in stock — gather surface shrubs",
                    "designate_gather", {"box": list(gather)},
                    goal_key="drink:gather"))
            elif not brewed and _brew_short_on_plants(s) \
                    and gather is not None:
                # Brew-short (2026-12-05): brewable plants are in
                # stock but no further brew can land — the stacks
                # are spent or held by queued brews, so the
                # brew the model keeps asking for fails fast
                # every tick (live S2: "need 9 stacks, have 6").
                # The step is the gather for the actual blocker,
                # at the brew's own priority (1) — the ladder
                # injects this top candidate instead of a brew
                # that cannot land. The LP-26 Run B backlog gate
                # below strips it while the queue is full, so
                # this never designates into a full backlog.
                out.append(Decision(
                    1, "needs",
                    "gather plants for brewing (brew short on plants)",
                    f"drink {drink}u (critical <= "
                    f"{DRINK_CRITICAL}) — brewable plants short: "
                    f"0 brews affordable {_brew_short_why(s)}; "
                    f"gather surface shrubs for more",
                    "designate_gather", {"box": list(gather)},
                    goal_key="drink:gather"))
            elif not brewed and brewable == 0 and gather is None:
                # VG-53: named, not silent — drink is critical,
                # nothing brewable is in stock, and the shrub probe
                # found no box (why the box is None on Udibendok in
                # November is unpinned — no shrubs, no brewable
                # shrubs, or a probe failure — see VG-53 §6), so no
                # gather can run either. A log decision (journaled,
                # never executed, never a slot — the dig-HELD shape)
                # names the block instead of leaving the tick empty
                # while the fort has no drink. The planner never
                # invents a box (LP-4): the fix for a missing box is
                # a daemon-side probe change, not a guess here.
                _held = (f"drink {drink}u (critical <= "
                         f"{DRINK_CRITICAL}), no brewable plants in "
                         f"stock, no gather box — the fort cannot "
                         f"brew until shrubs regrow or migrants "
                         f"arrive")
                out.append(Decision(
                    1, "needs",
                    "no brewable plants and no shrubs to gather",
                    _held, "log", {"message": _held},
                    goal_key="drink:gather:held"))
            elif not brewed and _brew_short_on_plants(s) \
                    and gather is None:
                # Brew-short with no gather box: named, not
                # silent — same VG-53 held shape as the
                # zero-plants case above.
                _held = (f"drink {drink}u (critical <= "
                         f"{DRINK_CRITICAL}), brewable plants in "
                         f"stock but no brew can land (all stacks "
                         f"held by queued brews or spent), and no "
                         f"gather box — the fort cannot brew until "
                         f"shrubs regrow or migrants arrive")
                out.append(Decision(
                    1, "needs",
                    "brew short on plants and no shrubs to gather",
                    _held, "log", {"message": _held},
                    goal_key="drink:gather:held"))
            elif not brewed and s["barrels"] == 0 and brewable > 0:
                # Barrels only matter when there is something to
                # brew; with no brewable plants and no gather box
                # the tick goes to the next-best goal instead.
                # Shared step: tops up to the barrel floor
                # counting queued MakeBarrel jobs (no duplicate
                # x3 every tick behind a slow carpenter).
                out.extend(_barrel_steps(
                    s, list(claimed) + out, workshop_sites, 1,
                    f"drink {drink}u (critical), brewable plants "
                    f"available"))
        else:
            # No verified workshop site, no build: the site is
            # the first free one (LP-26 stress fix — see above).
            _site = _first_free_site(workshop_sites,
                                         list(claimed) + out)
            if _site is not None:
                out.append(Decision(
                    1, "needs", "build a still (drink critical)",
                    f"drink {drink}u (critical <= {DRINK_CRITICAL}) "
                    f"and no still exists — wood {_wood_txt}, "
                    f"stone {_stone_txt}",
                    "build_workshop",
                    {"kind": "still", "pos": list(_site)},
                    goal_key="drink:still"))
    elif has_s and has_b and drink_warn_hit \
            and not _last_dwarf_insane:
        # Brew-warn-priority (live scratch 2026-12-12): warn is
        # ~one drink per citizen (max(DRINK_WARN, citizens)),
        # not a top-up — the old shape brewed at P3 on the
        # non-survival budget (deferred behind aged production,
        # the food-buffer-rot cook shape) and had NO step at
        # all for the chain's other links: 0 empty barrels, 0
        # brewable plants, or no Still at warn emitted no drink
        # decision, so the fort rode warn down to critical
        # before barrels/plants/still were addressed (scratch
        # tick 1: drink 18u, 0 empty barrels, 9 brewable stacks
        # — no brew, no barrel step; the second-Still build
        # executed instead). Warn now runs the whole chain at
        # P2 (survival budget) in PARALLEL, mirroring warn
        # cook/gather: brew what can land, gather when plants
        # are the binding constraint, top barrels up to the
        # floor while brewing, build the Still when missing.
        _brewable_warn = _brewable_plants(s)
        if has_j and still is not None and _brewable_warn > 0 \
                and s["barrels"] is not None and s["barrels"] > 0:
            # LP-11: per-Still — top up every idle Still.
            # VG-47: capped at _brew_affordable (see rule 2
            # above) — a hard x3 against 1 brewable plant
            # fails fast every tick and never lands a brew.
            # The remaining count is shared across the stills.
            _remaining = _brew_affordable(s)
            for b in stills:
                if _queued_at(s, b, "CustomReaction") == 0 \
                        and _remaining > 0:
                    _take = min(3, _remaining)
                    out.append(Decision(
                        2, "needs", "brew drink (stock low)",
                        f"drink {drink}u (warn <= {drink_warn}) — top up "
                        f"at still #{b['id']}",
                        "queue_job",
                        {"building_id": b["id"], "job": "brew",
                         "count": _take},
                        goal_key="drink:brew"))
                    _remaining -= _take
        # Plants binding: brew-short (stacks spent/held) or no
        # brewable plants at all gathers now, before critical —
        # in parallel with any brew/barrel step, not instead of
        # it. The K4 buffer gather (2b1) dedups against this
        # one on the same box (decide()'s sort-then-dedup keeps
        # the first copy), so no double designation goes out.
        if gather is not None and (_brewable_warn == 0
                                   or _brew_short_on_plants(s)):
            if _brewable_warn == 0:
                _gather_why = ("no brewable plants in stock — "
                               "gather surface shrubs")
                _gather_decision = "gather plants for brewing"
            else:
                _gather_why = ("brewable plants short: 0 brews "
                               f"affordable {_brew_short_why(s)}; "
                               "gather surface shrubs for more")
                _gather_decision = ("gather plants for brewing "
                                    "(brew short on plants)")
            out.append(Decision(
                2, "needs", _gather_decision,
                f"drink {drink}u (warn <= {drink_warn}) — "
                f"{_gather_why}",
                "designate_gather", {"box": list(gather)},
                goal_key="drink:gather"))
        # Barrels binding or about to bind: top empty barrels
        # up to the floor in parallel with the brew, so the
        # next batch is not gated on carpenter throughput.
        # Only when there is something to brew (plants in stock
        # or a gather just designated for them).
        if _brewable_warn > 0 or gather is not None:
            out.extend(_barrel_steps(
                s, list(claimed) + out, workshop_sites, 2,
                f"drink {drink}u (warn <= {drink_warn})"))
        # No Still at warn builds one now (P2), not at critical.
        if still is None:
            _site = _first_free_site(workshop_sites,
                                         list(claimed) + out)
            if _site is not None:
                out.append(Decision(
                    2, "needs", "build a still (drink low)",
                    f"drink {drink}u (warn <= {drink_warn}) "
                    f"and no still exists — wood {_wood_txt}, "
                    f"stone {_stone_txt}",
                    "build_workshop",
                    {"kind": "still", "pos": list(_site)},
                    goal_key="drink:still"))
    # LP-11: brew scale — one Still brews ~2.5 drink/day against
    # ~3/day at 13 citizens, so a single Still cannot hold the
    # line even when the chain works. With exactly one Still and
    # drink at or below the warn line, build a second at the
    # first free workshop site (LP-26 stress fix: the relief
    # builds run first and may already hold workshop_sites[0]).
    # At most one Still-build decision per tick: this branch
    # (exactly one Still) and the no-Still branch above (zero
    # Stills) are mutually exclusive.
    if has_s and has_b and len(stills) == 1 and drink_warn_hit \
            and workshop_sites and not _last_dwarf_insane:
        _second_still_site = _first_free_site(workshop_sites,
                                              list(claimed) + out)
        if _second_still_site is not None:
            out.append(Decision(
                2, "needs", "build a second still (brew scale)",
                f"drink {drink}u (warn <= {drink_warn}) with only "
                f"one still (#{stills[0]['id']}) — build a second "
                f"still at {list(_second_still_site)} to double "
                f"brew throughput",
                "build_workshop",
                {"kind": "still",
                 "pos": list(_second_still_site)},
                goal_key="drink:still2"))

    return out


def _food_decisions(s: dict[str, Any],
                    gather: Optional[tuple[int, ...]],
                    manager: Optional[bool] = None
                    ) -> list[Decision]:
    """Rule 2b (food chain: critical cook-or-gather, warn
    cook+gather in parallel), shared decide()/safety-net.
    Held logs returned; the net filters them."""
    out: list[Decision] = []
    has_s = s["has_stocks"]
    has_b = s["has_buildings"]
    has_j = s["has_jobs"]
    eat_now = s["eat_now"]
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    citizens = max(s["citizens"], 1)
    food_warn = max(FOOD_WARN, citizens)
    eat_warn_hit = eat_now is not None and eat_now <= food_warn
    kitchen = _workshop(s, "Kitchen")
    _living = [c for c in s["citizen_list"] if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1 and _is_mood_insane(_living[0]))
    if has_s and has_b and _eat_crit \
            and not _last_dwarf_insane:
        _cookable = _cook_affordable(s)
        _meal_queued = _meal_in_flight(s)
        if has_j and kitchen is not None \
                and not _meal_queued and _cookable > 0 \
                and manager is not False:
            # Manager-order cook (live 2026-12-04); with no
            # manager appointed the order would sit unvalidated
            # — the appoint decision (rule 3) is the surfaced
            # prerequisite, and the gather branch below feeds
            # the fort raw meanwhile.
            out.append(_cook_decision(
                1, "cook a meal (food critical)",
                f"edible food {eat_now}u (critical <= {FOOD_CRITICAL}); kitchen "
                f"#{kitchen['id']} idle",
                min(4, _cookable), "food:cook"))
        elif gather is not None and not _meal_queued \
                and (kitchen is None or _cookable == 0
                     or manager is False):
            out.append(Decision(
                2, "needs", "gather plants for food",
                f"edible food {eat_now}u (critical) with "
                f"{s['food_stacks']} food stacks — nothing to "
                f"cook, gather surface shrubs for raw food now",
                "designate_gather", {"box": list(gather)},
                goal_key="food:gather"))
        elif kitchen is not None and not _meal_queued \
                and _cookable == 0 and gather is None:
            _held = (f"edible food {eat_now}u (critical <= "
                     f"{FOOD_CRITICAL}), {s['food_stacks']} food "
                     f"stacks, kitchen #{kitchen['id']} idle, no "
                     f"gather box — the fort cannot feed itself "
                     f"until shrubs regrow or migrants arrive")
            out.append(Decision(
                1, "needs",
                "no food to cook and no shrubs to gather",
                _held, "log", {"message": _held},
                goal_key="food:gather:held"))
        elif kitchen is not None and not _meal_queued \
                and _cookable > 0 and gather is None \
                and manager is False:
            # The cook would fire but there is no manager to
            # work the order and nothing to gather: hold with
            # the reason named, instead of a doomed cook.
            _held = (f"edible food {eat_now}u (critical <= "
                     f"{FOOD_CRITICAL}), {s['food_stacks']} food "
                     f"stacks, kitchen #{kitchen['id']} idle — "
                     f"cook held: no manager appointed")
            out.append(Decision(
                1, "needs",
                "cook held (no manager appointed)",
                _held, "log", {"message": _held},
                goal_key="food:cook:held"))
    elif has_s and has_b and eat_warn_hit \
            and not _last_dwarf_insane:
        _cookable = _cook_affordable(s)
        _meal_queued = _meal_in_flight(s)
        # Food-buffer-rot (live scratch 2026-12-12): warn is
        # ~one meal per citizen (max(FOOD_WARN, citizens)), not
        # a top-up — at P3 the cook was deferred behind aged
        # production on 4 of 5 ticks while eat-now sat at
        # 13-15 for 17 citizens. Warn cook/gather are survival
        # (P2), and they run in PARALLEL: cook-or-gather
        # exclusivity meant a meal in flight silenced supply,
        # and gathered plants now have a food stockpile to land
        # in instead of rotting where they fell. The LP-26
        # backlog gate still caps gather designations.
        if has_j and kitchen is not None \
                and not _meal_queued and _cookable > 0 \
                and manager is not False:
            out.append(_cook_decision(
                2, "cook a meal (food low)",
                f"edible food {eat_now}u (warn <= {food_warn}) — top up",
                min(4, _cookable), "food:cook"))
        # Gather even with a meal in flight (live scratch
        # 2026-12-12: eat-now 8, cook x4 queued, gather silent
        # for two ticks while the order worked through).
        if gather is not None:
            out.append(Decision(
                2, "needs", "gather plants for food (food low)",
                f"edible food {eat_now}u (warn <= {food_warn}) "
                f"with {s['food_stacks']} food stacks — gather "
                f"surface shrubs to rebuild the buffer",
                "designate_gather", {"box": list(gather)},
                goal_key="food:gather"))

    return out


def _gather_gate_open(s: dict[str, Any]) -> bool:
    """The decide() gather gates (VG-35 + LP-26 backlog cap)
    as one predicate for the safety net's gathers: no new
    designate_gather into a full GatherPlants backlog, and
    none while a workshop construction is pending on a
    one-sane-dwarf fort (the construction job must win the
    next boundary). decide() strips gathers from its whole
    list with the same two checks at its tail; the net has
    no tail strip, so it asks here before emitting."""
    if _count_jobs(s, "GatherPlants") >= GATHER_BACKLOG_CAP:
        return False
    _present = [c for c in s["citizen_list"]
                if isinstance(c, dict)]
    _sane = [c for c in _present if not _is_mood_insane(c)]
    if len(_sane) == 1 and not (
            len(_present) == 1 and _is_mood_insane(_present[0])):
        from .survival import pending_workshop_constructions
        if pending_workshop_constructions(
                _present, s["jobs"], s["buildings"]):
            return False
    return True


def _model_suppresses_survival(claimed: list[Decision],
                               net_d: Decision) -> bool:
    """True when a decision already taken this tick (the
    model's, or an earlier net row) already does the net
    row's job, so the net copy would double-fire: same
    goal_key; a model brew/cook/gather for the brew/cook/
    gather rows — level, trend and death variants alike
    (RR3-5 remainder: counts and boxes differ, the job is
    the same, and an earlier net level row suppresses the
    trend/death copy the same way); a labor enable for the
    same labor; a suspend/resume of the same job; a Still
    build for the Still rows; a model make_barrel for the
    barrel rows (model-only: the split per-shop barrel
    copies must not suppress each other). The merge's
    identical-action dedup is the backstop,
    not the mechanism — a model brew x1 and a net brew x3 at
    one Still are different kwargs and both would queue."""
    for d in claimed:
        if d.goal_key == net_d.goal_key:
            return True
        kw = d.kwargs if isinstance(d.kwargs, dict) else {}
        if net_d.goal_key in ("drink:brew", "drink:brew:trend",
                              "drink:brew:death") and \
                d.action == "queue_job" and kw.get("job") == "brew":
            return True
        if net_d.goal_key in ("food:cook", "food:cook:trend",
                              "food:cook:death") and (
                (d.action == "manager_order_create"
                 and kw.get("job_type") == "PrepareMeal")
                or (d.action == "queue_job"
                    and kw.get("job") == "cook")):
            return True
        if net_d.action == "designate_gather" and \
                d.action == "designate_gather":
            return True
        if net_d.action == "labor_toggle" and \
                d.action == "labor_toggle" and \
                kw.get("labor") == net_d.kwargs.get("labor") and \
                kw.get("on") is True:
            return True
        if net_d.action in ("suspend_job", "resume_job") and \
                d.action == net_d.action and \
                kw.get("job_id") == net_d.kwargs.get("job_id"):
            return True
        if net_d.goal_key in ("drink:still", "drink:still2",
                              "drink:still:death") and \
                d.action == "build_workshop" and \
                kw.get("kind") == "still":
            return True
        if isinstance(net_d.goal_key, str) and \
                net_d.goal_key.startswith("drink:barrels") and \
                d.fallback_reason != SAFETY_NET_REASON and \
                ((d.action == "queue_job"
                  and kw.get("job") == "make_barrel")
                 or (isinstance(d.goal_key, str)
                     and d.goal_key.startswith(
                         "drink:barrels"))):
            return True
    return False


def _trend_decisions(s: dict[str, Any],
                     trends: Optional[dict[str, Any]],
                     gather: Optional[tuple[int, ...]],
                     workshop_sites: Any,
                     claimed: list[Decision],
                     manager: Optional[bool] = None
                     ) -> list[Decision]:
    """Rule 2b2 (trend survival) + the trend-warn barrel
    top-up, shared decide()/safety-net (RR3-5 remainder).
    ``claimed`` is the decisions already taken this tick
    (site discipline for the barrel step's carpenter build);
    the returned rows are not yet in it. Identical rows in
    both paths; the net filters held logs (none here) and
    gates gathers like decide()'s tail strip."""
    from .survival import parse_trends
    _trends = parse_trends(trends)
    _living = [c for c in s["citizen_list"]
               if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1 and _is_mood_insane(_living[0]))
    citizens = max(s["citizens"], 1)
    drink_warn = max(DRINK_WARN, citizens)
    drink = s["drink"]
    drink_warn_hit = drink is not None and drink <= drink_warn
    _drink_crit = drink is not None and drink <= DRINK_CRITICAL
    _drink_txt = f"{drink}u" if drink is not None else "unknown"
    _drink_days = (_trends.get("drink") or {}).get("days_left")
    stills = _workshops(s, "Still")
    kitchen = _workshop(s, "Kitchen")
    has_s = s["has_stocks"]
    has_b = s["has_buildings"]
    out: list[Decision] = []
    # -- 2b2. Survival: trends (LP-13) ----------------------------------
    # Fires on DAYS LEFT, not levels: food 26u with 11 days left
    # fires a gather here while every level rule stays silent. The
    # module returns job+count only for queue_job (it does not know
    # which Still/Kitchen is idle) and {"gather": True} as a marker
    # for designate_gather — both are filled here, mirroring the
    # level rules. A decision with no building to run it is
    # skipped, never emitted blind.
    from .survival import trend_survival_actions
    # VG-14: no trend food/drink actions when the last dwarf is
    # insane (1d2 above) — a gather queued on days-left is the
    # same waste as a level-rule gather.
    _trend_actions = [] if _last_dwarf_insane else \
        trend_survival_actions(
            s, _trends,
            {"kitchen": kitchen is not None,
             "stills": len(stills),
             "brewable": _brewable_plants(s),
             "brewable_stacks": s.get("brewable_stacks"),
             "brews_affordable": _brew_affordable(s),
             "barrels": s["barrels"],
             "gather": gather is not None,
             "workshop_sites": len(workshop_sites)})
    for _td in _trend_actions:
        _kwargs = dict(_td["kwargs"])
        _action = _td["action"]
        if _td["action"] == "queue_job":
            if _td["kwargs"].get("job") == "brew":
                _idle = [b for b in stills
                         if _queued_at(s, b, "CustomReaction") == 0]
                if not _idle:
                    continue
                _kwargs["building_id"] = _idle[0]["id"]
                # VG-47: the trend rule asks x3/x5 against
                # whatever stock exists — cap at what the
                # fail-fast will accept, else the decision fails
                # fast every tick and never lands a brew (live:
                # 1 plant, ask x3). No affordable brews means
                # the trend decision does not go out at all.
                _take = min(_kwargs.get("count", 1),
                            _brew_affordable(s))
                if _take < 1:
                    continue
                _kwargs["count"] = _take
            elif _td["kwargs"].get("job") == "cook":
                # Manager-order cook (live 2026-12-04): the
                # trend dict asks for a queue_job cook, which
                # produces nothing — rewrite it to a PrepareMeal
                # order, capped at what the fort can cook (the
                # brew shape above), and held when no manager
                # is appointed (rule 3 appoints one).
                if kitchen is None or _meal_in_flight(s) \
                        or manager is False:
                    continue
                _take = min(_kwargs.get("count", 1),
                            _cook_affordable(s))
                if _take < 1:
                    continue
                _action = "manager_order_create"
                _kwargs = {"job_type": "PrepareMeal",
                           "amount": _take}
            else:
                continue
        elif _td["action"] == "designate_gather":
            if gather is None:
                continue
            _kwargs = {"box": list(gather)}
        else:
            continue
        out.append(Decision(_td["priority"], _td["domain"],
                                  _td["decision"], _td["reason"],
                                  _action, _kwargs,
                                  goal_key=_td["goal_key"]))

    # Trend-warn barrel top-up (brew-warn-priority): drink
    # falling through the trend warn line with barrels below
    # the floor gets the barrel step at P2 even while the level
    # is still above warn — otherwise the trend brew the rule
    # above queues has no barrel to land in and the chain waits
    # for the level warn. Level warn/critical already ran the
    # step in rule 2; the goal-key dedup keeps one copy.
    from .survival import DRINK_DAYS_WARN as _DRINK_DAYS_WARN
    if (has_s and has_b and not _last_dwarf_insane
            and not drink_warn_hit and not _drink_crit
            and _drink_days is not None
            and _drink_days <= _DRINK_DAYS_WARN
            and _brewable_plants(s) > 0):
        out.extend(_barrel_steps(
                s, claimed + out, workshop_sites, 2,
            f"drink {_drink_txt}, {_drink_days:.1f} days left "
            f"(trend warn <= {_DRINK_DAYS_WARN:g})"))
    return out


def _death_decisions(s: dict[str, Any],
                     death_needs: dict[str, Any],
                     now_abs: Optional[int],
                     gather: Optional[tuple[int, ...]],
                     workshop_sites: Any,
                     prior: list[Decision],
                     manager: Optional[bool] = None
                     ) -> list[Decision]:
    """Rule 2d (death-diagnosis responses), shared
    decide()/safety-net (RR3-5 remainder). ``prior`` is the
    decisions already taken this tick that a death may
    escalate in place (re-keyed to :death at priority 1,
    credit preserved): decide() passes its whole list, the
    net passes only its own rows — a model row is never
    re-keyed, family suppression covers that copy instead.
    Held logs are returned too; the net filters them."""
    _living = [c for c in s["citizen_list"]
               if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1 and _is_mood_insane(_living[0]))
    has_s = s["has_stocks"]
    has_b = s["has_buildings"]
    drink = s["drink"]
    _drink_txt = f"{drink}u" if drink is not None else "unknown"
    eat_now = s["eat_now"]
    _eat_txt = (f"{eat_now}u" if eat_now is not None
                else "unknown")
    stills = _workshops(s, "Still")
    still = stills[0] if stills else None
    kitchen = _workshop(s, "Kitchen")
    out: list[Decision] = []
    # -- 2d. Survival: death diagnoses (R3-P2-2) ---------------------
    # The planner was blind to why dwarves die: the Store
    # carries diagnosed deaths (death_backfill / refutation)
    # and the diary reports them, but nothing that decides what
    # the fort does next read them. A recent thirst death means
    # the drink chain failed while a dwarf was dying of it — so
    # the brew/gather response runs at priority 1 even when the
    # stock level alone would not fire a rule (drink above warn,
    # or a warn-level brew sitting at priority 3). Same for a
    # hunger death -> cook/gather. Only the diagnosed need-deaths
    # count (recentdeath_needs): wounds, exhaustion, unknown
    # causes — and insanity deaths, which are not supply failures
    # — have no brew/cook response and stay silent here;
    # refuted deaths and deaths from other forts/years never
    # reach this section. Follow-ups, not built here: wounds
    # deaths -> a hospital/military response, exhaustion ->
    # beds. Gated like rules 2/2b on a living citizen and not
    # _last_dwarf_insane. One corrective per need per tick: a
    # level rule's brew/gather/cook/still already on the table
    # is re-keyed to its :death goal_key at priority 1 (so the
    # journal shows the death was the reason) instead of a
    # duplicate going out, and the fresh path fires only when
    # no response exists yet.
    def _death_escalate(_keys: frozenset,
                        _clause: str) -> bool:
        """Re-key + reprioritise an already-emitted survival
        decision for a death cause, or False when none exists."""
        _hit = False
        for _i, _d in enumerate(prior):
            if _d.goal_key in _keys:
                _hit = True
                prior[_i] = Decision(
                    1, _d.domain, _d.decision,
                    f"{_d.reason} ({_clause})",
                    _d.action, _d.kwargs,
                    goal_key=_d.goal_key + ":death",
                    decider=_d.decider,
                    fallback_reason=_d.fallback_reason)
        return _hit

    def _death_days_ago(_latest: Optional[int]) -> int:
        if _latest is None or now_abs is None:
            return 0
        return max(0, (now_abs - _latest) // TICKS_PER_DAY)

    if has_s and has_b and s["citizens"] > 0 \
            and not _last_dwarf_insane:
        if death_needs["thirst"]:
            _n = death_needs["thirst"]
            _days = _death_days_ago(death_needs["thirst_tick"])
            _thirst_clause = (
                f"{_n} dwarf{'s' if _n != 1 else ''} died of "
                f"thirst {_days} in-game day"
                f"{'s' if _days != 1 else ''} ago")
            if not _death_escalate(
                    frozenset({"drink:brew", "drink:gather",
                               "drink:still", "drink:barrels"}),
                    _thirst_clause):
                _brew_in_flight = any(
                    _queued_at(s, b, "CustomReaction") > 0
                    for b in stills)
                if _brew_in_flight:
                    # A brew is already on its way; the death
                    # response is in flight, not missing.
                    pass
                elif still is not None \
                        and _brew_affordable(s) > 0:
                    _remaining = _brew_affordable(s)
                    for b in stills:
                        if _queued_at(s, b, "CustomReaction") == 0 \
                                and _remaining > 0:
                            _take = min(5, _remaining)
                            out.append(Decision(
                                1, "needs",
                                "brew drink now (a dwarf died of "
                                "thirst)",
                                f"drink {_drink_txt} — "
                                f"{_thirst_clause}; still "
                                f"#{b['id']} idle",
                                "queue_job",
                                {"building_id": b["id"],
                                 "job": "brew", "count": _take},
                                goal_key="drink:brew:death"))
                            _remaining -= _take
                elif still is None:
                    _site = _first_free_site(workshop_sites, prior + out)
                    if _site is not None:
                        out.append(Decision(
                            1, "needs",
                            "build a still (a dwarf died of thirst)",
                            f"drink {_drink_txt} — {_thirst_clause} "
                            f"and no still exists",
                            "build_workshop",
                            {"kind": "still",
                             "pos": list(_site)},
                            goal_key="drink:still:death"))
                elif _brewable_plants(s) == 0 and gather is not None:
                    out.append(Decision(
                        1, "needs",
                        "gather plants for brewing (a dwarf died "
                        "of thirst)",
                        f"drink {_drink_txt} — {_thirst_clause} "
                        f"and no brewable plants in stock",
                        "designate_gather", {"box": list(gather)},
                        goal_key="drink:gather:death"))
                elif _brew_short_on_plants(s) and gather is not None:
                    # Brew-short (2026-12-05): same step as the
                    # zero-plants branch above — a recent thirst
                    # death with plants in stock but no brew able
                    # to land still needs the gather, not a held
                    # "no brew path" note.
                    out.append(Decision(
                        1, "needs",
                        "gather plants for brewing (a dwarf died "
                        "of thirst)",
                        f"drink {_drink_txt} — {_thirst_clause} "
                        f"and no brew can land for lack of brewable "
                        f"plants {_brew_short_why(s)}; "
                        f"gather surface shrubs for more",
                        "designate_gather", {"box": list(gather)},
                        goal_key="drink:gather:death"))
                elif (s["barrels"] or 0) == 0 \
                        and _brewable_plants(s) > 0 \
                        and (_death_barrels := _barrel_steps(
                            s, prior + out, workshop_sites, 1,
                            f"drink {_drink_txt} — "
                            f"{_thirst_clause}",
                            goal_key="drink:barrels:death")):
                    # Barrels are the binding constraint after a
                    # thirst death: make them at P1 instead of
                    # only logging the block (brew-warn-priority;
                    # the old branch named "cannot brew until
                    # barrels are made" and made none).
                    out.extend(_death_barrels)
                else:
                    if _brewable_plants(s) == 0:
                        _block = ("no brewable plants in stock "
                                  "and no gather box — the fort "
                                  "cannot brew until shrubs regrow "
                                  "or migrants arrive")
                    elif (s["barrels"] or 0) == 0:
                        _block = ("brewable plants in stock but 0 "
                                  "empty barrels — the fort cannot "
                                  "brew until barrels are made")
                    else:
                        _block = "no brew path available"
                    _held = (f"drink {_drink_txt} — "
                             f"{_thirst_clause}, but {_block}")
                    out.append(Decision(
                        1, "needs",
                        "thirst death with no brew path",
                        _held, "log", {"message": _held},
                        goal_key="drink:death:held"))
        if death_needs["hunger"]:
            _n = death_needs["hunger"]
            _days = _death_days_ago(death_needs["hunger_tick"])
            _hunger_clause = (
                f"{_n} dwarf{'s' if _n != 1 else ''} died of "
                f"hunger {_days} in-game day"
                f"{'s' if _days != 1 else ''} ago")
            if not _death_escalate(
                    frozenset({"food:cook", "food:gather"}),
                    _hunger_clause):
                _cookable = _cook_affordable(s)
                _meal_queued = _meal_in_flight(s)
                if kitchen is not None and not _meal_queued \
                        and _cookable > 0 and manager is not False:
                    # Manager-order cook (live 2026-12-04);
                    # held when no manager is appointed — the
                    # appoint decision (rule 3) is the surfaced
                    # prerequisite.
                    out.append(_cook_decision(
                        1, "cook a meal (a dwarf died of hunger)",
                        f"edible food {_eat_txt} — "
                        f"{_hunger_clause}; kitchen "
                        f"#{kitchen['id']} idle",
                        min(2, _cookable), "food:cook:death"))
                elif gather is not None and not _meal_queued \
                        and (kitchen is None or _cookable == 0):
                    out.append(Decision(
                        1, "needs",
                        "gather plants for food (a dwarf died of "
                        "hunger)",
                        f"edible food {_eat_txt} — "
                        f"{_hunger_clause} with "
                        f"{s['food_stacks']} food stacks — nothing "
                        f"to cook, gather surface shrubs for raw "
                        f"food now",
                        "designate_gather", {"box": list(gather)},
                        goal_key="food:gather:death"))
                elif not _meal_queued:
                    if kitchen is None and gather is None:
                        _block = ("no kitchen and no gather box — "
                                  "the fort cannot feed itself "
                                  "until a kitchen is built, shrubs "
                                  "regrow, or migrants arrive")
                    elif kitchen is not None and _cookable == 0:
                        _block = (f"kitchen #{kitchen['id']} idle "
                                  f"with nothing to cook and no "
                                  f"gather box — the fort cannot "
                                  f"feed itself until shrubs regrow "
                                  f"or migrants arrive")
                    else:
                        _block = "no food path available"
                    _held = (f"edible food {_eat_txt} — "
                             f"{_hunger_clause}, but {_block}")
                    out.append(Decision(
                        1, "needs",
                        "hunger death with no food path",
                        _held, "log", {"message": _held},
                        goal_key="food:death:held"))
    return out


def _distress_decisions(s: dict[str, Any],
                        distress_sig: Optional[tuple] = None,
                        distress_tick: Optional[int] = None
                        ) -> list[Decision]:
    """Rule 2c (distress log), shared decide()/safety-net
    (RR3-5 remainder). The one held log that rides the net:
    it is already rate-limited (set change or once per
    in-game day, Planner-held signature), so a model tick
    journals it exactly like a rule tick and tick()'s
    signature update reads it back off the merged list."""
    out: list[Decision] = []
    # -- 2c. Distress (starving/thirsty/wounded) ------------------------
    # LP-13: rate-limited — the ungated rule logged every tick
    # (the last ~12 ticks were all distress logs, zero production).
    # Fires on a set change or once per in-game day; the Planner
    # keeps the last signature + tick (tick() updates them after
    # decide() returns, since decide() is pure).
    from .survival import distress_drink_clause, should_log_distress
    distressed = _distressed(s)
    if distressed and should_log_distress(
            distressed, distress_sig, distress_tick, s["tick"]):
        names = ", ".join(
            f"{d['name']} ({'/'.join(d['kinds'])})" for d in distressed)
        # M8 (error surfacing): the same reconciliation as the
        # Attention distress item (survival_attention_items) —
        # the log decision is the journalled copy of that item,
        # so it carries the same clause (thirsty + drink in
        # stock is transient, thirsty + drink 0 means brew).
        # s["drink"] is the summary's drink count.
        _clause = distress_drink_clause(distressed, s["drink"])
        _reason = (f"{len(distressed)} citizen(s) past a "
                   f"distress line: {names} — check drink/food "
                   f"stocks first (the usual cause)")
        if _clause:
            _reason += f". {_clause}"
        out.append(Decision(
            1, "needs", "a dwarf is in distress", _reason,
            "log", {"message": f"distress: {names}"},
            goal_key="needs:distress"))
    return out


def _hospital_decisions(hospital_step: Any,
                        hospital_zone_site: Any = None,
                        blocked: Any = frozenset()
                        ) -> list[Decision]:
    """Rule 2e (hospital step), shared decide()/safety-net
    (RR3-5 remainder). The step is validated, never trusted
    (see the block comment); held logs are returned too and
    the net filters them, so a model tick never journals a
    held hospital note per tick."""
    if not isinstance(blocked, (set, frozenset)):
        blocked = frozenset()
    out: list[Decision] = []
    # -- 2e. Hospital (R2-11) -------------------------------------------
    # The daemon threads the one next hospital step
    # (survival.hospital_next_step over hospital.hospital_summary):
    # zone first, then staffing, then supplies. Surgery is never
    # auto-queued upstream — the step never carries it. The step
    # is validated here, never trusted: a malformed step is
    # dropped silently (decide() is pure, it cannot journal),
    # a create_zone step without a verified site and a
    # labor_toggle step without a unit + on degrade to a held log
    # naming the missing piece, never a blind build or a toggle
    # on nobody. A blocked goal_key is dropped like any other
    # rule's, so a failed zone build backs off instead of
    # re-firing every tick.
    if isinstance(hospital_step, dict):
        _h = hospital_step
        _h_priority = _h.get("priority")
        _h_domain = _h.get("domain")
        _h_decision = _h.get("decision")
        _h_reason = _h.get("reason")
        _h_action = _h.get("action")
        _h_kwargs = _h.get("kwargs")
        _h_goal = _h.get("goal_key")
        _h_valid = (
            type(_h_priority) is int
            and isinstance(_h_domain, str) and _h_domain
            and isinstance(_h_decision, str) and _h_decision
            and isinstance(_h_reason, str) and _h_reason
            and isinstance(_h_action, str) and _h_action
            and isinstance(_h_kwargs, dict)
            and isinstance(_h_goal, str) and _h_goal)
        if _h_valid and _h_goal not in blocked:
            if _h_action == "create_zone":
                # A site is (x, y, z) for a 5x5 zone, or
                # (x, y, z, width, height) — the daemon's
                # underground search falls back to 3x3 when no
                # 5x5 fits the dug rooms. Width/height are
                # validated against create_zone's 1..31 bounds.
                _site = hospital_zone_site
                _w, _h = 5, 5
                _site_ok = (isinstance(_site, tuple)
                            and all(type(v) is int for v in _site)
                            and (len(_site) == 3
                                 or (len(_site) == 5
                                     and 1 <= _site[3] <= 31
                                     and 1 <= _site[4] <= 31)))
                if _site_ok:
                    if len(_site) == 5:
                        _w, _h = _site[3], _site[4]
                    out.append(Decision(
                        _h_priority, _h_domain, _h_decision,
                        _h_reason, "create_zone",
                        {"zone_type": "hospital",
                         "pos": list(_site[:3]),
                         "width": _w, "height": _h},
                        goal_key=_h_goal))
                else:
                    _held = (f"{_h_reason} — but no verified "
                             f"zone site is available, so the zone "
                             f"is held, not built blind")
                    out.append(Decision(
                        _h_priority, _h_domain,
                        "hospital zone held: no verified site",
                        _held, "log", {"message": _held},
                        goal_key=_h_goal + ":held"))
            elif _h_action == "labor_toggle":
                _unit = _h_kwargs.get("unit")
                _labor = _h_kwargs.get("labor")
                _on = _h_kwargs.get("on")
                if ((type(_unit) is int or
                     (isinstance(_unit, str) and _unit))
                        and isinstance(_labor, str) and _labor
                        and _on is True):
                    out.append(Decision(
                        _h_priority, _h_domain, _h_decision,
                        _h_reason, "labor_toggle",
                        {"unit": _unit, "labor": _labor,
                         "on": True},
                        goal_key=_h_goal))
                else:
                    _held = (f"{_h_reason} — but no dwarf could "
                             f"be resolved for the labor, so the "
                             f"staffing step is held")
                    out.append(Decision(
                        _h_priority, _h_domain,
                        "hospital staffing held: no dwarf resolved",
                        _held, "log", {"message": _held},
                        goal_key=_h_goal + ":held"))
            elif _h_action == "build_furniture":
                _kind = _h_kwargs.get("kind")
                _pos = _h_kwargs.get("pos")
                if (_kind in ("Bed", "Table", "Chest")
                        and isinstance(_pos, (list, tuple))
                        and len(_pos) == 3
                        and all(type(v) is int for v in _pos)):
                    out.append(Decision(
                        _h_priority, _h_domain, _h_decision,
                        _h_reason, "build_furniture",
                        {"kind": _kind,
                         "pos": tuple(_pos)},
                        goal_key=_h_goal))
                else:
                    _held = (f"{_h_reason} — but no free tile "
                             f"inside the hospital zone could "
                             f"be resolved, so furnishing is "
                             f"held")
                    out.append(Decision(
                        _h_priority, _h_domain,
                        "hospital furniture held: no zone tile",
                        _held, "log", {"message": _held},
                        goal_key=_h_goal + ":held"))
            elif _h_action == "log":
                out.append(Decision(
                    _h_priority, _h_domain, _h_decision,
                    _h_reason, "log", dict(_h_kwargs),
                    goal_key=_h_goal))
            # Any other action is dropped: the hospital step's
            # contract is create_zone / build_furniture /
            # labor_toggle / log, and an unknown action must
            # never reach the executor.
    return out


def _site_needs_irrigation(sites: Any) -> bool:
    """True when the derived underground farm rect is stone
    that must be muddied before a plot can build on it.

    The daemon carries the rect's farm summary
    (underground_farm_farm: soil_tiles/stone_tiles/mud_tiles
    from probe_site.lua; mud is material spatter, read live).
    Dry stone (stone_tiles > mud_tiles) means build_farm_plot
    would be cancelled by the game — irrigate first (soil
    tiles in a mixed rect are skipped by the action). Once
    every stone tile is muddy this returns False and the
    build proposal follows. Absent/malformed summary =
    unknown: False, the pre-existing build proposal stands.
    """
    if not isinstance(sites, dict):
        return False
    farm = sites.get("underground_farm_farm")
    if not isinstance(farm, dict):
        return False
    stone = farm.get("stone_tiles")
    mud = farm.get("mud_tiles")
    if not isinstance(stone, int) or isinstance(stone, bool):
        return False
    if not isinstance(mud, int) or isinstance(mud, bool):
        mud = 0
    return stone > mud


def _effective_ghost_name(s: dict[str, Any],
                          ghost_name: Any) -> Optional[str]:
    """The ghost name for the slab route: the daemon's
    cached name, or — when called without it — the first
    named ghost in the state's structural ghosts list
    (units.ghosts, VG-14 collect). One definition, so
    decide() rule 1d2/4a and the safety net never
    disagree about whether a ghost is known."""
    if isinstance(ghost_name, str) and ghost_name:
        return ghost_name
    for _g in s["ghosts"]:
        if isinstance(_g, dict) and isinstance(_g.get("name"),
                                               str) \
                and _g["name"]:
            return _g["name"]
    return None


def _last_dwarf_insane_decisions(
        s: dict[str, Any], ghost_name: Any,
        workshop_sites: Any, engraved_slabs: Any,
        slab_site: Any, dig_plan: Any, dig_ready: Any,
        dig_hold_reason: Any, no_pick: Any) -> list[Decision]:
    """Rule 1d2 (last dwarf insane), shared decide()/net.

    The diagnosis log is the row: on model ticks it
    journals exactly like rule ticks (the distress
    precedent — the net filters held logs, but this log
    IS the family, and a fort dying unjournaled while the
    model answers empty is the gap RR3-5 names). The slab
    step itself stays rule 4a's; this names whether that
    route exists. Malformed slab inputs degrade inside
    next_slab_step / the isinstance reads below.
    """
    out: list[Decision] = []
    # -- 1d2. Survival: last dwarf insane (VG-14, LP-23) ---------
    # The fort with exactly one living citizen, and he is insane:
    # gathering food cannot save a dwarf who will not eat (live:
    # Logem cancels Eat: "Went insane"), and no brew/cook/gather
    # stands for a recovery that cannot come — the only levers
    # are memorial slabs for the battering ghosts (the LP-13 slab
    # chain, rule 4a below) and, failing that, accepting the fort
    # is lost. This branch REPLACES rule 1d for this state and
    # gates rules 2/2b/2b2 below: no survival rule queues food
    # or drink for a dwarf who will not eat or drink, and no
    # survival rule ever fires on ghost counts — the citizen
    # list is living-only since the VG-14 collect (VG-15: the
    # dead-not-risen are partitioned out the same way). A fort with
    # two or more living citizens, or one sane citizen, never
    # reaches this branch: rule 1d still covers them. (VG-14
    # supersedes LP-21's "stands for the next migrant wave"
    # rationale for this one state: the live 07-03 replay
    # proved the gather jobs complete as the fort dies, useless
    # to an insane dwarf, and no migrant wave came.)
    _living = [c for c in s["citizen_list"]
               if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1 and _is_mood_insane(_living[0]))
    if _last_dwarf_insane:
        from .slab import count_jobs as _count_slab_jobs
        from .slab import next_slab_step as _slab_step_fn
        _slab_step = _slab_step_fn(
            s, ghost_name, s["jobs"], s["items_by_type"],
            workshop_sites, engraved_slabs=engraved_slabs,
            place_site=slab_site,
            dig_plan=dig_plan, dig_ready=dig_ready)
        _last_name = _living[0].get("name") or "the last dwarf"
        _mood = _living[0].get("mood_name")
        _mood_txt = (f"{_mood} — insane"
                     if isinstance(_mood, str) and _mood != "none"
                     else "insane")
        _ghost_n = len(s["ghosts"])
        if _slab_step is not None:
            _slab_txt = (f"the slab route is the lever: "
                         f"{_slab_step['decision']} "
                         f"({_slab_step['reason']}) — rule 4a queues "
                         f"it this tick")
        elif (_count_slab_jobs(s["jobs"], "ConstructSlab") > 0
                or _count_slab_jobs(s["jobs"], "EngraveSlab") > 0):
            _slab_txt = ("a slab is already being made/engraved — "
                         "the route is in progress, not blocked")
        else:
            if not ghost_name:
                _no_slab = "no ghost is known by name"
            elif s["stone"] is not None and s["stone"] < 1:
                # Stone 0 (ghost-slab-chain-stone-zero): the slab
                # route is not "no mason's workshop" — the workshop
                # cannot be built without stone either, and the
                # unblock is the dig, so name the dig and the gate
                # holding it (a passing gate never reaches this
                # branch: the step above is the dig, or the held
                # diagnosis, and the text names it instead).
                _hold = dig_hold_reason or (
                    "no pick in play" if no_pick else
                    "no stone-bearing dig site could be named")
                _no_slab = (f"stone {s['stone']}u — no slab can "
                            f"be made until the fort digs down "
                            f"for stone ({_hold})")
            elif not workshop_sites:
                _no_slab = ("no verified workshop site for a "
                            "mason's workshop")
            elif engraved_slabs > 0 and slab_site is None:
                _no_slab = ("an engraved slab is in stock but no "
                            "verified site to place the memorial")
            else:
                _no_slab = "the slab route is blocked"
            _slab_txt = (f"no slab route: {_no_slab} — the fort "
                         f"is lost; it falls when {_last_name} dies")
        out.append(Decision(
            1, "needs", "last dwarf insane (no food will save him)",
            f"only 1 living citizen left: {_last_name} is "
            f"{_mood_txt}, he will not eat or drink (cancels Eat: "
            f"Went insane). {_ghost_n} ghost(s) haunt the fort; "
            f"{_slab_txt}. No gather/brew/cook is queued: food "
            f"cannot save a dwarf who will not eat.",
            "log", {"message": (
                f"last dwarf insane: {_last_name} ({_mood_txt}); "
                f"{_ghost_n} ghost(s); {_slab_txt}")},
            goal_key="survival:last-dwarf-insane"))
    return out


def _break_guard_decisions(
        s: dict[str, Any], events: Any
        ) -> tuple[Optional[str], list[Decision]]:
    """Rule 1e0 (imminent-break guard), shared.

    Returns (guard_reason, rows): decide() boosts relief/
    slab on the reason; the net already computed the same
    reason for its relief boost but never journaled the
    guard log — now both paths emit it. The log is the
    family (distress precedent), not a held log.
    """
    out: list[Decision] = []
    # -- 1e0. LP-26 imminent-break guard ---------------------------
    # A category-0 citizen plus a fresh trigger event (a
    # cancellation, a tantrum-risk edge, a ghost battering him —
    # stress_guard.break_imminent) means the breakdown is
    # starting this tick: the relief (1f/1g) and slab (4a) steps
    # are boosted to priority 1 below, so they take the 2-action
    # budget ahead of brew/gather. The guard logs here (priority
    # 1, so it executes first and the journal shows WHY the
    # tick's posture changed) and stays silent otherwise — it
    # does not trip on the level alone (a dwarf can sit at
    # category 0 for years) and never trips once the dwarf is
    # already insane (1d2 owns that state; the relief/slab
    # rules are gated on it too).
    _living = [c for c in s["citizen_list"]
               if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1
        and _is_mood_insane(_living[0]))
    _guard_reason: Optional[str] = None
    if not _last_dwarf_insane:
        from .stress_guard import break_imminent as _break_fn
        _guard_reason = _break_fn(s["citizen_list"], events,
                                  s["tick"])
    if _guard_reason is not None:
        out.append(Decision(
            1, "needs", "breaking imminent — relief/slab first",
            f"{_guard_reason} — the relief and slab steps run "
            f"first this tick, ahead of brew/gather",
            "log", {"message": _guard_reason},
            goal_key="needs:break-guard"))
    return _guard_reason, out


def _no_able_worker_decisions(
        s: dict[str, Any], gather: Any, manager: Any,
        prior: list[Decision]) -> list[Decision]:
    """Rule 1d (no able worker), shared decide()/net.

    ``prior`` is the decisions already taken this tick
    (decide()'s list; the net's claimed model+net rows):
    the no-survival-action-yet check reads it exactly as
    decide() read its own list. On model ticks the
    cook/brew/gather now rides the net at P1 instead of
    waiting for the escalation ladder — a fort with no
    able worker has no later, better tick. The held log
    (nothing to queue) journals like distress: it is the
    diagnosis, once per tick the state holds, exactly as
    rule ticks journal it.
    """
    out: list[Decision] = []
    has_s = s["has_stocks"]
    has_u = s["has_units"]
    has_j = s["has_jobs"]
    _citizens_present = [c for c in s["citizen_list"]
                         if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_citizens_present) == 1
        and _is_mood_insane(_citizens_present[0]))
    _drink = s["drink"]
    _drink_crit = _drink is not None and _drink <= DRINK_CRITICAL
    eat_now = s["eat_now"]
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    _drink_txt = f"{_drink}u" if _drink is not None else "unknown"
    _eat_txt = (f"{eat_now}u" if eat_now is not None else "unknown")
    stills = _workshops(s, "Still")
    still = stills[0] if stills else None
    kitchen = _workshop(s, "Kitchen")
    # -- 1d. Survival: no able worker (LP-21) -----------------------
    # The fort with no able worker is already in extremis: every
    # citizen is stress category <= 1 or mood-insane, so the labor
    # rules (1b/1c) find no candidate, the stress protocol holds
    # the dig, and the level/trend rules below fire only when
    # their stock lines are crossed. But stocks only fall from
    # here — there is no later tick at which the planner can act
    # from a better position — so the gather/brew/cook goes out
    # NOW, while the designation/job can still be placed: it
    # stands for any recovery or lucid interval, and for the next
    # migrant wave. This rule NEVER digs and NEVER toggles a labor
    # (the stress hold is correctly scoped — H4 in the LP-21
    # diagnosis — and this rule does not fight it): only
    # designate_gather / queue_job. It runs before rules 2/2b/2b2
    # so its brew/cook are live, not pre-empted by them (the
    # level rules would emit the same actions on the same keys,
    # and the sort-then-dedup would keep the first copy either
    # way); the no-survival-action-yet check is belt-and-braces
    # for a future rule move, since no survival decision can exist
    # this early in the tick. A fort with nobody left at all stays
    # silent — decide() must still return [] for a genuinely dead
    # fort — and an unknown stocks section abstains, as everywhere
    # else. VG-14: skipped when the last dwarf is insane (1d2
    # above replaces it — food cannot save a dwarf who will not
    # eat).
    if (has_s and has_u and _citizens_present
            and not _able_workers(_citizens_present)
            and not _last_dwarf_insane
            and not any(d.goal_key in _SURVIVAL_GOAL_KEYS
                        for d in prior)):
        _names = ", ".join(
            (c.get("name") or f"#{c.get('id')}")
            for c in _citizens_present[:3])
        if len(_citizens_present) > 3:
            _names += f" (+{len(_citizens_present) - 3} more)"
        _why = (f"no citizen able to work ({_names} — stress "
                f"category <= 1 or mood-insane); drink {_drink_txt}, "
                f"edible food {_eat_txt}")
        _idle_stills = [b for b in stills
                        if _queued_at(s, b, "CustomReaction") == 0]
        # VG-53: the cook stands for a recovery, but with no food
        # stacks it can never run even after one — so the cook
        # gates on _cook_affordable and falls through to the
        # gather branch below when there is nothing to cook with.
        _cookable = _cook_affordable(s)
        if (has_j and kitchen is not None
                and _eat_crit
                and not _meal_in_flight(s)
                and _cookable > 0
                and manager is not False):
            # Manager-order cook: a direct queue_job cook
            # produces nothing (live 2026-12-04), and with no
            # manager appointed the order would sit unvalidated
            # — the appoint decision (rule 3) is the surfaced
            # prerequisite instead of a doomed cook every tick.
            out.append(_cook_decision(
                1, "cook a meal (no able worker)",
                f"{_why} — order the meal now, it stands for any "
                f"recovery or the next migrant",
                min(4, _cookable), "food:cook"))
        elif (has_j and still is not None
                and _drink_crit
                and _brewable_plants(s) > 0
                and s["barrels"] is not None and s["barrels"] > 0
                and _brew_affordable(s) > 0
                and _idle_stills):
            out.append(Decision(
                1, "needs", "brew drink now (no able worker)",
                f"{_why} — brew at still #{_idle_stills[0]['id']} "
                f"now, it stands for any recovery or the next "
                f"migrant",
                "queue_job",
                {"building_id": _idle_stills[0]["id"], "job": "brew",
                 "count": min(5, _brew_affordable(s))},
                goal_key="drink:brew"))
        elif gather is not None:
            if (_drink_crit
                    and _brewable_plants(s) == 0
                    and eat_now is not None
                    and eat_now > FOOD_CRITICAL
                    and kitchen is not None):
                out.append(Decision(
                    1, "needs",
                    "gather plants for brewing (no able worker)",
                    f"{_why} — no brewable plants in stock, gather "
                    f"surface shrubs now",
                    "designate_gather", {"box": list(gather)},
                    goal_key="drink:gather"))
            else:
                out.append(Decision(
                    1, "needs",
                    "gather plants for food (no able worker)",
                    f"{_why} — gather surface shrubs for raw food "
                    f"now",
                    "designate_gather", {"box": list(gather)},
                    goal_key="food:gather"))
        else:
            out.append(Decision(
                1, "needs", "no able worker and nothing to queue",
                f"{_why} — no kitchen, no idle still with brewable "
                f"plants and barrels, no gather box; the fort "
                f"cannot feed itself until a worker recovers or "
                f"migrants arrive",
                "log", {"message": _why},
                goal_key="needs:no-able-worker"))
    return out


def _construction_boundary_decisions(
        s: dict[str, Any], construction_suspended: Any = None,
        eat_suspended: Any = None,
        drink_suspended: Any = None) -> list[Decision]:
    """Rule 1e2 (construction boundary), shared.

    The resume map is the Planner's, threaded through
    both paths; landed suspend/resume rows update it in
    _finish_action by goal-key prefix, whichever path
    proposed them (the boundary precedent), so a net
    suspend resumes exactly like a rule-tick one.
    """
    out: list[Decision] = []
    _citizens_present = [c for c in s["citizen_list"]
                         if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_citizens_present) == 1
        and _is_mood_insane(_citizens_present[0]))
    # -- 1e2. Construction boundary (VG-34) -------------------------
    # The same starvation shape as 1e, generalized beyond hunger:
    # DF jobs do not preempt, so a dwarf chained on long
    # walk-carry-drop jobs never hits the idle boundary at which
    # the game would assign him a pending ConstructBuilding job.
    # Live (2026-11-30): workshop #22 placed with the CARPENTER
    # labor held sat unbuilt ~16,000 ticks while Logem stayed on
    # PickupEquipment — the job persisted, the material and site
    # were fine, the labor was held; he simply never went idle.
    # This rule suspends the current suspendable job of any sane
    # citizen ABLE to take the pending construction (priority 2,
    # needs domain — below the eat suspend at 1, so hunger still
    # wins the tick, above the relief steps at 4, so the workshop
    # gets built before the craft is queued) while a workshop
    # construction is pending and no able sane citizen is idle,
    # and resumes it (priority 2) once no workshop construction
    # is pending. VG-55 scoped: no MATERIAL labor gates
    # ConstructBuilding uptake (a labor-less dwarf built
    # workshops #21-#24 live on Udibendok), so for the unmapped
    # kinds the rule suspends whoever is on the long job and
    # abstains whenever any dwarf is idle — but a workshop's OWN
    # labor does gate its build (clothier needs CLOTHESMAKER,
    # forge needs a forge labor), so for those kinds "able" is
    # the own-labor holder and the rule suspends the holder's
    # job only: non-holders are never suspended for a mapped
    # construction, and an idle non-holder does not count as an
    # idle boundary. VG-35: the resume map is
    # unit ->
    # SET of job ids, because the dwarf can take a NEW long job
    # at the boundary the first suspend creates (live 2026-11-30:
    # PickupEquipment #5830 suspended, #5846 taken instead of the
    # construction) — the rule re-suspends each new job (one
    # suspension per boundary, draining the competing pool) and
    # resumes ALL of them when the construction clears, so no
    # suspended job is ever lost. The Planner holds the map
    # (``construction_suspended``) exactly like the eat map
    # in 1e — decide() cannot tell our suspension from the
    # game's from state alone, so without the map there is no
    # resume decision. The two maps are separate because the
    # resume triggers differ (construction cleared vs. fed); a
    # same-tick double suspend of one job dedups to the eat copy
    # (same action + kwargs, higher priority — the sort-then-dedup
    # at the end of decide()), so the maps never double-claim one
    # suspension, and each rule skips units the other suspended.
    # Gated on not-_last_dwarf_insane like 1e/1f: an insane dwarf
    # will not construct. Does not touch rank_candidates, the dig
    # gate, or rules 1b/1c.
    if not _last_dwarf_insane:
        from .survival import construction_boundary_actions
        for _cb in construction_boundary_actions(
                _citizens_present, s["jobs"], s["buildings"],
                construction_suspended=construction_suspended,
                eat_suspended=_merge_suspended_maps(
                    eat_suspended, drink_suspended)):
            out.append(Decision(
                _cb["priority"], _cb["domain"], _cb["decision"],
                _cb["reason"], _cb["action"], _cb["kwargs"],
                goal_key=_cb["goal_key"]))
    return out


def _suspended_construction_decisions(
        s: dict[str, Any],
        logged_suspended_constructions: Any = None,
        suspended_reachable: Any = None) -> list[Decision]:
    """Rule 1e3 (game-suspended construction), shared.

    The blocked log journals on model ticks too: tick()
    records it into the logged set off the merged list
    whichever path proposed it (the distress shape), so
    it fires once per suspension, not once per tick.
    The resume fires only on the reachability probe's
    verdict, threaded through both paths.
    """
    out: list[Decision] = []
    _citizens_present = [c for c in s["citizen_list"]
                         if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_citizens_present) == 1
        and _is_mood_insane(_citizens_present[0]))
    # -- 1e3. Game-suspended construction (VG-35b) ------------------
    # Rule 1e2 is blind to a construction the GAME suspended:
    # pending_workshop_constructions skips suspended jobs, so
    # while #5953 was suspended (attempt 3, tick 246975) the
    # rule, the resume map and the gather gate all stayed silent
    # and the planner kept designating gather. This rule speaks
    # for it, one decision per suspended construction job. A
    # blocked decision (action "log": journaled, never executed,
    # never an action slot) names the job, its building, its
    # position and the cause, once per suspension — the loop is
    # never silent about the block again. A resume fires only
    # for a job in ``suspended_reachable`` (the reachability
    # probe's verdict that a path exists again — the diagnoser's
    # cause clearing; resuming without a path changes nothing,
    # so unknown state never resumes). The daemon passes
    # ``suspended_reachable`` from its per-tick probe_site
    # wiring (``Daemon._suspended_construction_reachable``),
    # so the live loop resumes once a path exists again; a tick
    # with no probe verdict logs the block, and the resume stays
    # available as a model decision via the diagnoser's
    # suggestion. Gated on not-_last_dwarf_insane like
    # 1e/1e2. Does not touch the gather gate: a suspended
    # construction cannot be taken at any boundary, so gather
    # jobs do not compete with it, and gating gather behind a
    # suspension only an outside actor can clear would starve
    # the fort in the rule-only loop — the gate re-engages the
    # tick the flag clears (pending non-empty again).
    if not _last_dwarf_insane:
        from .survival import suspended_construction_actions
        for _sc in suspended_construction_actions(
                _citizens_present, s["jobs"], s["buildings"],
                already_logged=logged_suspended_constructions,
                reachable=suspended_reachable):
            out.append(Decision(
                _sc["priority"], _sc["domain"], _sc["decision"],
                _sc["reason"], _sc["action"], _sc["kwargs"],
                goal_key=_sc["goal_key"]))
    return out



def _animal_route_decisions(s: dict[str, Any], animals: Any,
                            sites: Any, workshop_sites: Any,
                            claimed: list[Decision],
                            last_dwarf_insane: bool
                            ) -> list[Decision]:
    """Rule 2b3 (animal routes), shared decide()/net
    (RR3-5 remainder3). Held logs are filtered by the net;
    decide() journals them whole."""
    out: list[Decision] = []
    eat_now = s["eat_now"]
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    _food_warn = max(FOOD_WARN, max(s["citizens"], 1))
    eat_warn_hit = eat_now is not None and eat_now <= _food_warn
    _eat_txt = (f"{eat_now}u" if eat_now is not None else "unknown")
    # -- 2b3. Survival: animal routes (animal-planner) -----------------
    # Pasture / milk / slaughter (animal_planner.animal_decisions):
    # a starving fort uses its livestock instead of repeating
    # gather/cook while yak/sheep stand unused. Gated like rules
    # 2/2b on the last-dwarf-insane read; the module validates
    # the animals payload itself (None/malformed is silence).
    if s["has_buildings"] and not last_dwarf_insane and animals is not None:
        from .animal_planner import animal_decisions as _animal_dec
        _claimed = {tuple(d.kwargs["pos"]) for d in claimed
                    if d.action in ("build_workshop",
                                    "create_zone")
                    and isinstance(d.kwargs.get("pos"),
                                   (list, tuple))
                    and len(d.kwargs["pos"]) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in d.kwargs["pos"])}
        for _ad in _animal_dec(
                s, animals, sites, workshop_sites, _claimed,
                _eat_crit, eat_warn_hit, _eat_txt):
            out.append(Decision(
                _ad["priority"], _ad["domain"], _ad["decision"],
                _ad["reason"], _ad["action"], _ad["kwargs"],
                goal_key=_ad["goal_key"]))

    return out


def _fertilizer_route_decisions(s: dict[str, Any],
                                workshop_sites: Any,
                                claimed: list[Decision],
                                last_dwarf_insane: bool,
                                manager: Any = None
                                ) -> list[Decision]:
    """Rule 2b3b (fertilizer), shared decide()/net."""
    out: list[Decision] = []
    eat_now = s["eat_now"]
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    _food_warn = max(FOOD_WARN, max(s["citizens"], 1))
    eat_warn_hit = eat_now is not None and eat_now <= _food_warn
    _eat_txt = (f"{eat_now}u" if eat_now is not None else "unknown")
    # -- 2b3b. Fertilizer (R2-21 remainder) ---------------------------
    # Potash for cropped unfertilized plots
    # (animal_planner.fertilizer_decisions); summary-based, so
    # it fires with no animals too.
    if s["has_buildings"] and not last_dwarf_insane:
        from .animal_planner import fertilizer_decisions as _fert_dec
        _claimed = {tuple(d.kwargs["pos"]) for d in claimed
                    if d.action in ("build_workshop",
                                    "create_zone",
                                    "build_furniture")
                    and isinstance(d.kwargs.get("pos"),
                                   (list, tuple))
                    and len(d.kwargs["pos"]) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in d.kwargs["pos"])}
        for _fd2 in _fert_dec(
                s, workshop_sites, _claimed,
                _eat_crit, eat_warn_hit, _eat_txt,
                manager=manager):
            out.append(Decision(
                _fd2["priority"], _fd2["domain"],
                _fd2["decision"], _fd2["reason"],
                _fd2["action"], _fd2["kwargs"],
                goal_key=_fd2["goal_key"]))

    return out


def _fishing_route_decisions(s: dict[str, Any], fishing: Any,
                             workshop_sites: Any,
                             claimed: list[Decision],
                             last_dwarf_insane: bool
                             ) -> list[Decision]:
    """Rule 2b4 (fishing route), shared decide()/net."""
    out: list[Decision] = []
    eat_now = s["eat_now"]
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    _food_warn = max(FOOD_WARN, max(s["citizens"], 1))
    eat_warn_hit = eat_now is not None and eat_now <= _food_warn
    _eat_txt = (f"{eat_now}u" if eat_now is not None else "unknown")
    # -- 2b4. Survival: fishing route (fishery-route) ------------------
    # Fishery build / FISH + CLEAN_FISH labors / prepare raw fish
    # (fishing.fish_decisions): the next missing link of the chain,
    # only when the probe says the water actually holds fish for
    # its kind — the embark pools hold none ("nothing to catch in
    # the central swamps", live 2026-12-12), so there the rule
    # names the missing population at critical instead of sending
    # a fisher to stand at a fishless pool. Gated like 2b3; a
    # missing/malformed payload is silence, except raw fish in
    # stock still gets cleaned (that step needs no water).
    if s["has_buildings"] and not last_dwarf_insane:
        from .fishing import fish_decisions as _fish_dec
        _claimed = {tuple(d.kwargs["pos"]) for d in claimed
                    if d.action in ("build_workshop",
                                    "create_zone")
                    and isinstance(d.kwargs.get("pos"),
                                   (list, tuple))
                    and len(d.kwargs["pos"]) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in d.kwargs["pos"])}
        for _fd in _fish_dec(
                s, fishing, workshop_sites, _claimed,
                _eat_crit, eat_warn_hit, _eat_txt):
            out.append(Decision(
                _fd["priority"], _fd["domain"], _fd["decision"],
                _fd["reason"], _fd["action"], _fd["kwargs"],
                goal_key=_fd["goal_key"]))

    return out


def _kitchen_exclusion_decisions(s: dict[str, Any],
                                 gather: Any,
                                 last_dwarf_insane: bool
                                 ) -> list[Decision]:
    """Rule 2b1 (kitchen exclusions K1/K2/K-seed/K3/K4),
    shared decide()/net (RR3-5 remainder3)."""
    out: list[Decision] = []
    eat_now = s["eat_now"]
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    _food_warn = max(FOOD_WARN, max(s["citizens"], 1))
    _eat_txt = (f"{eat_now}u" if eat_now is not None else "unknown")
    food_warn = _food_warn
    drink = s["drink"]
    drink_warn = max(DRINK_WARN, max(s["citizens"], 1))
    drink_warn_hit = drink is not None and drink <= drink_warn
    _drink_crit = drink is not None and drink <= DRINK_CRITICAL
    _stills = _workshops(s, "Still")
    still = _stills[0] if _stills else None
    kitchen = _workshop(s, "Kitchen")
    # -- 2b1. Survival: kitchen exclusions (VG-52) ---------------------
    # The loop's kitchen lever: forbid cooking a brewable plant to
    # protect the brew stock, forbid brewing a plant to protect the
    # food stock, clear a ban once its emergency has passed, and
    # keep the brewable buffer off zero. Policy, survival-first:
    #   * Drink protection outranks meal protection when both are
    #     critical — the brew-forbid (K2) never fires while drink
    #     is critical, and the cook-forbid (K1) fires unless the
    #     brewables ARE the last food (see the guard below).
    #   * Never forbid cooking the last food when dwarves are
    #     starving: K1 fires only when the edible pile WITHOUT the
    #     brewables is still above critical — the plants are
    #     protected only while other food exists.
    #   * The raw-eating caveat: exclusions forbid COOKING and
    #     BREWING, never raw eating. A hungry dwarf still eats a
    #     brewable plant raw, so the lever alone cannot hold the
    #     buffer — K4 gathers more plants while the buffer is thin,
    #     and the farm crop rule (below) grows the staple. Without
    #     the supply half, K1 only slows the drain.
    # Gated on not-_last_dwarf_insane like rules 2/2b: no kitchen
    # lever helps a dwarf who will not eat or drink. And on a
    # living citizen at all: a genuinely dead fort (0 citizens)
    # decides nothing (LP-21), so the kitchen rules stay silent
    # there even when the stocks say drink/food are critical.
    if (s["has_stocks"] and s["has_buildings"]
                and s["citizens"] > 0
            and not last_dwarf_insane):
        _brewable_units = _brewable_plant_units(s)
        _brewable_total = sum(_brewable_units.values())
        _excluded = _kitchen_excluded(s)
        # K1 — protect the brew stock: drink at/below warn, brewables
        # in stock, a Kitchen that could cook them, and other food
        # above critical (see the guard above). With no Kitchen
        # nothing can cook the plants, so there is nothing to
        # protect — the exclusion would spend a slot for no effect.
        # Priority 2 at critical and warn alike (brew-warn-
        # priority: the warn chain runs on the survival budget;
        # a P3 forbid deferred behind aged production while the
        # cook ate the brew stock).
        if (drink_warn_hit and _brewable_total > 0
                and kitchen is not None
                and eat_now is not None
                and eat_now - _brewable_total > FOOD_CRITICAL):
            _k1_priority = 2
            for _plant in sorted(_brewable_units):
                if (_plant, "cook") in _excluded:
                    continue
                out.append(Decision(
                    _k1_priority, "needs",
                    f"forbid cooking {_plant} (protect the brew stock)",
                    f"drink {drink}u (warn <= {drink_warn}) with "
                    f"{_brewable_units[_plant]}u {_plant} in stock; "
                    f"cooking would eat the brew stock (other food "
                    f"{eat_now - _brewable_total}u stays above "
                    f"critical)",
                    "set_kitchen_exclusion",
                    {"plant": _plant, "exc_type": "cook",
                     "enable": True},
                    goal_key=f"kitchen:cook:{_plant}"))
        # K2 — protect the food stock: food critical, drink NOT
        # critical (drink outranks meal when both are critical —
        # brewing is the drink supply), and a Still that could brew
        # the plants away. With no Still nothing can brew them, so
        # there is nothing to protect. Forbid brewing each brewable
        # species in stock so the cooks can use it.
        if (_eat_crit and drink is not None
                and drink > DRINK_CRITICAL
                and still is not None):
            # Only species that ARE food: banning the brew of an
            # inedible brewable (RYE, QUINOA, millets) protects
            # no food and only kills the drink supply (live
            # Zokunthob 1051-11, decisions 560-561 then 572).
            from . import materials as _k2_materials
            _edible_units = \
                _k2_materials.edible_brewable_plant_units(s)
            for _plant in sorted(_edible_units):
                if (_plant, "brew") in _excluded:
                    continue
                out.append(Decision(
                    2, "needs",
                    f"forbid brewing {_plant} (protect the food stock)",
                    f"edible food {eat_now}u (critical <= "
                    f"{FOOD_CRITICAL}) and drink {drink}u is not "
                    f"critical — brewing would eat food the dwarves "
                    f"need",
                    "set_kitchen_exclusion",
                    {"plant": _plant, "exc_type": "brew",
                     "enable": True},
                    goal_key=f"kitchen:brew:{_plant}"))
        # K-seed — seed reserve (R2-21 remainder3,
        # FARMING_PLAN 5.2): a crop a built plot is growing
        # whose seeds are at/below reserve (plot tiles + 5
        # bank) must not be cooked — cooking destroys the
        # seed return and the next planting starves. The
        # vanilla defaults already ban cooking the SEEDS;
        # this bans cooking the PLANT. Same last-food guard
        # as K1: never ban the plant when the edible pile
        # without it is at/below critical (an inedible crop
        # like RYE is not in eat_now, so it never blocks).
        # P2: a breached reserve is a next-season famine
        # being cooked today.
        from .seed_reserve import breached_crops as _breached
        _seed_breached = _breached(s)
        if kitchen is not None and eat_now is not None:
            for _crop in sorted(_seed_breached):
                if (_crop, "cook") in _excluded:
                    continue
                _row = _seed_breached[_crop]
                _edible_units = (_row["plant_units"]
                                 if _row["edible"] else 0)
                if eat_now - _edible_units <= FOOD_CRITICAL:
                    continue
                out.append(Decision(
                    2, "needs",
                    f"forbid cooking {_crop} "
                    f"(seed reserve)",
                    f"{_crop} seeds {_row['seeds']} at/below "
                    f"the seed reserve {_row['reserve']} "
                    f"({_row['tiles']} plot tiles + 5 bank) "
                    f"with {_row['plant_units']}u plant in "
                    f"stock — cooking destroys the seed "
                    f"return and the next planting starves; "
                    f"brew/eat raw instead (both return seed)",
                    "set_kitchen_exclusion",
                    {"plant": _crop, "exc_type": "cook",
                     "enable": True},
                    goal_key=f"kitchen:seed-reserve:{_crop}"))
        # K3 — clear a stale exclusion once its condition has
        # passed: a Cook ban outlives its drink emergency (and a
        # seed-reserve cook ban is NOT cleared here while the
        # reserve is still breached — drink recovering does
        # not rebuild seeds; food-critical still clears it,
        # cooking the last food outranks next season) (and a
        # Brew ban its food emergency) and the kitchen then cannot
        # use the plant at all. Only what the section actually
        # reports is forbidden is cleared — an unknown section
        # clears nothing.
        if s.get("has_kitchen"):
            # Inedible brew-banned species in stock: the ban
            # protects no food at any level, clear it outright
            # (the K2 mistake above, already on live forts).
            _inedible_banned = {
                str(e.get("material") or "").split(":")[1]
                for e in s.get("by_material") or []
                if isinstance(e, dict)
                and e.get("edible") is False
                and e.get("brew_excluded") is True
                and len(str(e.get("material") or "")
                        .split(":")) == 3}
            for (_plant, _etype) in sorted(_excluded):
                if (_etype == "brew"
                        and _plant in _inedible_banned):
                    out.append(Decision(
                        2, "needs",
                        f"allow brewing {_plant} again "
                        "(not food)",
                        f"{_plant} is brewable but inedible — "
                        "the brew ban protects no food and only "
                        "blocks the drink supply",
                        "set_kitchen_exclusion",
                        {"plant": _plant, "exc_type": "brew",
                         "enable": False},
                        goal_key=f"kitchen:clear:brew:{_plant}"))
                elif (_etype == "brew" and _drink_crit):
                    # Drink emergency outranks the food ban:
                    # without this the ban only cleared when
                    # food recovered, so a fort that went
                    # food-critical then drink-critical could
                    # never brew again (the K2/K3 deadlock).
                    # K2 re-fires only above DRINK_CRITICAL, so
                    # clear/re-ban cannot oscillate in one band.
                    out.append(Decision(
                        2, "needs",
                        f"allow brewing {_plant} again "
                        "(drink critical)",
                        f"drink {drink}u is critical "
                        f"(<= {DRINK_CRITICAL}) — brewing is "
                        "the drink supply and outranks the "
                        "food-protection ban",
                        "set_kitchen_exclusion",
                        {"plant": _plant, "exc_type": "brew",
                         "enable": False},
                        goal_key=f"kitchen:clear:brew:{_plant}"))
                elif (_etype == "cook" and _eat_crit):
                    out.append(Decision(
                        2, "needs",
                        f"allow cooking {_plant} again "
                        "(food critical)",
                        f"edible food {eat_now}u is critical "
                        f"(<= {FOOD_CRITICAL}) — cooking is "
                        "the food supply and outranks the "
                        "brew-protection ban",
                        "set_kitchen_exclusion",
                        {"plant": _plant, "exc_type": "cook",
                         "enable": False},
                        goal_key=f"kitchen:clear:cook:{_plant}"))
                elif (_etype == "cook" and drink is not None
                        and drink > drink_warn
                        and _plant not in _seed_breached):
                    out.append(Decision(
                        3, "needs",
                        f"allow cooking {_plant} again (drink recovered)",
                        f"drink {drink}u is above warn ({drink_warn}) "
                        f"— the cook ban on {_plant} no longer "
                        f"protects anything",
                        "set_kitchen_exclusion",
                        {"plant": _plant, "exc_type": "cook",
                         "enable": False},
                        goal_key=f"kitchen:clear:cook:{_plant}"))
                elif (_etype == "brew" and eat_now is not None
                        and eat_now > food_warn):
                    out.append(Decision(
                        3, "needs",
                        f"allow brewing {_plant} again (food recovered)",
                        f"edible food {eat_now}u is above warn "
                        f"({food_warn}) — the brew ban on {_plant} no "
                        f"longer protects anything",
                        "set_kitchen_exclusion",
                        {"plant": _plant, "exc_type": "brew",
                         "enable": False},
                        goal_key=f"kitchen:clear:brew:{_plant}"))
        # K4 — buffer: do not let the brewable stock hit 0 while a
        # still stands. A thin but nonzero buffer (<= KITCHEN_BUFFER)
        # with drink at/below warn is gathered now, before the last
        # plants are eaten raw or brewed away; zero is rule 2's
        # gather, not this rule's. The farm half is the existing
        # crop rule below (it plants the most-stocked brewable seed
        # on any plot without a brewable crop) — K4 is the gather
        # half for the thin-buffer case.
        if (still is not None and gather is not None
                and 0 < _brewable_total <= KITCHEN_BUFFER
                and drink_warn_hit):
            out.append(Decision(
                2, "needs",
                "gather plants to top up the brew buffer",
                f"brewable plants {_brewable_total}u (buffer <= "
                f"{KITCHEN_BUFFER}) with a still standing and drink "
                f"{drink}u — gather before the stock hits 0",
                "designate_gather", {"box": list(gather)},
                goal_key="kitchen:buffer:gather"))

    return out


def _mood_decisions(state: dict[str, Any], s: dict[str, Any],
                    workshop_sites: Any,
                    claimed: list[Decision]) -> list[Decision]:
    """Rule 2f (strange mood), shared decide()/net. The
    material log is the diagnosis row and journals on
    model ticks (distress precedent)."""
    out: list[Decision] = []
    # -- 2f. Strange mood (R2-17) ---------------------------------------
    # A moody dwarf cannot build a workshop themselves — another
    # dwarf must build it — and the harness never cheats items in:
    # the planner builds the missing workshop and surfaces the next
    # demanded item as a logged decision, so the model provides it
    # through normal play. Demands come from state["moods"] (the
    # daemon runs the mood probe when a mood is active); without
    # them the plan waits for the probe instead of guessing.
    # decide() is pure and must never raise on malformed state:
    # detect_moods validates and raises ValueError on a malformed
    # citizen, so a bad entry degrades to "no mood seen this
    # tick", exactly like the distress section treats a malformed
    # citizen.
    if s["has_units"]:
        try:
            moods_now = detect_moods(s["citizen_list"])
        except ValueError:
            moods_now = []
        if moods_now:
            mood = moods_now[0]
            buildings_section = state.get("buildings")
            buildings_list = buildings_section.get("list") \
                if isinstance(buildings_section, dict) else None
            probe = state.get("moods")
            demands = None
            claimed_ws = None
            if isinstance(probe, dict) and probe.get("active") \
                    and probe.get("dwarf_id") == mood.get("dwarf_id"):
                demands = probe.get("demands")
                # The probe's claim (building job list) is the only
                # claim signal the job pos cannot see — without it
                # the plan would build a second workshop for a
                # dwarf who already claimed one.
                claimed_ws = probe.get("claimed_workshop")
            stocks_section = state.get("stocks")
            items_section = state.get("items")
            try:
                plan = plan_mood_response(
                    mood, buildings=buildings_list,
                    stocks=stocks_section
                    if isinstance(stocks_section, dict) else None,
                    items=items_section
                    if isinstance(items_section, dict) else None,
                    demands=demands,
                    claimed_workshop=claimed_ws)
            except ValueError:
                plan = None
            if plan is not None:
                for step in plan["steps"]:
                    if step.get("action") == "build_workshop" \
                            and step.get("executable"):
                        kind = step.get("kind")
                        if kind is None or not workshop_sites:
                            continue
                        # First site not already claimed by an
                        # earlier decision this tick (the still /
                        # carpenter rules take sites[0]/[1]).
                        taken = {tuple(d.kwargs.get("pos") or [])
                                 for d in claimed
                                 if isinstance(d.kwargs.get("pos"),
                                              list)}
                        pos = next(
                            (list(ws) for ws in workshop_sites
                             if tuple(ws) not in taken),
                            None)
                        if pos is None:
                            continue
                        out.append(Decision(
                            2, "needs",
                            f"build a {step.get('subtype')} for "
                            f"{mood.get('name') or 'the moody dwarf'}"
                            f"'s strange mood",
                            step["detail"],
                            "build_workshop",
                            {"kind": kind, "pos": pos},
                            goal_key="mood:workshop"))
                    elif step.get("action") == "provide_material":
                        # Surface the blocker plainly; the model
                        # provides it through normal play. A
                        # decision_owed step is surfaced the same
                        # way — the log text carries the reason.
                        detail = step["detail"]
                        if step.get("reason"):
                            detail += f" ({step['reason']})"
                        blocking = plan.get("blocking_demand") or {}
                        blabel = (blocking.get("demand") or {}).get(
                            "label") or "the demanded material"
                        out.append(Decision(
                            2, "needs",
                            f"provide {blabel} for "
                            f"{mood.get('name') or 'the moody dwarf'}"
                            f"'s strange mood",
                            detail,
                            "log",
                            {"message": detail},
                            goal_key="mood:material"))

    return out


def _justice_decisions(state: dict[str, Any],
                       s: dict[str, Any],
                       manager: Any = None) -> list[Decision]:
    """Rule 2g (justice), shared decide()/net. Downgrade/
    mandate/no-sheriff logs are the diagnosis rows and
    journal on model ticks (distress precedent); the
    designate/forge rows are the actionable half."""
    out: list[Decision] = []
    # -- 2g. Justice (R2-16) ----------------------------------------
    # Planner rules 1-7 (docs/integrations/INTEGRATION-R2-16.md). Justice is mostly
    # observed, not executed: NO planner step appoints, convicts,
    # interrogates, or sentences — rule 1 (new crime) and rule 6
    # (needs_trial) are attention-only by design, and the
    # attention items carry them. What the planner does is close
    # the preparation gap: an undesignated Chain/Cage is
    # designated directly (designate_jail — 47.05 jail cell is
    # is_room + flags.justice on the restraint, live-proven
    # r2-16-dungeon), and a fort with no restraint to designate
    # gets the log decision so the model builds one through
    # normal play.
    # A mandate expiring gets a log decision naming the
    # fulfilment (a work order for the goods is the model's call —
    # no order is queued here: the mandate item -> manager-order
    # mapping is unproven); a banned export is never auto-traded
    # back. decide() is pure and must never raise on malformed
    # state: every justice call validates and raises
    # ValueError/TypeError on a malformed section, so a bad entry
    # degrades to "no justice seen this tick", like the mood rule.
    _justice_section = state.get("justice") \
        if isinstance(state, dict) else None
    if isinstance(_justice_section, dict):
        try:
            _jparsed = parse_justice_probe(_justice_section)
        except (ValueError, TypeError):
            _jparsed = None
        if _jparsed is not None:
            _jcitizens = s["citizen_list"]
            _jbuildings = state.get("buildings")
            _jbuildings_list = _jbuildings.get("list") \
                if isinstance(_jbuildings, dict) else None
            try:
                _jail = jail_inventory(
                    _jbuildings_list or [], citizens=_jcitizens,
                    occupied=occupied_from_punishments(
                        _jparsed["punishments"]))
                _ready = punishment_readiness(
                    _jparsed["punishments"], _jail)
            except (ValueError, TypeError):
                _jail = None
                _ready = {"punishments": []}
            # Rule 2: active punishment with a downgrade (P1).
            for _row in _ready["punishments"]:
                if _row["downgrades_to"] is None:
                    continue
                _detail = (
                    f"the {_row['sentence']} sentence for unit "
                    f"{_row['criminal']} downgrades to a beating — "
                    f"{_row['reason']}. Build the missing piece "
                    f"({_row['missing']}) before the sentence "
                    f"lands: build a Chain (rope works) or metal "
                    f"Cage and designate_jail it.")
                out.append(Decision(
                    1, "needs",
                    f"punishment for unit {_row['criminal']} "
                    f"downgrades to a beating",
                    _detail, "log", {"message": _detail},
                    goal_key="justice:downgrade"))
            # Rule 5: jail below the ~pop/10 request while justice
            # is active (P2). An undesignated restraint is the
            # cheap fix and is designated directly; with none to
            # designate, surface the build gap as a log decision.
            if _jail is not None \
                    and _jparsed.get("justice_active") \
                    and _jail.get("missing"):
                _undesignated = _jail.get("undesignated") or []
                if _undesignated:
                    _bid = _undesignated[0]
                    out.append(Decision(
                        2, "needs",
                        f"designate restraint #{_bid} as a jail cell",
                        f"jail short {_jail['missing']} designated "
                        f"cell(s) and restraint #{_bid} is built but "
                        f"undesignated — it is not counted until "
                        f"designated, and prison sentences downgrade "
                        f"to beatings.",
                        "designate_jail", {"building_id": _bid},
                        goal_key="justice:jail"))
                else:
                    # RR4-2: no restraint to designate — forge
                    # the metal cage directly when the route is
                    # ready (forge stands, >=3 bars of one metal,
                    # fuel, manager; named-metal MakeCage order,
                    # the make_chain shape, live proof
                    # proof/rr4-2-metal-cage). One cage order in
                    # flight at a time. When the route is not
                    # ready the log names the missing piece —
                    # the smelt/charcoal rules close bars/fuel,
                    # a rope Chain remains the no-metal path.
                    _cage_order = None
                    _cage_held = None
                    try:
                        from .industries import (
                            METAL_CAGE_BARS as _CAGE_BARS,
                            fuel_have_need as _fuel_read,
                            metal_bars_on_hand as _bars_read,
                            pick_cage_metal as _pick_metal)
                        _stocks = state.get("stocks") or {}
                        _forge = _workshop_or_furnace(
                            s, "MetalsmithsForge") or \
                            _workshop_or_furnace(s, "MagmaForge")
                        _metal = _pick_metal(_stocks)
                        _fuel = _fuel_read(_stocks, []).get("have")
                        _in_flight = (
                            _count_jobs(s, "MakeCage")
                            + _pending_manager_order_amount(
                                s, "MakeCage"))
                        if _in_flight:
                            _cage_held = (
                                "a cage is already in production "
                                "— build_furniture Cage and "
                                "designate_jail it when it lands")
                        elif manager is False:
                            _cage_held = (
                                "no manager appointed to validate "
                                "the MakeCage order")
                        elif _forge is None:
                            _cage_held = "no forge built"
                        elif _metal is None:
                            _cage_held = (
                                f"no metal holds {_CAGE_BARS} "
                                f"bars (smelt ore first)")
                        elif not isinstance(_fuel, int) \
                                or _fuel < 1:
                            _cage_held = (
                                "no fuel (make charcoal first)")
                        else:
                            _amount = min(
                                _jail["missing"],
                                _bars_read(_stocks)[_metal]
                                // _CAGE_BARS, _fuel)
                            _cage_order = (_metal, _amount)
                    except Exception:  # noqa: BLE001 - malformed
                        _cage_order = None
                        _cage_held = None
                    if _cage_order is not None:
                        _metal, _amount = _cage_order
                        out.append(Decision(
                            2, "needs",
                            f"forge {_amount} {_metal.lower()} "
                            f"cage(s) for the jail",
                            f"jail short {_jail['missing']} "
                            f"designated cell(s) and no restraint "
                            f"to designate — a named-metal "
                            f"MakeCage order forges the metal "
                            f"cage a jail accepts (3 {_metal} bars "
                            f"+ 1 fuel each at the forge; a wooden "
                            f"cage is ineligible). "
                            f"build_furniture Cage and "
                            f"designate_jail it when it lands.",
                            "manager_order_create",
                            {"job_type": "MakeCage",
                             "amount": _amount,
                             "ore_token": _metal},
                            goal_key="justice:jail"))
                    else:
                        _detail = (
                            f"jail short {_jail['missing']} "
                            f"designated cell(s) "
                            f"({_jail['designated_cells']} "
                            f"designated of {_jail['requested']} "
                            f"requested, about one tenth of the "
                            f"population, wiki rule). Build a "
                            f"Chain (rope works) or metal Cage "
                            f"and designate_jail it — a beating "
                            f"is what an unprepared fort gets."
                            + (f" Metal-cage route held: "
                               f"{_cage_held}."
                               if _cage_held else ""))
                        out.append(Decision(
                            2, "needs", "jail short of restraints",
                            _detail, "log", {"message": _detail},
                            goal_key="justice:jail"))
            # Rule 3: mandate expiring unfulfilled (P2).
            try:
                _watched = mandate_watch(state.get("mandates") or [])
            except (ValueError, TypeError):
                _watched = []
            for _mandate in _watched:
                if not _mandate["expiring"]:
                    continue
                _remaining = _mandate["amount_remaining"]
                _total = _mandate["amount_total"]
                _amount = (f"{_remaining} of {_total} left"
                           if _remaining is not None
                           and _total is not None
                           else "amount unknown")
                _ticks = _mandate["ticks_left"]
                _when = (f"{_ticks} ticks left"
                         if _ticks is not None
                         else "time left unknown")
                _detail = (
                    f"mandate expiring: "
                    f"{_mandate['item'] or 'unknown item'} "
                    f"({_amount}, {_when}). Fulfil it with a work "
                    f"order for the goods; never trade a banned "
                    f"good out while the ban stands, and never "
                    f"auto-trade it back — that is a decision owed "
                    f"to the model with the caravan-departure risk "
                    f"stated.")
                out.append(Decision(
                    2, "needs",
                    f"mandate expiring: "
                    f"{_mandate['item'] or 'unknown item'}",
                    _detail, "log", {"message": _detail},
                    goal_key="justice:mandate-expiring"))
            # Rule 4: no sheriff / captain AND (open cases exist
            # OR a mandate is active) (P3). The harness never
            # appoints — a human confirms on the nobles screen.
            try:
                # Undiscovered crimes are not cases yet (no
                # witness report, nothing to convict): they do
                # not by themselves demand a sheriff.
                _open = [c for c in _jparsed["crimes"]
                         if crime_is_open(c)
                         and crime_discovered(c) is not False]
            except (ValueError, TypeError):
                _open = []
            _officers = _jparsed["officers"]
            if (_open or _watched) \
                    and not (_officers.get("LAW_ENFORCEMENT") or []):
                try:
                    _pick = (staffing(_jcitizens)
                             .get("recommended_sheriff") or {})
                except (ValueError, TypeError):
                    _pick = {}
                _name = _pick.get("name")
                _detail = (
                    "cases open or a mandate active with no "
                    "sheriff or captain of the guard appointed. "
                    "Appoint one on the nobles screen — but build "
                    "restraints first, or every sentence becomes "
                    "a beating."
                    + (f" Suggested candidate: {_name} (highest "
                       f"observed combat skill)."
                       if _name else ""))
                out.append(Decision(
                    3, "nobles", "appoint a sheriff",
                    _detail, "log", {"message": _detail},
                    goal_key="justice:no-sheriff"))
            # Rule 7 (R2-16 remainder4): officer seated but
            # justice never activated — appointment alone does
            # not flip justice_active; opening the status screen
            # with an officer seated does (live 2026-12-14).
            if (_officers.get("LAW_ENFORCEMENT") or []) \
                    and _jparsed.get("justice_active") is False:
                _detail = (
                    "a sheriff or captain is seated but justice "
                    "is inactive — appointment alone does not "
                    "activate it, so mandate violations produce "
                    "no crime and no sentence runs. Opening the "
                    "status screen with an officer seated "
                    "activates it (live 2026-12-14).")
                out.append(Decision(
                    2, "justice", "activate justice",
                    _detail, "ui:activate_justice", {},
                    goal_key="justice:activate"))

    return out



def _production_workshop_decisions(s: dict[str, Any],
                                   workshop_sites: Any,
                                   claimed: list[Decision],
                                   blocked: Any = frozenset()
                                   ) -> list[Decision]:
    """Rule 4 (carpenter/kitchen builds), shared decide()/net
    (RR3-5 remainder4). ``claimed`` is the decisions already
    taken this tick (decide()'s list, or model + earlier net
    rows): the drink:still suppression reads it exactly as
    decide() read its own list."""
    out: list[Decision] = []
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    kitchen = _workshop(s, "Kitchen")
    # -- 4. Production: workshops ---------------------------------------
    carpenter = _workshop(s, "Carpenters")
    if has_b and has_s and carpenter is None \
            and s["wood"] is not None and s["wood"] >= 1 \
            and len(workshop_sites) > 1 \
            and not any(
            d.goal_key == "drink:still" and d.goal_key not in blocked
            for d in claimed + out):
        out.append(Decision(
            4, "production", "build a carpenter's workshop",
            f"no carpenter's workshop; wood {s['wood']}u — needed "
            f"for beds and barrels",
            "build_workshop",
            {"kind": "carpenter", "pos": list(workshop_sites[1])},
            goal_key="production:carpenter"))
    # LP-26 stress fix: the meal-relief route (1f/1g,
    # cook_step) owns the kitchen build while the EatGoodMeal
    # need is deeply unmet — it builds from either material,
    # with the construction toggle — so this production build
    # stays out of its way in that case (the two never order
    # two kitchens on one tick). VG-55: no MASON gate here any
    # more — a stone kitchen can be built by any dwarf (a
    # labor-less dwarf built workshops #21-#24 live on
    # Udibendok), so the build fires directly whether or not
    # anybody holds MASON; the old toggle-first step only
    # delayed it a tick.
    if has_b and has_s and kitchen is None \
            and s["stone"] is not None and s["stone"] >= 1 \
            and len(workshop_sites) > 2:
        from .stress_relief import MEAL_NEED as _meal_need
        from .stress_relief import NEED_FOCUS_DEEP as _need_deep
        from .stress_relief import meal_value_gate as _gate_fn
        from .stress_relief import worst_need_focus as _worst_fn
        _meal_focus, _ = _worst_fn(s["citizen_list"], _meal_need)
        # Value gate: when the relief route is silent because
        # no ingredient can make a good meal (or one already
        # exists to eat), it does not own the kitchen build —
        # production builds it for ordinary cooking instead of
        # the deep need suppressing the build forever.
        _gate = _gate_fn(s)
        _relief_owns_kitchen = (
            _meal_focus is not None and _meal_focus <= _need_deep
            and (_gate is None
                 or _gate["state"] == "valuable"))
        if not _relief_owns_kitchen:
            out.append(Decision(
                4, "production", "build a kitchen",
                f"no kitchen; stone {s['stone']}u — needed to "
                f"cook meals",
                "build_workshop",
                {"kind": "kitchen",
                 "pos": list(workshop_sites[2])},
                goal_key="production:kitchen"))

    return out


def _clothing_decisions(state: dict[str, Any],
                        s: dict[str, Any],
                        workshop_sites: Any,
                        claimed: list[Decision],
                        clothing: Any = None
                        ) -> list[Decision]:
    """Rule 4c (clothing chain), shared decide()/net (RR3-5
    remainder4). decide() passes its computed clothing
    summary; the net recomputes it from the state (the same
    pure read). One build per tick reads ``claimed + out``,
    so a model/earlier-net workshop build sequences the
    loom/clothier behind it exactly as an earlier decide()
    build did."""
    out: list[Decision] = []
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    has_u = s["has_units"]
    has_j = s["has_jobs"]
    if clothing is None:
        from .clothing import compute_clothing as _cc
        clothing = _cc(state)
    _clothing = clothing if isinstance(clothing, dict) else {}
    # -- 4c. Clothing (R2-19, CLOTHING.md §7/§8) ----------------------
    # Footwear first (§5.5), then upper, then lower body. Each
    # rule fires only on the fresh clothing summary — a missing
    # section abstains everywhere — and only one job per rule
    # per tick: the _count_jobs gates keep a queued job from
    # being duplicated while it is still waiting, and the
    # healthcare reserves (10 thread, 5 cloth, §13) are never
    # woven or cut. The loom comes before the clothier because
    # thread without a loom is the stuck chain the clean base
    # already shows (275 thread, 0 cloth, no loom). Labor:
    # no toggle here — the chain's labors (WEAVER,
    # CLOTHESMAKER) are enabled by the 1b-style want below
    # only when their workshop stands and work waits; a
    # toggle with no workshop to work at is a wasted hand.
    # (The tanner has no rule yet: a raw hide is a CORPSEPIECE
    # body component, not a stock item, so no stocks count can
    # gate it — the hide census is future work, recorded in
    # CLOTHING.md §18.)
    if _clothing.get("available"):
        _cloth_shops = _clothing.get("workshops") or {}
        _loom = _workshop(s, "Loom")
        _clothier = _workshop(s, "Clothiers")
        _thread = _clothing.get("thread") or 0
        # Cloth decisions read REACHABLE cloth when known
        # (RR3-1): building a clothier for cavern cloth is a
        # workshop with no input, the loom rule's mirror.
        _cloth_n = (_clothing.get("cloth_reachable") or 0
                    if _clothing.get("cloth_reachable_known")
                    else _clothing.get("cloth") or 0)
        _need = _clothing.get("need") or {}
        # One workshop build per tick from this section: the
        # other budget is 1 slot, so a second build only joins
        # a rotating queue of fresh P4s that age in lockstep
        # with a deferred P5 dig and beat it on the domain
        # tiebreak forever (the P5 dig starved behind the
        # carpenter + loom + clothier builds on the athelunol
        # fixture). An earlier rule already claimed the tick's
        # build — the loom waits one tick, and the clothier
        # waits behind the loom (it comes second in this
        # section, so the same gate sequences them).
        _build_pending = any(
            d.action == "build_workshop" for d in claimed + out)
        # Reachable thread (RR3-1): the loom build and the
        # weaver want gate on thread the weaver can walk to,
        # never on the stocks headline — building a loom for
        # cavern thread is a workshop with no input. The probe
        # anchors on a fort building/citizen before a loom
        # stands, so unknown reach is only a failed/absent
        # probe; it falls back to the total (transient).
        _reach_known = bool(_clothing.get("thread_reachable_known"))
        _thread_reach = (_clothing.get("thread_reachable") or 0
                         if _reach_known else _thread)
        if has_b and has_s and not _build_pending \
                and _loom is None and _thread_reach >= 1 \
                and (s["stone"] or 0) + (s["wood"] or 0) >= 1:
            _site = _first_free_site(workshop_sites, claimed + out)
            if _site is not None:
                out.append(Decision(
                    4, "production", "build a loom",
                    f"no loom; {_thread_reach} thread un-woven, "
                    f"{_cloth_n} cloth — the chain is stuck at "
                    f"step one",
                    "build_workshop",
                    {"kind": "loom", "pos": list(_site)},
                    goal_key="production:loom"))
        # Re-read the list live: the loom rule just above may
        # have appended this tick's build, and the clothier
        # waits behind it (the _build_pending snapshot above
        # predates the loom append).
        if has_b and has_s and not any(
                d.action == "build_workshop" for d in claimed + out) \
                and _clothier is None and _cloth_n >= 1 \
                and (s["stone"] or 0) + (s["wood"] or 0) >= 1:
            _site = _first_free_site(workshop_sites, claimed + out)
            if _site is not None:
                out.append(Decision(
                    4, "production", "build a clothier's shop",
                    f"no clothier; {_cloth_n} cloth on hand, "
                    f"{len(_clothing.get('barefoot') or [])} "
                    f"dwarf(s) barefoot",
                    "build_workshop",
                    {"kind": "clothier", "pos": list(_site)},
                    goal_key="production:clothier"))
        if has_b and has_s and has_j and _loom is not None \
                and _clothing.get("weaveable", 0) >= 1 \
                and _count_jobs(s, "WeaveCloth") == 0:
            out.append(Decision(
                4, "production", "weave cloth at the loom",
                f"{_thread_reach} thread reachable "
                f"({_clothing.get('thread_reserve')} held back "
                f"for sutures), {_cloth_n} cloth — weave one",
                "queue_job",
                {"building_id": _loom["id"], "job": "weave_cloth",
                 "count": 1},
                goal_key="production:weave_cloth"))
        if has_b and has_s and has_j and _clothier is not None \
                and _clothing.get("makeable", 0) >= 1:
            _barefoot = _clothing.get("barefoot") or []
            _uncovered = _clothing.get("uncovered") or []
            if (_need.get("footwear") or 0) >= 1 \
                    and _count_jobs(s, "MakeShoes") == 0:
                _who = _barefoot[0] if _barefoot else "a dwarf"
                out.append(Decision(
                    4, "production", "make shoes at the clothier",
                    f"{_who} is barefoot; {_cloth_n} cloth on "
                    f"hand ({_clothing.get('cloth_reserve')} held "
                    f"back for bandages) — footwear first",
                    "queue_job",
                    {"building_id": _clothier["id"],
                     "job": "make_shoes", "count": 1},
                    goal_key="production:make_shoes"))
            elif (_need.get("upper") or 0) >= 1 \
                    and _count_jobs(s, "MakeArmor") == 0:
                out.append(Decision(
                    4, "production", "make a shirt at the clothier",
                    f"{len(_uncovered)} dwarf(s) uncovered; "
                    f"{_cloth_n} cloth on hand — upper body "
                    f"second",
                    "queue_job",
                    {"building_id": _clothier["id"],
                     "job": "make_shirt", "count": 1},
                    goal_key="production:make_shirt"))
            elif (_need.get("lower") or 0) >= 1 \
                    and _count_jobs(s, "MakePants") == 0:
                out.append(Decision(
                    4, "production",
                    "make trousers at the clothier",
                    f"{len(_uncovered)} dwarf(s) uncovered; "
                    f"{_cloth_n} cloth on hand — lower body third",
                    "queue_job",
                    {"building_id": _clothier["id"],
                     "job": "make_trousers", "count": 1},
                    goal_key="production:make_trousers"))
        # Labor wants (§11): a weaver when the loom stands and
        # thread waits, a clothesmaker when the clothier stands
        # and cloth waits. One toggle per tick, the same
        # candidate order as rule 1b (stress-aware ranking,
        # never children, never strip a labor); the goal_key
        # carries the unit id so a failed toggle backs off only
        # that dwarf.
        if has_u and has_b and has_s:
            for _labor, _shop, _stock in (
                    ("WEAVER", "Loom", _thread_reach),
                    ("CLOTHESMAKER", "Clothiers", _cloth_n)):
                if _workshop(s, _shop) is None or _stock < 1:
                    continue
                # LP-21: an insane holder counts as no holder —
                # he takes no orders, so the want is not met
                # by him.
                _holders = [c for c in s["citizen_list"]
                            if isinstance(c, dict)
                            and isinstance(c.get("labors"), list)
                            and _labor in c["labors"]
                            and _able_holder(c)]
                if _holders:
                    continue
                _candidates = [c for c in s["citizen_list"]
                               if isinstance(c, dict)
                               and isinstance(c.get("id"), int)
                               and not isinstance(c.get("id"), bool)
                               and isinstance(c.get("labors"), list)
                               and _labor not in c["labors"]
                               and c.get("profession")
                               not in _NONWORKING_PROFESSIONS]
                if not _candidates:
                    continue
                from .stress import rank_candidates
                _candidates = rank_candidates(_candidates)
                if not _candidates:
                    continue
                _chosen = _candidates[0]
                _name = _chosen.get("name") or f"#{_chosen['id']}"
                out.append(Decision(
                    4, "production",
                    f"enable {_labor} on {_name}",
                    f"a {_shop} stands with {_stock} "
                    f"{'thread' if _labor == 'WEAVER' else 'cloth'} "
                    f"waiting and no citizen holds {_labor}",
                    "labor_toggle",
                    {"unit": _chosen["id"], "labor": _labor,
                     "on": True},
                    goal_key=f"labor:{_labor}:{_chosen['id']}"))
                break  # one toggle per tick

    return out


def _bed_decisions(s: dict[str, Any], bed_sites: Any,
                   claimed: list[Decision]
                   ) -> list[Decision]:
    """Rule 4b (beds), shared decide()/net (RR3-5
    remainder4)."""
    out: list[Decision] = []
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    has_j = s["has_jobs"]
    has_i = s["has_items"]
    carpenter = _workshop(s, "Carpenters")
    # -- 4b. Beds --------------------------------------------------------
    beds = s["building_summary"].get("Bed", 0)
    # Placeable BED items (s["bed_items"]: stocks.lua bed_units —
    # a placed bed is in_building and never counts; the old
    # items_by_type BED read fired this rule on phantom beds,
    # live decision 3806). The make_bed branch below is the
    # correct outcome when this reads 0.
    bed_items = s["bed_items"]
    if has_b and has_i and carpenter is not None \
            and beds < s["citizens"]:
        if bed_items > 0 and bed_sites:
            # Verified sites only (2026-11-29): the old 5-wide grid
            # from bed_origin was blind to tile class, plants, and
            # pathing — it proposed (98, 100, 175), a WALL tile, the
            # tick after the occupied-tile skip fixed (97, 100, 175)
            # (live decision 938, tick 345028). bed_sites comes from
            # placement.find_sites ("furniture", 1x1, subtype "bed")
            # in daemon._derive_sites: every tile FLOOR/PEBBLES, no
            # plant, no unit, no overlapping building, and reachable
            # from the fort centre (probe_site.lua's five layers).
            # The grid is gone — a site the search cannot verify is
            # "no build", not a doomed build. The buildings-list
            # skip stays as belt-and-braces (the probe already
            # checks overlap, but the state may be a tick stale):
            # the first verified site no building overlaps is the
            # proposal. Queue one placement per tick. Plant tiles
            # need no skip here — the probe excludes them, so a
            # plant-blocked site never reaches this list (the
            # failure-memory hold in _cause_still_holds is the
            # backstop for a site proposed before this change).
            pos = None
            for cand in bed_sites:
                if not _site_occupied(s["buildings"], cand):
                    pos = [cand[0], cand[1], cand[2]]
                    break
            if pos is not None:
                out.append(Decision(
                    4, "production", "place a bed",
                    f"{beds} beds for {s['citizens']} citizens; "
                    f"{bed_items} bed item(s) in stock",
                    "build_furniture",
                    {"kind": "Bed", "pos": pos},
                    goal_key="production:bed"))
        elif has_s and has_j and s["wood"] is not None \
                and _count_jobs(s, "CustomReaction") == 0:
            # Wood reserve (wood-supply): a bed batch must not
            # burn the logs the barrel floor needs — at wood 1
            # with 0 empty barrels the old rule queued a bed
            # against the last log while brewing waited on
            # barrels. Beds draw only wood above the barrel
            # reserve (waived once empty barrels meet the
            # floor); the felling rule refills the rest.
            _barrel_reserve = max(
                0, _barrel_floor(s) - (s["barrels"] or 0))
            _bed_wood = s["wood"] - _barrel_reserve
            if _bed_wood >= 1:
                out.append(Decision(
                    4, "production", "make beds at the carpenter",
                    f"{beds} beds for {s['citizens']} citizens and "
                    f"no bed items in stock; wood {s['wood']}u "
                    f"({_barrel_reserve}u held for barrels)",
                    "queue_job",
                    {"building_id": carpenter["id"],
                     "job": "make_bed",
                     "count": min(3, _bed_wood)},
                    goal_key="production:make_bed"))

    return out


def _industry_decisions(state: dict[str, Any],
                        s: dict[str, Any],
                        workshop_sites: Any,
                        claimed: list[Decision],
                        manager: Any = None
                        ) -> list[Decision]:
    """Rule 4d (industries), shared decide()/net (RR3-5
    remainder4). The forge held log is filtered by the net
    (held-log precedent); decide() journals it whole."""
    out: list[Decision] = []
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    has_u = s["has_units"]
    has_j = s["has_jobs"]
    # -- 4d. Industries (R2-20, docs/integrations/INTEGRATION-R2-20.md §4) ---------------
    # Rules 1-9, in order. Each fires only on the fresh
    # industries summary — a missing section abstains
    # everywhere — and only one job per rule per tick (the
    # _count_jobs gates keep a queued job from being duplicated
    # while it is still waiting).
    #
    # 1. Fuel first: a smelt/forge/glass/kiln job is never
    #    queued with 0 fuel; make_charcoal at the wood furnace
    #    is the proven fuel job (jobs 145/146, scratch fort).
    # 2. Ore before smelter: the smelter build fires only when
    #    an ore boulder is on hand (industries.ore_on_hand).
    # 3. One chain at a time at bootstrap: wood furnace, then
    #    smelter, then forge — one build per tick (the
    #    _build_pending gate below enforces it across the whole
    #    production section). The forge fires only behind a
    #    forge-labor precondition (FORGE_ANVIL_STEP is PROVEN
    #    live 2026-12-04, forge #8 stage 3): the build fires
    #    only when a dwarf holds a forge labor (FORGE_WEAPON /
    #    FORGE_ARMOR / FORGE_FURNITURE / METAL_CRAFT); with
    #    none held, the planner enables FORGE_WEAPON first via
    #    labor_toggle and the build waits a tick; if no dwarf
    #    can take the labor, the build is held with a logged
    #    reason, never queued doomed. FORGE_WEAPON is the
    #    enabled labor because it is the proven one (the
    #    ConstructBuilding job was claimed 20 s after it was
    #    enabled on Rakust).
    # 4. Alloy choice is owed to the model (attention
    #    alloy_choice): the planner never picks an alloy by
    #    default and never queues an ALLOY smelt without a named
    #    reaction. A plain ore smelt is not an alloy smelt — it
    #    has no reaction (reaction_name "" on the live-proven
    #    job) — and rule 9 fires those, with the ore named.
    # 5. Steel is gated on flux + iron bars
    #    (industries.alloy_have_need refuses without flux
    #    named) — no steel job fires here.
    # 6. Soap is P2, never P1: lye goes to soap before potash
    #    — one lye bucket is kept for soap, only surplus lye
    #    makes potash (fertilizer rule), and make_lye keeps
    #    that one bucket in stock (R2-21 remainder3, live
    #    proof proof/r2-21-remainder3).
    # 7. Bone/gem mood reserves are never consumed: the
    #    planner queues no bone or gem job at all (no
    #    make_ammo / cut_gems rule — cut_gems is BLOCKED live),
    #    so it cannot breach the reserve; industries.bone_reserve
    #    / gem_floor flag the breach with decision_owed.
    # 8. Never queue a job for a workshop that does not read
    #    back (every queue_job below checks _workshop first),
    #    and never re-queue a material-cancelled job: a job the
    #    game cancelled for materials is surfaced by the
    #    attention industry_blocked item, not retried — the
    #    _count_jobs gate plus the chain_status can_run check
    #    keep a blocked chain from being re-queued.
    # 9. Smelt: a MATERIAL-SPECIFIC SmeltOre manager order for
    #    the most plentiful smeltable ore, capped at fuel on
    #    hand (one boulder burns one fuel, yields four bars —
    #    live 2026-12-04, job #1271). Never queue_job (direct
    #    path disproved) and never a bare order (smelts
    #    "unknown material", no bar). Held when no manager, no
    #    smelter, no fuel, no smeltable ore, or a smelt is
    #    already in flight; the task ensures the office.
    try:
        from .industries import (chain_status as _ind_status,
                                 fuel_have_need as _ind_fuel,
                                 ore_on_hand as _ind_ore,
                                 smelt_product as _ind_smelt)
        _ind_ok = True
    except Exception:  # noqa: BLE001 - no module, no rules
        _ind_ok = False
    if _ind_ok:
        try:
            _ind = _ind_status(state)
        except Exception:  # noqa: BLE001 - malformed state
            _ind = {"available": False}
        if _ind.get("available"):
            _ind_stocks = state.get("stocks") or {}
            _ind_jobs = (state.get("jobs") or {}).get("list") or []
            _woodfurnace = _workshop_or_furnace(s, "WoodFurnace")
            _smelter = _workshop_or_furnace(s, "Smelter")
            _fuel = _ind_fuel(_ind_stocks, _ind_jobs)
            _fuel_have = _fuel.get("have")
            _wood = s["wood"] or 0
            # Rule 1: fuel first — make charcoal while the
            # furnace stands and fuel is at zero.
            # Charcoal burns a log (wood-supply): only surplus
            # above the reserve floor — fuel for the metal
            # chain never outranks barrels/beds/doors.
            if (has_b and has_s and has_j and _woodfurnace is not None
                    and isinstance(_fuel_have, int) and _fuel_have == 0
                    and _wood > WOOD_FLOOR
                    and _count_jobs(s, "MakeCharcoal") == 0):
                out.append(Decision(
                    4, "production", "make charcoal at the wood furnace",
                    f"fuel 0 and {_wood} wood on hand — the metal "
                    f"chain cannot run without fuel",
                    "queue_job",
                    {"building_id": _woodfurnace["id"],
                     "job": "make_charcoal", "count": 1},
                    goal_key="production:make_charcoal"))
            # Rule 3 (bootstrap): one build per tick from this
            # section — an earlier rule already claimed the
            # tick's build, so the next chain waits one tick.
            _build_pending = any(
                d.action == "build_workshop" for d in claimed + out)
            # Wood furnace first (fire-safe stone build; wood
            # never builds a furnace — R2-20 FIRESAFE_RULE).
            if (has_b and has_s and not _build_pending
                    and _woodfurnace is None and _wood >= 1
                    and (s["stone"] or 0) >= 1):
                _site = _first_free_site(workshop_sites, claimed + out)
                if _site is not None:
                    out.append(Decision(
                        4, "production", "build a wood furnace",
                        f"no wood furnace; {_wood} wood and "
                        f"{s['stone']} stone on hand — charcoal "
                        f"is the fuel chain's first step",
                        "build_workshop",
                        {"kind": "woodfurnace", "pos": list(_site)},
                        goal_key="production:woodfurnace"))
            # Rule 2: ore before smelter — the smelter build
            # fires only when the furnace stands and an ore
            # boulder is on hand.
            _ore = _ind_ore(_ind_stocks)
            if (has_b and has_s and not any(
                    d.action == "build_workshop" for d in claimed + out)
                    and _woodfurnace is not None and _smelter is None
                    and _ore.get("available")
                    and (_ore.get("total") or 0) >= 1
                    and (s["stone"] or 0) >= 1):
                _site = _first_free_site(workshop_sites, claimed + out)
                if _site is not None:
                    _ore_names = ", ".join(
                        sorted((_ore.get("ore") or {}).keys()))
                    out.append(Decision(
                        4, "production", "build a smelter",
                        f"wood furnace stands and ore on hand "
                        f"({_ore_names}) — the smelter is the "
                        f"metal chain's second step",
                        "build_workshop",
                        {"kind": "smelter", "pos": list(_site)},
                        goal_key="production:smelter"))
            # Rule 3 (forge, behind the forge-labor
            # precondition): the forge is the metal chain's
            # third step — wood furnace and smelter stand, a
            # stone boulder and an anvil are on hand, and a
            # free site exists. The build fires ONLY when a
            # dwarf already holds a forge labor: the
            # ConstructBuilding job sits unclaimed without one
            # (live 2026-12-04, 15+ min with MASON only). With
            # no holder, the planner enables FORGE_WEAPON
            # first (the proven labor) on the best candidate
            # — same stress-aware ranking as rules 1b/1c, one
            # toggle per tick — and the build waits for the
            # next tick, when the labor reads back held. If
            # the toggle fails, the labor still reads unheld,
            # so the build still does not fire. If no dwarf
            # can take the labor at all (no labors list, all
            # children, or all breaking), the build is held
            # with a logged reason — fail loud, never queue a
            # doomed build.
            _forge = _workshop_or_furnace(s, "MetalsmithsForge")
            _anvil = _ind_stocks.get("anvil_units")
            if (has_b and has_s and has_u and not any(
                    d.action == "build_workshop" for d in claimed + out)
                    and _woodfurnace is not None
                    and _smelter is not None and _forge is None
                    and (s["stone"] or 0) >= 1
                    and isinstance(_anvil, int) and _anvil >= 1):
                _site = _first_free_site(workshop_sites, claimed + out)
                if _site is not None:
                    # LP-21: an insane forge-labor holder counts
                    # as no holder — he takes no orders, so a
                    # forge built for him would sit unclaimed.
                    _forge_holders = [
                        c for c in s["citizen_list"]
                        if isinstance(c, dict)
                        and isinstance(c.get("labors"), list)
                        and any(_lab in c["labors"]
                                for _lab in _FORGE_LABORS)
                        and _able_holder(c)]
                    if _forge_holders:
                        out.append(Decision(
                            4, "production", "build a forge",
                            f"wood furnace and smelter stand, "
                            f"{_anvil} anvil(s) and stone on hand, "
                            f"and {len(_forge_holders)} citizen(s) "
                            f"hold a forge labor — the forge is "
                            f"the metal chain's third step",
                            "build_workshop",
                            {"kind": "forge", "pos": list(_site)},
                            goal_key="production:forge"))
                    else:
                        _forge_cands = [
                            c for c in s["citizen_list"]
                            if isinstance(c, dict)
                            and isinstance(c.get("id"), int)
                            and not isinstance(c.get("id"), bool)
                            and isinstance(c.get("labors"), list)
                            and not any(_lab in c["labors"]
                                        for _lab in _FORGE_LABORS)
                            and c.get("profession") not in
                            _NONWORKING_PROFESSIONS]
                        if _forge_cands:
                            from .stress import rank_candidates
                            _forge_cands = rank_candidates(
                                _forge_cands)
                        if _forge_cands:
                            _chosen = _forge_cands[0]
                            _name = (_chosen.get("name")
                                     or f"#{_chosen['id']}")
                            out.append(Decision(
                                2, "needs",
                                f"enable {_FORGE_ENABLE_LABOR} "
                                f"on {_name}",
                                f"forge build is ready (furnace "
                                f"and smelter stand, {_anvil} "
                                f"anvil(s), stone on hand) but no "
                                f"citizen holds a forge labor — "
                                f"the build would sit unclaimed, "
                                f"so {_name} takes "
                                f"{_FORGE_ENABLE_LABOR} first",
                                "labor_toggle",
                                {"unit": _chosen["id"],
                                 "labor": _FORGE_ENABLE_LABOR,
                                 "on": True},
                                goal_key="labor:"
                                f"{_FORGE_ENABLE_LABOR}:"
                                f"{_chosen['id']}"))
                        else:
                            _held = (
                                "forge build is ready (furnace "
                                "and smelter stand, anvil and "
                                "stone on hand) but no citizen "
                                "holds a forge labor and no dwarf "
                                "can take one — the build is held, "
                                "not queued doomed")
                            out.append(Decision(
                                4, "production",
                                "forge build held: no dwarf can "
                                "take a forge labor",
                                _held, "log", {"message": _held},
                                goal_key="production:forge:held"))
            # Rule 9: smelt — a MATERIAL-SPECIFIC SmeltOre manager
            # order for the most plentiful smeltable ore, one order
            # per tick, capped at fuel on hand (each boulder burns
            # one fuel and yields FOUR bars — live 2026-12-04:
            # 1 native-gold boulder + 1 charcoal -> 4 gold bars,
            # "Smelt native gold Ore (1) has been completed").
            # The order is the manager route, never queue_job:
            # the direct path is disproved (four shapes consumed
            # ore+fuel, no bar) and a BARE order (no ore named)
            # dispatches as "Smelt unknown material Ore" and eats
            # 1 fuel + 1 arbitrary boulder with no bar. The
            # manager_order_create action refuses a bare SmeltOre
            # order and resolves ore_token live to the ore's
            # 0-based raws.inorganics index (the index is
            # world-specific; an ipairs scan reads one too low —
            # 188 is GARNIERITE, gold is 189). Held when: no
            # manager (the appoint decision is the surfaced
            # prerequisite — an order with no manager sits
            # unvalidated), no smelter, no fuel (rule 1 makes
            # charcoal first), no smeltable ore on hand (an ore
            # with no known product is never picked), or a smelt
            # already in flight (a queued SmeltOre job or a
            # pending SmeltOre order — one smelt at a time, so the
            # fuel/ore counts are never double-spent). No office
            # check here — the snapshot carries no office field;
            # the task ensures the office at runtime instead.
            if (has_b and has_s and has_j and _smelter is not None
                    and manager is not False
                    and _ore.get("available")
                    and isinstance(_fuel_have, int) and _fuel_have >= 1
                    and _count_jobs(s, "SmeltOre") == 0
                    and _pending_manager_order_amount(s, "SmeltOre")
                    == 0):
                _smelt_pick = None
                for _token in sorted((_ore.get("ore") or {}).keys()):
                    if _ind_smelt(_token) is None:
                        continue
                    if (_smelt_pick is None
                            or (_ore["ore"][_token]
                                > _ore["ore"][_smelt_pick])):
                        _smelt_pick = _token
                if _smelt_pick is not None:
                    _take = min(_ore["ore"][_smelt_pick], _fuel_have)
                    _product = _ind_smelt(_smelt_pick)["product"]
                    out.append(Decision(
                        4, "production",
                        f"smelt {_smelt_pick} ore",
                        f"smelter stands, "
                        f"{_ore['ore'][_smelt_pick]} {_smelt_pick} "
                        f"boulder(s) and {_fuel_have} fuel on hand — "
                        f"a material-specific SmeltOre order "
                        f"({_take} x {_smelt_pick} -> "
                        f"{_take * 4} {_product} bars)",
                        "manager_order_create",
                        {"job_type": "SmeltOre", "amount": _take,
                         "ore_token": _smelt_pick},
                        goal_key="production:smelt_ore"))
            # Rule 6: lye stock for the soap chain (R2-21
            # remainder3 — make_lye JOB_SPEC landed with live
            # proof, proof/r2-21-remainder3, un-dormanting the
            # 2026-12-04 gate). One bucket of lye kept on hand:
            # ashery built, ash >= 2 (one ash bar stays for
            # the direct potash route), an empty bucket free,
            # lye known-zero, no MakeLye already queued. P4
            # production, never P1: soap is not survival, and
            # surplus lye beyond the one bucket is the
            # fertilizer rule's potash input, not stockpiled.
            _ashery = _workshop_or_furnace(s, "Ashery")
            _ash = s.get("ash_units")
            _lye = s.get("lye_units")
            _buckets = s.get("bucket_units")
            if (has_b and has_s and has_j
                    and _ashery is not None
                    and _ashery.get("construction_stage")
                    in (None, 3)
                    and isinstance(_ash, int) and _ash >= 2
                    and _lye == 0
                    and isinstance(_buckets, int)
                    and _buckets >= 1
                    and _count_jobs(s, "MakeLye") == 0):
                out.append(Decision(
                    4, "production",
                    "make lye at the ashery",
                    f"ashery stands, {_ash} ash bar(s) and "
                    f"{_buckets} empty bucket(s) on hand, no "
                    f"lye in stock — one bucket of lye is the "
                    f"soap chain's stock (surplus lye feeds "
                    f"potash; one ash bar stays for the "
                    f"direct potash route)",
                    "queue_job",
                    {"building_id": _ashery["id"],
                     "job": "make_lye", "count": 1},
                    goal_key="production:make_lye"))

    return out


def _expansion_dig_decisions(state: dict[str, Any],
                             s: dict[str, Any],
                             dig_site: Any,
                             clothing: Any = None,
                             shelter_route_digging: bool = False,
                             dig_allowed: bool = False,
                             no_pick: bool = False
                             ) -> list[Decision]:
    """Rule 5 stairwell extension (expansion digging), shared
    decide()/net (RR3-5 remainder4). The dig gates are
    decide()'s stone_dig.dig_gate reads; the net recomputes
    them from the summary. A malformed stairwell step is
    silence, never a guessed dig (decide() raised on it
    before; the daemon probe is the only producer)."""
    out: list[Decision] = []
    has_s = s["has_stocks"]
    if clothing is None:
        from .clothing import compute_clothing as _cc
        clothing = _cc(state)
    _clothing = clothing if isinstance(clothing, dict) else {}
    _shelter_route_digging = shelter_route_digging
    _dig_allowed = dig_allowed
    _no_pick_at_all = no_pick
    # -- 5. Expansion: stairwell + storage + farm ---------------------
    # The stone dig itself moved to rule 2a3 (stone-supply): below
    # STONE_FLOOR at needs P2, in the safety net, with a held log
    # naming any block. Section 5 keeps the stairwell extension, the
    # food stockpile and the farm rule.
    # Stairwell extension (clothing-weave-reachability): when
    # the thread is stranded (reachable 0, total > 0) and the
    # fort still needs clothes, extend the entrance stairwell
    # one level per tick toward the cavern floor
    # (state["stairwell"] from the daemon's column probe).
    # Placed before the shallow dig so the strand wins the
    # expansion slot while it holds — the stone dig waits
    # behind it (one carve per tick); a fort with no strand
    # never sees this rule. The step is state-driven (the probe
    # reads the live column each tick), so a premature ok from
    # dig_to_completion cannot advance the stairwell past the
    # terrain: the probe re-names the same step until it carves.
    # The pick + able-miner guards are the shallow dig's (a
    # stairwell without a miner or a pick is a posted job nobody
    # claims). No pending abstention: dig_to_completion's LP-13
    # dedupe waits on an in-flight job, and a stuck designation
    # with no job is re-designated (which re-flags process_dig).
    # state, not s: s is the derived _summary (it carries the
    # stocks/units/buildings the rules read), and the daemon's
    # stairwell probe rides on the raw tick state.
    _stairwell = state.get("stairwell") \
        if isinstance(state, dict) else None
    if (has_s and isinstance(_stairwell, dict)
            and isinstance(_stairwell.get("next"), dict)
            and not _shelter_route_digging
            and _dig_allowed and not _no_pick_at_all
            and _clothing.get("available")
            and _clothing.get("thread_reachable_known")
            and (_clothing.get("thread_reachable") or 0) == 0
            and (_clothing.get("thread") or 0) > 0
            and sum((_clothing.get("need") or {}).values()) > 0):
        _step = _stairwell["next"]
        if not (all(isinstance(_step.get(_k), int)
                    and not isinstance(_step.get(_k), bool)
                    for _k in ("x", "y", "z"))
                and isinstance(_step.get("mode"), str)
                and _step.get("mode")):
            return out
        _sx, _sy, _sz = _step["x"], _step["y"], _step["z"]
        out.append(Decision(
            5, "expansion",
            f"extend the stairwell: carve {_step['mode']} "
            f"at ({_sx},{_sy},{_sz})",
            f"thread stranded — {(_clothing.get('thread') or 0)} "
            f"thread, 0 reachable from the loom, "
            f"{sum((_clothing.get('need') or {}).values())} "
            f"garments needed — extend the entrance stairwell "
            f"one level toward the cavern floor",
            "dig_to_completion",
            {"box": [_sx, _sy, _sz, _sx, _sy, _sz],
             "mode": _step["mode"],
             "surface_z": (dig_site.get("surface_z")
                           if isinstance(dig_site, dict) else None),
             "buildings": s["buildings"],
             "entrance": [_sx, _sy]},
            goal_key="expansion:stairwell"))

    return out


def _depot_decisions(s: dict[str, Any], depot_plan: Any
                     ) -> list[Decision]:
    """Trade depot build, shared decide()/net (RR3-5
    remainder4). A malformed plan is no decision (the
    isinstance gate; decide() raised on a non-dict plan
    before — the daemon derivation is the only producer)."""
    out: list[Decision] = []
    has_b = s["has_buildings"]
    # -- Trade depot (TRADING.md §8, depot track f32cb13) ----------
    # Lowest priority: a depot is infrastructure, never survival.
    # Fires only on a buildable plan from the daemon's derivation
    # (wagon-path probe + plan_depot) and only while no depot
    # exists. The site and material come from the plan, never from
    # the model — a model-supplied site would bypass the wagon
    # gates. A malformed plan is no decision, never a guessed
    # build; the plan's own refusals already say why it is not
    # buildable.
    if isinstance(depot_plan, dict) and has_b:
        _depot_exists = any(
            isinstance(b, dict) and b.get("type") == "TradeDepot"
            for b in s["buildings"])
        if depot_plan.get("buildable") and not _depot_exists:
            _site = depot_plan.get("site")
            _mat = depot_plan.get("material")
            _pos = _site.get("pos") if isinstance(_site, dict) else None
            _stock = _mat.get("stock") if isinstance(_mat, dict) else None
            if (isinstance(_pos, (list, tuple)) and len(_pos) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool) for v in _pos)
                    and isinstance(_stock, str) and _stock):
                _path = _site.get("wagon_path_length")
                _path_text = (f", wagon path {_path}"
                              if isinstance(_path, (int, float))
                              else "")
                out.append(Decision(
                    5, "needs", "build the trade depot",
                    f"depot plan buildable at {list(_pos)}{_path_text}, "
                    f"material {_stock} — no depot exists yet",
                    "build_depot",
                    {"pos": list(_pos), "material": _stock},
                    goal_key="trade:depot"))

    return out


def decide(state: dict[str, Any],
           events: Optional[list[dict[str, Any]]] = None,
           manager: Optional[bool] = None,
           broker: Optional[bool] = None,
           blocked: Optional[frozenset] = None,
           dig_site: Optional[dict[str, Any]] = None,
           sites: Optional[dict[str, Any]] = None,
           gather_box: Optional[tuple[int, ...]] = None,
           chop_box: Optional[tuple[int, ...]] = None,
           readiness: Optional[dict[str, Any]] = None,
           threat_sealed_doors: Optional[frozenset] = None,
           trends: Optional[dict[str, Any]] = None,
           ghost_name: Optional[str] = None,
           engraved_slabs: int = 0,
           slab_site: Optional[tuple[int, int, int]] = None,
           distress_sig: Optional[tuple] = None,
           distress_tick: Optional[int] = None,
           depot_plan: Optional[dict[str, Any]] = None,
           farm_plan: Optional[dict[Any, Any]] = None,
           logged_farm_fallow: Optional[Any] = None,
           eat_suspended: Optional[dict[int, set[int]]] = None,
           drink_suspended: Optional[dict[int, set[int]]] = None,
           construction_suspended: Optional[dict[int, Any]] = None,
           logged_suspended_constructions: Optional[Any] = None,
           suspended_reachable: Optional[Any] = None,
           deferred_first_seen: Optional[dict[str, int]] = None,
           now_tick: Optional[int] = None,
           deaths: Optional[list[dict[str, Any]]] = None,
           refuted_deaths: Any = None,
           hospital_step: Optional[dict[str, Any]] = None,
           hospital_zone_site: Optional[tuple[int, ...]] = None,
           fort_save_dir: str = "",
           animals: Optional[dict[str, Any]] = None,
           fishing: Optional[dict[str, Any]] = None
           ) -> list[Decision]:
    """Decide what to do next from one snapshot (+ recent events).

    ``manager`` overrides the noble read (the daemon passes the
    probe_nobles result; None means "unknown — do not decide on
    nobles this tick"). ``broker`` is the same tri-state for the
    TRADE noble: False plus an existing trade depot appoints a
    broker (R2-5); True/None, or no depot, is silence.
    ``blocked`` is the set of goal keys in backoff (the planner passes its failed goals): blocked decisions
    are dropped, and suppression rules ignore blocked goals — so a
    failed still build does not also block the carpenter and the dig
    that could unblock it. ``dig_site`` is the area-derived dig site
    (digging.derive_dig_site: {"stairs", "room"}); when None the
    planner does not dig — the hardcoded coordinates are gone, and
    digging blind is worse than not digging. ``sites`` is the
    area-derived site dict (sites.derive_sites: workshop_sites,
    farm_site, food_stockpile_box); when None the
    planner does NOT build — the stale Athelunol z=42 constants
    (WORKSHOP_SITES etc.) were removed as the fallback 2026-11-26:
    area-derived sites are the source, and building blind at z=42
    on the wrong fort is worse than not building. The daemon adds
    ``underground_farm_site`` (a verified farm_plot rect in the dug
    room, or None) for the plump-helmet staple plot, and
    ``bed_sites`` (verified 1x1 furniture sites, subtype "bed",
    from placement.find_sites — the bed rule proposes only those,
    never a blind grid tile). Callers that need build decisions
    (the offline tests) pass explicit sites.
    ``gather_box`` is the shrub-probed gather box (the daemon
    derives it, like the dig site); when None the planner does not
    gather — no fallback to a stale box (LP-4: the old GATHER_BOX
    fallback designated the wrong fort at z42). ``chop_box`` is
    the tree-probed chop box (daemon _derive_chop_box, derived
    only while wood is below WOOD_FLOOR); when None the wood
    rule logs the held felling instead of guessing a box. ``readiness`` is the
    (military._readiness_block shape: squads, forge, sealable,
    traps, weapons/armor stocked); None means "unknown, never
    zero". The daemon derives the seal half from the buildings
    collect (military.readiness_from_state) and passes it, so
    on the live path a critical unwinnable threat with an
    unlocked door seals (lock_door) instead of holding; a
    direct caller passing None still gets hold_paused only.
    ``threat_sealed_doors`` is the set of door building ids the
    invasion response itself locked (the Planner maintains it
    from lock/unlock outcomes); when the map is clear of
    hostiles, decide() re-opens exactly those doors that still
    read locked. None means none sealed.
    ``logged_suspended_constructions`` is the set of
    game-suspended construction job ids rule 1e3 already logged
    (VG-35b; the Planner holds it, pruned each tick to jobs
    still suspended) — None means none logged.
    ``suspended_reachable`` is the set of game-suspended
    construction job ids a reachability probe says a path
    exists to again (VG-35b rule 1e3's resume gate) — None
    means unknown, so no resume fires.
    ``deferred_first_seen`` is the Planner's first-seen map
    (throughput step E: goal_key -> absolute game tick first
    seen deferred) and ``now_tick`` the current absolute game
    tick — together they age deferred decisions in the sort
    (throughput step B): a decision deferred N game ticks
    runs N // 5 priority steps hotter, floored at 1. Both
    None means no aging — the sort is by static priority.
    ``deaths`` is the Store's diagnosed deaths
    (``store.deaths()``: unit_id / tick / cause / history_ref)
    and ``refuted_deaths`` the Journal's durable refutations
    (``death_backfill.journal_refuted_deaths``: (unit_id, tick)
    -> sample_tick, or a set of such pairs) — both threaded by
    the daemon, both read only by rule 2d (R3-P2-2) through
    :func:`recent_death_needs`. A missing pair means no death
    rule this tick, never a raise. ``fort_save_dir`` is the
    loaded save-dir name the deaths are filtered against (the
    daemon's resolved save dir); '' means unknown — the year
    filter alone applies, as before.
    ``hospital_step`` is the daemon's one next hospital step
    (survival.hospital_next_step over hospital.hospital_summary)
    and ``hospital_zone_site`` the verified zone site for it —
    (x, y, z) for a 5x5 zone, or (x, y, z, width, height) when
    the daemon's underground search fell back to 3x3 — both read
    only by rule 2e (R2-11). The step is
    validated here, never trusted: a create_zone step without
    a verified site and a labor_toggle step without a unit
    degrade to a held log naming the missing piece, never a
    blind build or a toggle on nobody. A missing step means
    no hospital rule this tick, never a raise.
    ``farm_plan`` is the daemon's season plan
    (farm_plan.compute_season_plan: {plot_id: {"plant": raw |
    None, "why": str}}), threaded in by the daemon's tick — the
    farm rule plants the plan's crop for a plot, with the plan's
    why, so the suggestion is the same crop the farm task plants
    (one source of truth, in farm_plan.py — the rule carries no
    ranking of its own). A plan entry with no plant is a named
    fallow: the rule logs it (action "log", goal_key
    "needs:farm-fallow") with the plan's reason instead of
    guessing a crop. ``animals`` is the daemon's normalised
    probe_animals payload (animals.normalize_probe output) for
    rule 2b3 (animal_planner.animal_decisions: pasture / milk /
    slaughter routes); None or malformed is silence, never a
    guessed herd. ``logged_farm_fallow`` is the Planner's set
    of (plot_id, why) pairs already journaled (rule 1e3's shape):
    a fallow already logged stays silent until its reason
    changes. None for either means no plan on hand — the rule
    then only names the need ("plant the season plan's crop")
    and defers to the farm task, never a seed-count guess.
    Returns decisions sorted by (effective priority, domain
    rank), threat first at equal priority.
    """
    s = _summary(state)
    # VG-14: the ghost name for the slab route comes from the
    # daemon's cache (decide's ghost_name), or — when decide()
    # is called without it — from the state's own structural
    # ghosts list (units.ghosts, VG-14 collect). One effective
    # name, so the last-dwarf-insane branch (1d2) and rule 4a
    # never disagree about whether a ghost is known.
    ghost_name = _effective_ghost_name(s, ghost_name)
    # LP-21: the dig-HELD log is decoupled from the dig site (§5):
    # stone 0 with no miner able to dig logs the hold even when
    # dig_site is None — the hold is about the miner, not the site.
    # The dig action itself still needs a site; only the log is
    # decoupled.
    # LP-13: trend data (Store burn/days-left, threaded from the
    # daemon) parsed once; the trend rules and the labor extension
    # below share it. A missing trend abstains everywhere — unknown
    # is never read as safe or critical, and the level rules still
    # run. parse_trends is idempotent, so passing the parsed dict
    # into trend_survival_actions (which re-parses) is safe.
    from .survival import parse_trends
    _trends = parse_trends(trends)
    # R2-19 clothing (CLOTHING.md §7/§8): the coverage/counts/
    # floor summary for the production rules in section 4.
    # Unavailable (a missing stocks or units section) reads as
    # no clothing rules this tick, never as an empty fort.
    from .clothing import compute_clothing as _compute_clothing
    _clothing = _compute_clothing(state)
    # R3-P2-2: the death diagnoses, parsed once for rule 2d.
    # The clock is the state's absolute tick (the now_tick
    # param is the fallback when the state clock is
    # unparseable); a missing clock means recent_death_needs
    # abstains — unknown is never read as recent.
    _now_abs = absolute_tick_from_state(state)
    if _now_abs is None and type(now_tick) is int:
        _now_abs = now_tick
    _death_needs = recent_death_needs(deaths, refuted_deaths,
                                      _now_abs, s["year"],
                                      fort_save_dir)
    decisions: list[Decision] = []
    events = events or []
    blocked = blocked or frozenset()
    # The sites: the daemon's area-derived ones when provided. When
    # sites is None (or a key is missing) the planner does NOT build
    # — no fallback to the stale Athelunol z=42 constants (removed
    # 2026-11-26). An empty workshop_sites list means "no free site";
    # an empty bed_sites list (or a None farm_site / food_box) means
    # "no site". The build rules below guard on these, so a missing
    # site skips the build instead of crashing or building blind.
    if sites is None:
        workshop_sites: list[tuple[int, int, int]] = []
        bed_sites: list[tuple[int, int, int]] = []
        well_sites: list[tuple[int, int, int]] = []
        pump_sites: list[dict[str, Any]] = []
        farm_site = None
        food_box = None
        wood_box = None
        stone_box = None
    else:
        workshop_sites = sites.get("workshop_sites") or []
        bed_sites = _bed_sites(sites.get("bed_sites"))
        well_sites = _bed_sites(sites.get("well_sites"))
        # Pump sites are dicts (pos + flow direction + depths,
        # probe_pump_site.lua scan); pumps._valid_site is the
        # validator, malformed entries drop here.
        from .pumps import _valid_site as _pump_site_ok
        _raw_pump_sites = sites.get("pump_sites")
        if not isinstance(_raw_pump_sites, list):
            _raw_pump_sites = []
        pump_sites = [v for v in (_pump_site_ok(e) for e in
                                  _raw_pump_sites)
                      if v is not None]
        farm_site = sites.get("farm_site")
        food_box = sites.get("food_stockpile_box")
        wood_box = sites.get("wood_stockpile_box")
        stone_box = (sites.get("stone_stockpile_boxes")
                     or sites.get("stone_stockpile_box"))
    gather = gather_box

    def _blocked(key: str) -> bool:
        return key in blocked

    # Section gates (see _summary): a rule that needs a section
    # skips when that section is absent. "Unknown" is never read as
    # "zero" or "none" — that is how the fort ended up with three
    # carpenters.
    has_b = s["has_buildings"]
    has_s = s["has_stocks"]
    has_u = s["has_units"]
    # VG-17: the eat-now number (edible raw + prepared meals) is
    # what the survival food rules read — never the legacy food
    # total (see _summary). The trend rules still read the
    # food_units burn rate; that is deliberate (see
    # INTEGRATION-VG17.md).
    eat_now = s["eat_now"]
    # Unknown stock levels (see _stock_int): a malformed or
    # missing drink/food/eat_now is None, never 0 — unknown is
    # never read as a critical shortage, so the level rules below
    # fire only on a real int level. The *_txt forms render the
    # level in reasons without ever printing "Noneu".
    _drink = s["drink"]
    _drink_crit = _drink is not None and _drink <= DRINK_CRITICAL
    _eat_crit = eat_now is not None and eat_now <= FOOD_CRITICAL
    _drink_txt = f"{_drink}u" if _drink is not None else "unknown"
    _eat_txt = (f"{eat_now}u" if eat_now is not None else "unknown")
    _food_txt = f"{s['food']}u" if s["food"] is not None else "unknown"
    _wood_txt = f"{s['wood']}u" if s["wood"] is not None else "unknown"
    _stone_txt = (f"{s['stone']}u"
                  if s["stone"] is not None else "unknown")

    # -- 1. Threats (safety) -------------------------------------------
    # Shared _threat_decisions (safety-net-threat): decide()
    # runs it whole; the safety net carries its actionable
    # half on model ticks. The sealable-shelter route keeps
    # its 1e position below.
    decisions.extend(_threat_decisions(
        state, s, readiness=readiness,
        threat_sealed_doors=threat_sealed_doors))

    # -- 1b. Labor (survival hands) --------------------------------------
    # LP-3, 2026-11-29: when drink or food is critical, the fort
    # needs hands on gathering, farming, brewing and cooking — and
    # the embark labor map can leave exactly one dwarf able to do
    # all of it (live: Mestthos alone held HERBALIST + PLANT + COOK
    # + BREWER while 14 citizens starved and the only gatherer
    # walked 90 tiles per shrub). labor_toggle exists, is in
    # ACTIONS, and verifies with a read-back, but no rule ever
    # called it — the journal holds zero labor_toggle decisions.
    # Enable the missing labors on idle adult citizens: never
    # children, never strip a labor, one toggle per tick. The
    # goal_key carries the unit id so a failed toggle backs off
    # only that dwarf, never the labor for everyone. A citizen
    # without a labors list is skipped (fail closed: unknown
    # labors are never read as "lacks it").
    # LP-13: the same critical condition, extended by the trend —
    # hands get enabled before the level hits 5, when the trend
    # says the stock has 7 days or fewer left.
    _drink_days = (_trends.get("drink") or {}).get("days_left")
    decisions.extend(_survival_labor_decisions(s, _trends))

    # -- 1c. Labor (miner) --------------------------------------------
    # LP-13, 2026-11-29 (live, decision 1048): the deep down-stair
    # designation spawned Dig job 5430 but no dwarf could work it —
    # the fort's miners are all dead and no living citizen holds
    # MINE, so the job sat for the whole 180s dig wait. A dig with
    # no miner is a designation that never completes. When a dig is
    # planned (dig_site present) and fewer than two citizens hold
    # MINE, enable it on an idle adult (same candidate order as 1b:
    # idle first, then peasants, then lowest id; never children,
    # never strip a labor). Want is TWO, not one: live 2026-11-29,
    # Kogan held MINE alone for an hour without mining (wandering
    # the hills, stressed) while Logem — the dwarf actually taking
    # jobs — lacked it; in a two-adult fort a single miner is a
    # single point of failure. One toggle per tick; the goal_key
    # carries the unit id so a failed toggle backs off only that
    # dwarf. The labor token is MINE (unit_labors[1]), not MINER.
    decisions.extend(_miner_labor_decisions(s, dig_site))

    # Shared reads for the survival rules (LP-21: rule 1d runs
    # before rules 2/2b, so these live here, not inside them).
    stills = _workshops(s, "Still")
    still = stills[0] if stills else None

    # -- Stone-dig gates (ghost-slab-stone-zero, chain) ------------
    # Rule 1d2's slab diagnosis, rule 4a's slab stone-0 step and
    # rule 5's expansion dig share these gates (an able miner, a
    # pick in play) and the §5 dig plan — they read only the
    # summary, so they are computed once here instead of once
    # per rule, and up here because 1d2 sits above 4a. The
    # single definition is stone_dig.dig_gate (the assembler
    # suggestion uses the same one). The §5 hold logs (LP-stress
    # / LP-21 / the 2026-12-02 no-pick hold) stay in §5, where
    # the drink check reads the decisions so far.
    from .stone_dig import dig_gate as _dig_gate_fn
    _gate = _dig_gate_fn(s, dig_site)
    _dig_allowed = _gate["allowed"]
    _dig_hold_reason = _gate["hold_reason"]
    _no_pick_at_all = _gate["no_pick"]
    _slab_dig_plan = _gate["plan"]
    _slab_dig_ready = _gate["ready"]

    # -- 1e. Sealable shelter route (Zokunthob follow-up) --------
    # Build the seal before any siege: stair, doorway, offset
    # room, door, underground Shelter burrow — one P2 threat
    # step per tick, regardless of stone stock (the §5 dig's
    # stone-0 gate is how the fort stayed a doorless camp).
    # §5's digs stand down while this route digs, so the 7x7
    # stone room never opens a walk-around beside the doorway.
    _shelter_route = _sealable_shelter_decision(
        state, s, dig_site, _no_pick_at_all)
    if _route_held_by_alert(state, _shelter_route):
        # Alert up: route work outside the burrow is never
        # claimed (see _route_held_by_alert); it resumes at
        # stand-down. Burrow create/retarget still fire.
        _shelter_route = None
    if _shelter_route is not None:
        decisions.append(_shelter_route)
    _shelter_route_digging = (
        _shelter_route is not None
        and _shelter_route.action == "dig_to_completion")

    # -- 1d2. Survival: last dwarf insane (VG-14, LP-23) ---------
    # Shared _last_dwarf_insane_decisions (RR3-5
    # remainder2): decide() runs it whole; the safety net
    # carries the diagnosis log on model ticks.
    _living = [c for c in s["citizen_list"] if isinstance(c, dict)]
    _last_dwarf_insane = (
        len(_living) == 1 and _is_mood_insane(_living[0]))
    decisions.extend(_last_dwarf_insane_decisions(
        s, ghost_name, workshop_sites, engraved_slabs,
        slab_site, _slab_dig_plan, _slab_dig_ready,
        _dig_hold_reason, _no_pick_at_all))

    # -- 1e0. LP-26 imminent-break guard ---------------------------
    # Shared _break_guard_decisions (RR3-5 remainder2).
    _guard_reason, _guard_rows = _break_guard_decisions(s, events)
    decisions.extend(_guard_rows)

    # -- 1d. Survival: no able worker (LP-21) -----------------------
    # Shared _no_able_worker_decisions (RR3-5 remainder2):
    # decide() runs it whole; the net carries it at P1 on
    # model ticks. _citizens_present stays defined here —
    # rules below read it.
    _citizens_present = [c for c in s["citizen_list"]
                         if isinstance(c, dict)]
    decisions.extend(_no_able_worker_decisions(
        s, gather, manager, decisions))

    # -- 1e. Survival: eat boundary (VG-23, widened VG-29) ----------
    # Eat fires ONLY at job boundaries (VG-18: Logem starved to
    # berserk at hunger 50885 across a PickupEquipment chain, but
    # ate at once when idle at ~39.7k) — so a hungry dwarf stuck
    # mid-long-job never gets a boundary in time. This rule
    # CREATES one: it suspends his current long job once hunger
    # crosses the safety line (survival.HUNGER_EAT_SUSPEND, 30000
    # — well below the ~39.7k eat threshold and the 50885 berserk
    # point), so he goes idle and Eat fires — and re-suspends
    # each NEW long job he takes at the boundary the first suspend
    # creates (chain gap, live 2026-12-06: Mestthos chained
    # gathers to hunger 44722 past a single suspend), so he stays
    # idle until Eat fires; after the meal it resumes ALL of the
    # jobs it suspended (the Planner holds the unit -> SET of jobs
    # map, VG-35 shape, and threads it in as ``eat_suspended`` —
    # decide() cannot tell our suspension from the game's from
    # state alone, so without the map there is no resume
    # decision). Suspended types are
    # the VG-29 allowlist (survival.EAT_SUSPENDABLE_JOBS):
    # PickupEquipment (proven live, ~5000 ticks per job, chained)
    # and GatherPlants (proven live, ~14000 ticks — VG-29), plus
    # the hauling family and StoreItemInStockpile (pure
    # walk-carry-drop, trivially resumable); need jobs
    # (Eat/Drink/Drink2/Sleep) and hospital jobs (GiveWater/
    # RecoverWounded) are never suspended, and the rule does not
    # fire without food in stock, for an insane citizen, or when
    # the last dwarf is insane (1d2 above — food cannot save a
    # dwarf who will not eat).
    decisions.extend(_boundary_decisions(
        s, eat_suspended=eat_suspended,
        drink_suspended=drink_suspended,
        construction_suspended=construction_suspended))

    # -- 1e2. Construction boundary (VG-34) -------------------------
    # Shared _construction_boundary_decisions (RR3-5
    # remainder2).
    decisions.extend(_construction_boundary_decisions(
        s, construction_suspended=construction_suspended,
        eat_suspended=eat_suspended,
        drink_suspended=drink_suspended))

    # -- 1e3. Game-suspended construction (VG-35b) ------------------
    # Shared _suspended_construction_decisions (RR3-5
    # remainder2).
    decisions.extend(_suspended_construction_decisions(
        s,
        logged_suspended_constructions=
        logged_suspended_constructions,
        suspended_reachable=suspended_reachable))

    # -- 1f/1g. Stress relief: craft + cooked meal (LP-26) ---------
    # A citizen whose CraftObject / EatGoodMeal need is deeply
    # unmet (focus <= -20000 — live Logem: -70330 / -28132) gets
    # the relief, one step at a time: enable the construction
    # labor for the build material (VG-33), build the
    # craftsdwarf's workshop / the kitchen (LP-26 stress fix:
    # the meal route owns the kitchen build while the need is
    # deeply unmet, stone or wood), enable the relief labor,
    # queue one craft / one meal batch. Priority 4 (production
    # urgency, needs domain): below the survival rules (1-3) and
    # the slab make/engrave (3) — the battering ghost is the
    # proximate trigger, the craft/meal is the slow relief —
    # and the steps gate on the need, the workshop, the labor,
    # the material, and an empty queue, so a tick with no deeply
    # unmet need stays silent. The LP-26 guard (1e0) boosts
    # these steps to priority 1 on a break-imminent tick, so
    # they take the 2-action budget ahead of brew/gather.
    # The labor steps are the STRESS.md §2.5 relief
    # exception: STONE_CRAFT / COOK on a category-0 dwarf,
    # because the labor IS the relief and the sole citizen could
    # otherwise never work the job — plus the construction labor
    # (CARPENTER / MASON) as a second, separate toggle scoped to
    # the workshop build. VG-55: that toggle is NOT required to
    # build (no labor gates ConstructBuilding uptake); it is
    # retained as a sequencing step so the live-proved relief
    # flow is not rewired, and the build would proceed without
    # it. Gated on not-_last_dwarf_insane like rules 2/2b: an
    # insane dwarf will not craft or eat, and the slab route (4a)
    # remains the lever there.
    if not _last_dwarf_insane:
        from .stress_relief import cook_step as _cook_step_fn
        from .stress_relief import craft_step as _craft_step_fn
        for _relief in (_craft_step_fn(s, workshop_sites),
                        _cook_step_fn(s, workshop_sites,
                                      manager=manager)):
            if _relief is None:
                continue
            if _blocked(_relief.get("goal_key") or ""):
                continue
            _relief_kwargs = dict(_relief["kwargs"])
            if _relief["action"] == "build_workshop":
                # First free workshop site (no site, no build).
                _site = _first_free_site(workshop_sites, decisions)
                if _site is None:
                    continue
                _relief_kwargs["pos"] = list(_site)
            # LP-26 guard: when a break is imminent the relief
            # steps run first (priority 1), ahead of brew/gather.
            decisions.append(Decision(
                1 if _guard_reason is not None
                else _relief["priority"], _relief["domain"],
                _relief["decision"], _relief["reason"],
                _relief["action"], _relief_kwargs,
                goal_key=_relief["goal_key"]))

    # -- 1h. Breaking dwarf: meeting area (Socialize relief) ----
    # A sane category-0 or category-1 dwarf whose Socialize need
    # is deeply unmet (focus <= -20000) gets a meeting area:
    # category 1 is the early band (Fikod Mistêmseng was highly
    # stressed for a week before he tipped into raving; by
    # category 0 he was already unreachable), so the rule fires
    # while the dwarf is still sane and reachable. Idle dwarves
    # congregate and socialize in one (DF wiki Zone), and the
    # fort has no other Socialize route — the embark wagon is
    # the only meeting area a fort starts with, and it is long
    # gone on an established fort. One 3x3 zone at the first
    # free site (a probe-verified workshop origin; a zone is
    # abstract, it exists at once, no construction job). The
    # step reads the zone_kind the buildings collect now emits,
    # so once a meeting area exists the rule goes silent and
    # never orders a second one. Gated on
    # not-_last_dwarf_insane like 1f/1g: an insane dwarf will
    # not socialize, and the slab route (4a) remains the lever
    # there. Priority 2, needs domain — the same urgency as
    # the labor rules, below the survival rules. The step also
    # runs on model ticks through the safety net
    # (_safety_net_decisions): under decider llm the rule
    # engine alone only runs when the model fails, and S2 shows
    # this rule then never fires.
    if not _last_dwarf_insane:
        from .idle import meeting_area_step as _meeting_step_fn
        _meeting = _meeting_step_fn(
            s, _first_free_site(workshop_sites, decisions))
        if _meeting is not None:
            decisions.append(Decision(
                _meeting["priority"], _meeting["domain"],
                _meeting["decision"], _meeting["reason"],
                _meeting["action"], _meeting["kwargs"],
                goal_key=_meeting["goal_key"]))

    # -- 1h2. Breaking dwarf: labor strip (VG-49) -------------
    # LP-26/VG-49: the relief lever executable on a
    # non-working dwarf. Craft/meal/slab (1f/1g/4a) queue
    # work jobs a category-0 dwarf never claims; toggling
    # his non-relief labors off (idle.labor_strip_step) is
    # instant, needs nothing from him, and stops his held
    # labors reading holder wants as met while queued work
    # sits handless. The LP-26 guard boosts it to priority
    # 1 on a break-imminent tick like 1f/1g. Also rides the
    # safety net.
    if not _last_dwarf_insane:
        from .idle import labor_strip_step as _strip_step_fn
        _strip = _strip_step_fn(s)
        if _strip is not None \
                and not _blocked(_strip["goal_key"]):
            decisions.append(Decision(
                1 if _guard_reason is not None
                else _strip["priority"], _strip["domain"],
                _strip["decision"], _strip["reason"],
                _strip["action"], _strip["kwargs"],
                goal_key=_strip["goal_key"]))

    # -- 1i. Idle hands: assign idle dwarves to waiting work ----
    # S2 live (2026-12-03): 22 of 25 dwarves idle while the
    # fort stays alive — the model keeps the fort alive but
    # does not develop it, and no rule assigns hands to work
    # that is already queued. When mass idleness holds (idle
    # .mass_idleness: >= 5 workable idle adults, >= half the
    # workable adults), the largest waiting job type whose
    # labor is short of its want gets one toggle on the best
    # idle workable adult — an idle dwarf does not pick up a
    # job he holds no labor for, so the toggle IS the
    # assignment. One toggle per tick; the goal key carries the
    # unit id so a failed toggle backs off only that dwarf.
    # The step never queues new work: queueing is the model's
    # job (the mass-idleness attention item names what to
    # queue) and the survival rules' job when drink/food run
    # low. Ungated on _last_dwarf_insane, unlike 1f/1g: the
    # step targets sane idle dwarves, and in the 1d2 state the
    # workable pool is empty so it stays silent anyway. The
    # step also runs on model ticks through the safety net
    # (_safety_net_decisions): under decider llm the rule
    # engine alone only runs when the model fails, and S2 shows
    # this rule then never fires.
    from .idle import idle_hands_step as _idle_step_fn
    _idle_step = _idle_step_fn(s)
    if _idle_step is not None:
        decisions.append(Decision(
            _idle_step["priority"], _idle_step["domain"],
            _idle_step["decision"], _idle_step["reason"],
            _idle_step["action"], _idle_step["kwargs"],
            goal_key=_idle_step["goal_key"]))

    # -- 2. Survival: drink --------------------------------------------
    # VG-14: gated on not-_last_dwarf_insane (1d2 above) — brewing
    # or gathering for a dwarf who will not drink is the same
    # ghost-aimed waste as 1d's gather.
    decisions.extend(_drink_decisions(
        s, gather, workshop_sites, decisions))

    # -- 2a2. Survival: wood supply (wood-supply) ----------------------
    # Wood is the drink chain's other input (barrels) plus beds,
    # doors and the shelter wall, and no rule ever felled a tree:
    # designate_chop existed but only the model emitted it, so
    # the brew-warn proof ended at 1u wood with barrel making
    # stalled. Below WOOD_FLOOR the supply steps (CUTWOOD toggle,
    # designate_chop on the daemon's tree box, wood stockpile,
    # HAUL_WOOD recovery) run at needs P2 in parallel with the
    # drink chain, and ride the safety net so a model tick
    # cannot starve them. Gated like the drink rule on
    # not-_last_dwarf_insane.
    if not _last_dwarf_insane:
        from .wood_supply import wood_supply_steps as _wood_steps
        for _wstep in _wood_steps(s, chop_box, wood_box,
                                  food_box=food_box):
            if _wstep["goal_key"] in blocked:
                continue
            decisions.append(Decision(
                _wstep["priority"], _wstep["domain"],
                _wstep["decision"], _wstep["reason"],
                _wstep["action"], dict(_wstep["kwargs"]),
                goal_key=_wstep["goal_key"]))

    # -- 2a2b. Survival: barrel supply (barrel-throughput) ------------
    # Standing empty-barrel floor, not gated on the drink
    # level: the warn/critical/trend branches above only top
    # barrels up when drink is already low, so at drink 331u
    # model brew batches drained the empties to 0 and brewing
    # blocked with plants/wood/carpenter idle (live decisions
    # 973/980/989). Like wood/stone supply this stands in
    # parallel and rides the safety net. Skipped when a drink
    # branch already emitted the barrel step this tick (the
    # critical P1 copy outranks this P2 one) or the goal is in
    # failure backoff.
    if (has_s and has_b and not _last_dwarf_insane
            and "drink:barrels" not in blocked
            and not any(d.goal_key.startswith("drink:barrels")
                        for d in decisions)):
        decisions.extend(d for d in _barrel_supply_steps(
            s, decisions, workshop_sites)
            if d.goal_key not in blocked)

    # -- 2a3. Survival: stone supply (stone-supply) -------------------
    # Stone is the mason/smelter/forge/wood-furnace/slab input,
    # and the old §5 dig fired only at stone exactly 0, at
    # expansion P5, suppressed by any drink decision, on rule
    # ticks only — live decisions 900/901 stone 0 blocking those
    # builds while the model improvised a dig. Below
    # STONE_FLOOR the supply steps (MINE toggle, the §5 dig plan
    # at needs P2, stone stockpile, HAUL_STONE recovery) run in
    # parallel with the drink/wood chains and ride the safety
    # net so a model tick cannot starve them. The dig stands
    # down while the shelter route digs. Last-dwarf-insane: only
    # the held log survives (LP-21 — the hold is the signal; no
    # dig or toggle for a dwarf who takes no orders).
    from .stone_supply import stone_supply_steps as _stone_steps
    _claimed_pile_pos = [
        tuple(d.kwargs["pos"]) for d in decisions
        if d.action == "create_stockpile"
        and isinstance(d.kwargs, dict)
        and isinstance(d.kwargs.get("pos"), (list, tuple))
        and len(d.kwargs["pos"]) == 3]
    for _sstep in _stone_steps(
            s, dig_site, stone_box, food_box=food_box,
            wood_box=wood_box,
            claimed_stockpile_pos=_claimed_pile_pos,
            shelter_digging=_shelter_route_digging):
        if _sstep["goal_key"] in blocked:
            continue
        if _last_dwarf_insane and _sstep["action"] != "log":
            continue
        # One labor toggle per tick: rules 1b/1c already
        # toggled — the stone toggle waits a tick.
        if _sstep["action"] == "labor_toggle" and any(
                d.action == "labor_toggle" for d in decisions):
            continue
        decisions.append(Decision(
            _sstep["priority"], _sstep["domain"],
            _sstep["decision"], _sstep["reason"],
            _sstep["action"], dict(_sstep["kwargs"]),
            goal_key=_sstep["goal_key"]))

    # -- 2b. Survival: food --------------------------------------------
    # VG-14: gated on not-_last_dwarf_insane (1d2 above), as rule 2.
    # VG-17: the level is the eat-now number (edible raw +
    # prepared meals), not the legacy food total — a fort sitting
    # on 300 inedible plants and 2 edible units IS in a food
    # crisis, and a fort sitting on 329 fruit is NOT.
    # VG-53: cook-or-gather, not cook-instead-of-gather. The old
    # shape took the cook branch whenever a kitchen existed and
    # the gather branch ONLY when there was no kitchen, so a
    # built kitchen starved the fort at food 0: the cook failed
    # fast every tick (Udibendok 239-11-03: cook x2 "need 4 in
    # total (2 distinct food stacks each), have 0") and the
    # gather never fired. The cook now gates on _cook_affordable
    # (and its count is capped at it, the VG-47 brew shape) and
    # the gather fires whenever no meal is in flight and there
    # is nothing to cook with — or the cook is held for want of
    # a manager — kitchen or not. A meal already in flight (a
    # queued PrepareMeal job or a pending manager order) stays
    # silent; a kitchen with nothing to cook and no gather box
    # logs the block by name (food:gather:held) instead of
    # leaving the tick empty while the fort starves.
    decisions.extend(_food_decisions(s, gather, manager))

    # -- 2b3. Animal routes: shared
    # _animal_route_decisions (RR3-5 remainder3).
    decisions.extend(_animal_route_decisions(
        s, animals, sites, workshop_sites, decisions,
        _last_dwarf_insane))

    # -- 2b3b. Fertilizer: shared
    # _fertilizer_route_decisions (RR3-5 remainder3).
    decisions.extend(_fertilizer_route_decisions(
        s, workshop_sites, decisions, _last_dwarf_insane,
        manager=manager))

    # -- 2b4. Fishing route: shared
    # _fishing_route_decisions (RR3-5 remainder3).
    decisions.extend(_fishing_route_decisions(
        s, fishing, workshop_sites, decisions,
        _last_dwarf_insane))

    # -- 2b1. Kitchen exclusions: shared
    # _kitchen_exclusion_decisions (RR3-5 remainder3).
    decisions.extend(_kitchen_exclusion_decisions(
        s, gather, _last_dwarf_insane))

    # -- 2b2/2d/2c/2e. Trends, death diagnoses, distress,
    # hospital (shared decide()/safety-net, RR3-5 remainder):
    # the blocks live in _trend_decisions / _death_decisions /
    # _distress_decisions / _hospital_decisions above decide(),
    # verbatim; decide() runs them whole (held logs journaled,
    # death escalation re-keys this list in place), the net
    # carries their actionable rows on model ticks.
    decisions.extend(_trend_decisions(
        s, _trends, gather, workshop_sites, decisions,
        manager=manager))
    decisions.extend(_death_decisions(
        s, _death_needs, _now_abs, gather, workshop_sites,
        decisions, manager=manager))
    decisions.extend(_distress_decisions(
        s, distress_sig, distress_tick))
    decisions.extend(_hospital_decisions(
        hospital_step, hospital_zone_site, blocked))

    # -- 2f. Strange mood: shared _mood_decisions
    # (RR3-5 remainder3).
    decisions.extend(_mood_decisions(
        state, s, workshop_sites, decisions))

    # -- 2g. Justice: shared _justice_decisions
    # (RR3-5 remainder3).
    decisions.extend(_justice_decisions(state, s, manager))

    # -- 3. Nobles (manager gates all manager orders) -------------------
    if manager is False:
        _appoint = _manager_appoint_decision(s["citizen_list"])
        if _appoint is not None:
            decisions.append(_appoint)
        else:
            # No sane candidate: every working citizen is insane
            # (or none is working) — the appointment must NOT
            # open the chooser at all. Fail fast with a named
            # reason instead of advancing 21 times and leaving
            # the Appoint screen open (see _manager_appoint_decision).
            _working = [c for c in s["citizen_list"]
                        if isinstance(c, dict)
                        and c.get("profession")
                        not in _NONWORKING_PROFESSIONS]
            _first = _working[0] if _working else None
            if _first is not None:
                _names = ", ".join(
                    f"{c.get('name')} ({_insane_mood_label(c)})"
                    for c in _working)
                _detail = ("no manager appointed — no sane candidate: "
                           f"{_names} — insane dwarves never appear in "
                           "the appoint chooser, so no appointment is "
                           "attempted")
                decisions.append(Decision(
                    2, "nobles", "appoint a manager",
                    _detail, "log", {"message": _detail},
                    goal_key="nobles:manager"))

    # -- 3b. Broker (R2-5: the trade route's missing appoint) ----------
    # Fires only on a known-absent broker AND a depot the
    # buildings collect can see. No depot: nothing to trade at,
    # no appoint. Unknown broker (probe failed): silence, never
    # a guessed vacancy. No sane candidate: silence here (the
    # manager rule already logs that shape; a second log row
    # for the same empty chooser is spam).
    if broker is False and has_b and any(
            isinstance(b, dict) and b.get("type") == "TradeDepot"
            for b in s["buildings"]):
        _broker_appt = _broker_appoint_decision(s["citizen_list"])
        if _broker_appt is not None:
            decisions.append(_broker_appt)

    # -- 4. Production: shared _production_workshop_decisions
    # (RR3-5 remainder4).
    decisions.extend(_production_workshop_decisions(
        s, workshop_sites, decisions, blocked))
    # -- 4c. Clothing: shared _clothing_decisions (RR3-5
    # remainder4).
    decisions.extend(_clothing_decisions(
        state, s, workshop_sites, decisions, _clothing))
    # -- 4a. Memorial slab (LP-13) --------------------------------------
    # One step at a time (build mason -> make slab -> engrave ->
    # place). The module's mason-build step carries sites[0] as a
    # placeholder — the mason must NOT take [0] when a still is
    # still unbuilt (convention: [0]=still, [1]=carpenter,
    # [2]=kitchen), so the site is re-pinned here to the first
    # workshop site no earlier rule claimed this tick. No site,
    # no mason build. The ghost name arrives as state (live
    # observation / report / journal) — never hardcoded here.
    # The slab chain's stone-0 step (ghost-slab-stone-zero):
    # with stone 0 the chain digs for stone through the §5
    # plan (stone_dig.next_dig_plan — the same derivation
    # rule 5 uses, never re-derived here). The plan rides
    # in when the dig gates pass (an able miner, a pick in
    # play). There is deliberately NO drink yield here,
    # unlike §5's dig: the budgets are separate (survival
    # 2, other 1), so the dig cannot displace a drink
    # action — and live decision 1504 (the dig-ok1 dig)
    # shows the slab-chain dig proceeding with drink 19
    # < 20, while the §5 yield would suppress it for the
    # whole drink crisis. When the gates fail the chain
    # stays quiet and the §5 hold log names the blocker,
    # and when the gates pass but no plan can be named the
    # chain logs the diagnosis instead of going silent.
    from .slab import next_slab_step
    _slab = next_slab_step(
        s, ghost_name, s["jobs"], s["items_by_type"],
        workshop_sites, engraved_slabs=engraved_slabs,
        place_site=slab_site,
        exclude_professions=_NONWORKING_PROFESSIONS,
        dig_plan=_slab_dig_plan, dig_ready=_slab_dig_ready)
    if _slab is not None:
        _slab_kwargs = dict(_slab["kwargs"])
        if _slab["action"] == "build_workshop":
            _site = _first_free_site(workshop_sites, decisions)
            if _site is None:
                _slab = None
            else:
                _slab_kwargs["pos"] = list(_site)
        if _slab is not None:
            # LP-26 guard: when a break is imminent the slab
            # step runs first (priority 1) — laying the
            # battering ghost to rest is the trigger removal.
            decisions.append(Decision(
                1 if _guard_reason is not None
                else _slab["priority"], _slab["domain"],
                _slab["decision"], _slab["reason"],
                _slab["action"], _slab_kwargs,
                goal_key=_slab["goal_key"]))

    # -- 4a2. Corpse burial (G1 / VG-37) -------------------------------
    # Prevention half of the ghost system: slab rule 4a lays a
    # risen ghost to rest; this buries dead citizens before
    # they rise (live fort: 16 ghosts, 1 citizen). One step
    # per tick from burial.next_burial_step: enable a built
    # coffin for citizen burial -> HAUL_BODY labor -> place a
    # loose coffin at a verified bed site (1x1 furniture) ->
    # manager-order the shortfall -> named held log. Need is
    # min(dead citizens, loose corpses), never dead_count
    # alone (a buried unit stays in units.dead). Runs on
    # model ticks too via the safety net below.
    from .burial import next_burial_step as _burial_step_fn
    _burial_site = None
    for _cand in bed_sites:
        if not _site_occupied(s["buildings"], _cand):
            _burial_site = _cand
            break
    _burial = _burial_step_fn(
        s, place_site=_burial_site,
        exclude_professions=_NONWORKING_PROFESSIONS,
        manager=manager)
    if _burial is not None:
        decisions.append(Decision(
            _burial["priority"], _burial["domain"],
            _burial["decision"], _burial["reason"],
            _burial["action"], dict(_burial["kwargs"]),
            goal_key=_burial["goal_key"]))

    # -- 4a3. Well / water security (R2-12) ------------------------------
    # One step per tick from wells.next_well_step: components
    # (block/bucket/mechanism queue_job, chain manager order)
    # -> build_well at a daemon-verified site (open space over
    # water >=3/7, clear column; build_well re-verifies).
    # Urgent (drink warn / wounded) fires without a site as a
    # named held log; the proactive half waits for a site so
    # components are never spent on a fort with no water.
    from .wells import next_well_step as _well_step_fn
    _well_shops = {}
    for _kind, _sub in (("mason", "Masons"),
                        ("carpenter", "Carpenters"),
                        ("mechanic", "Mechanics")):
        _shop = _workshop(s, _sub)
        if _shop is not None and isinstance(_shop.get("id"), int):
            _well_shops[_kind] = _shop["id"]
    _well = _well_step_fn(
        s,
        well_site=(well_sites[0] if well_sites else None),
        workshops=_well_shops,
        workshop_site=_first_free_site(workshop_sites, decisions),
        manager=manager)
    if _well is not None and not _blocked(_well["goal_key"]):
        decisions.append(Decision(
            _well["priority"], _well["domain"],
            _well["decision"], _well["reason"],
            _well["action"], dict(_well["kwargs"]),
            goal_key=_well["goal_key"]))

    # -- 4a4. Pump / reservoir fill (R2-12 breadth) ----------------------
    # One step per tick from pumps.next_pump_step: components
    # (block mason, pipe/corkscrew carpenter) -> build_pump at
    # a daemon-verified reservoir-fill site (intake >=2/7
    # below, discharge over an open pit; build_pump
    # re-verifies). Only while no well and no pump exist, and
    # only at a verified site — the automatic route fills a
    # cistern, it never discharges onto a floor and never
    # starts pumping (operate_pump is a model decision).
    from .pumps import next_pump_step as _pump_step_fn
    _pump_shops = {}
    for _kind, _sub in (("mason", "Masons"),
                        ("carpenter", "Carpenters")):
        _shop = _workshop(s, _sub)
        if _shop is not None and isinstance(_shop.get("id"), int):
            _pump_shops[_kind] = _shop["id"]
    _pump = _pump_step_fn(
        s,
        pump_site=(pump_sites[0] if pump_sites else None),
        workshops=_pump_shops,
        workshop_site=_first_free_site(workshop_sites, decisions))
    if _pump is not None and not _blocked(_pump["goal_key"]):
        decisions.append(Decision(
            _pump["priority"], _pump["domain"],
            _pump["decision"], _pump["reason"],
            _pump["action"], dict(_pump["kwargs"]),
            goal_key=_pump["goal_key"]))

    # -- 4b. Beds: shared _bed_decisions (RR3-5 remainder4).
    decisions.extend(_bed_decisions(s, bed_sites, decisions))
    # -- 4d. Industries: shared _industry_decisions (RR3-5
    # remainder4).
    decisions.extend(_industry_decisions(
        state, s, workshop_sites, decisions, manager=manager))
    # -- 5. Expansion: stairwell + storage + farm ---------------------
    # Stairwell extension: shared _expansion_dig_decisions
    # (RR3-5 remainder4).
    decisions.extend(_expansion_dig_decisions(
        state, s, dig_site, _clothing,
        _shelter_route_digging, _dig_allowed,
        _no_pick_at_all))
    # Food storage (food-buffer-rot): survival needs P2 via the
    # shared step (see food_stockpile_decision for the live
    # evidence — the expansion-P5 shape deferred 6/6 proposals
    # and never executed, so gathered food rotted on the
    # ground). Programmatic stockpile (create_stockpile,
    # constructBuilding abstract=true) — the ui:create_stockpile
    # keystroke route is forbidden for game actions. The box is
    # the verified 5x5 stockpile site from the daemon's
    # placement cache. No verified site = a held log naming the
    # blocker, never silence (the gather-held shape); the
    # safety net carries the action half on model ticks.
    if not _last_dwarf_insane:
        _stockpile_step = food_stockpile_decision(s, food_box)
        if _stockpile_step is not None:
            decisions.append(_stockpile_step)
        elif (has_b and s.get("food_stockpile") is False
                and (not has_u or s["citizens"] > 0)):
            _held = ("no food stockpile — gathered food rots "
                     "where it falls — and no verified "
                     "stockpile site is on hand; storage is "
                     "held until site derivation names one")
            decisions.append(Decision(
                2, "needs", "food stockpile held (no site)",
                _held, "log", {"message": _held},
                goal_key="expansion:food-stockpile:held"))
    # Farm (safety-net-farm): the shared _farm_decisions rule
    # — decide() runs it whole, the safety net carries every
    # actionable step on model ticks (RR3-5 remainder4). The
    # PLANT toggle is
    # suppressed when rule 1b/1c already toggled a labor this
    # tick (one toggle per tick, rule 1b's discipline).
    for _farm_d in _farm_decisions(
            s, sites, farm_site, farm_plan,
            logged_farm_fallow, still):
        if _farm_d.action == "labor_toggle" and any(
                d.action == "labor_toggle" for d in decisions):
            continue
        decisions.append(_farm_d)

    # -- Trade depot: shared _depot_decisions (RR3-5
    # remainder4).
    decisions.extend(_depot_decisions(s, depot_plan))
    # -- VG-35 gather gate -------------------------------------------
    # Re-suspension alone does not converge if the planner keeps
    # adding competing jobs faster than the rule drains them: the
    # daemon re-derives the gather box every tick from the
    # richest cluster of UNMARKED shrubs (daemon
    # _derive_gather_box), so each designate_gather marks a fresh
    # box — live decision 1701 designated 15 more shrubs at tick
    # 188154, while the construction was pending and the dwarf
    # was mid-PickupEquipment #5846. While a workshop
    # construction is pending and the sole sane citizen is the
    # ONLY worker, drop every designate_gather decision: no new
    # GatherPlants jobs may join the pool the construction job
    # has to win at the next boundary. Narrowly scoped — a fort
    # with two or more sane citizens keeps gathering (another
    # dwarf does it while the builder builds), and queue_job
    # brew/cook are NOT gated (bounded supply: one decision per
    # idle Still/Kitchen with an empty queue, unlike the
    # re-designating gather box). VG-55 scoped: the "sole able"
    # is the sole sane citizen for the unmapped kinds — any idle
    # dwarf takes a craftsdwarf's build — but for a mapped kind
    # (clothier, forge) the sole able is the own-labor holder,
    # and a sole citizen without that labor cannot build it (the
    # build fails fast instead). The gate protects him.
    # The construction window is one job; drink/food do not
    # meaningfully worsen across it, and the eat rule still
    # fires. The gate reads the same pending list as rule 1e2
    # (survival.pending_workshop_constructions), so the two
    # cannot disagree about whether a construction is pending.
    # Model-initiated gathers (the daemon's model path, not
    # decide()) are outside this gate — the live-proof watch
    # must check the journal for them during the window.
    if not _last_dwarf_insane:
        from .survival import pending_workshop_constructions \
            as _vg35_pending
        _vg35_sane = [c for c in _citizens_present
                      if not _is_mood_insane(c)]
        _vg35_sole = len(_vg35_sane) == 1
        if _vg35_sole and _vg35_pending(
                _citizens_present, s["jobs"], s["buildings"]):
            decisions = [d for d in decisions
                         if d.action != "designate_gather"]

    # -- LP-26 Run B gather backlog gate -------------------------
    # The VG-35 gate stops gather only while a construction is
    # pending on a one-dwarf fort. The Run B stall was the wider
    # shape: the box derivation re-marked the same shrubs because
    # the game clears a gather designation when the job spawns
    # (12 designations of one box, 182 duplicate jobs on 13
    # shrubs, 220 GatherPlants queued while 2 herbalists worked
    # one at a time). The box fix (daemon _derive_gather_box
    # excludes jobbed shrubs) stops the re-marking; this gate is
    # the backstop for when jobs data is present but a box is
    # still derived (fresh shrubs elsewhere): while a backlog at
    # or above GATHER_BACKLOG_CAP is queued, no new
    # designate_gather goes out from any rule — the queue drains
    # before more work joins it. queue_job brew/cook are NOT
    # gated (bounded supply, same as VG-35). Model-initiated
    # gathers (the daemon's model path, not decide()) are outside
    # this gate, as with VG-35. A missing jobs section counts 0
    # and the gate stays open (fail open toward gathering).
    if _count_jobs(s, "GatherPlants") >= GATHER_BACKLOG_CAP:
        decisions = [d for d in decisions
                     if d.action != "designate_gather"]

    # Throughput step B: sort by tier, then (effective
    # priority, static priority, domain rank) — see
    # _decision_sort_key. Aging reads the Planner's first-seen map (step E's
    # _deferred_first_seen, keyed by goal_key): a decision
    # deferred N game ticks runs N // 5 priority steps hotter,
    # floored at 1 — but only inside its own domain budget
    # (tick() spends survival and non-survival slots
    # separately), so a stale farm plot can outrank a fresh
    # bed, never a burning fort; past STARVED_AGE_TICKS it
    # queues oldest-first ahead of fresh non-survival work
    # (THR-B bar 2), still behind survival. The domain rank is explicit
    # (threat first), replacing the alphabetical tiebreak that
    # ranked expansion above threat. Malformed aging input
    # degrades to no aging: a non-dict map, a non-int clock, or
    # a non-int first-seen entry all read as "never deferred"
    # for that decision — decide() never dies on the aging
    # input (see _deferred_ages).
    _ages = _deferred_ages(deferred_first_seen, now_tick)
    decisions.sort(key=lambda d: _decision_sort_key(d, _ages))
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
    deduped = [d for d in deduped if d.goal_key not in blocked]
    # Collect-blindness gate (food-chain audit #2): when the
    # collect failed/degraded on stocks or units, survival
    # rules abstain on unknown levels — non-survival work must
    # not spend the tick instead. Survival decisions that did
    # fire (their own guards had data) and logs pass; the rest
    # are held and named in one hold log, never silently
    # dropped and never emitted.
    deduped, _held = _blind_gate(deduped, state)
    if _held or survival_blind_sections(state):
        if not any(d.goal_key == COLLECT_BLIND_GOAL
                   for d in deduped):
            deduped.insert(0, _blind_hold_log(state, _held))
    return deduped


# ----------------------------------------------------------------------
# Journal (SQLite): every decision + outcome, queryable by the daemon
# ----------------------------------------------------------------------

def _locked(fn):
    """Run a Journal method under the instance lock (the planner
    thread writes while the HTTP threads read — GLM T2a, fixed by
    decision-log step 2; the same pattern as Store._locked)."""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)

    return wrapper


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
        took_ms INTEGER,
        kwargs TEXT,
        status TEXT,
        -- LLM live play (step 2): who decided this tick.
        -- decider is "rule", "hal", or "llm:<model id>";
        -- fallback_reason is NULL exactly when the LLM or HAL
        -- decided, and the
        -- model-failure error class when the rule engine decided
        -- because the model failed ("decider_rule" when the rule
        -- engine is the configured decider and the model was
        -- never attempted; "safety_net" when a rule guardrail
        -- fired alongside a successful model tick). A rule row
        -- with NULL fallback_reason is a data bug —
        -- log_decision enforces it.
        decider TEXT NOT NULL DEFAULT 'rule',
        fallback_reason TEXT,
        -- M2 journal-evidence: the action result's detail
        -- (e.g. designate_gather's job_evidence — the full job
        -- list the summarized reason no longer carries), as
        -- JSON. NULL when the action recorded no detail.
        detail TEXT
    );
    CREATE INDEX IF NOT EXISTS decisions_tick ON decisions(tick);
    CREATE TABLE IF NOT EXISTS daemon_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        tick INTEGER,
        year INTEGER,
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
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.executescript(self.SCHEMA)
        self._db.commit()
        self._migrate()

    @_locked
    def _migrate(self) -> None:
        """Bring a pre-step-1 journal.db up to the current schema.

        Decision-log step 1 added the ``kwargs`` and ``status``
        columns and the ``decisions_tick`` index. LLM live play
        step 2 added ``decider`` and ``fallback_reason``: a fresh
        DB already has them (SCHEMA); an existing DB gets them
        here via ALTER TABLE — ``decider`` fills 'rule' and
        ``fallback_reason`` fills 'decider_rule' for the old rows
        (they were rule ticks by configuration). M2
        journal-evidence added ``detail`` the same way: an
        existing DB gets the column here, and its old rows read
        detail None ("not recorded"). Idempotent: re-running on
        a migrated DB is a no-op.
        """
        cols = {r[1] for r in self._db.execute(
            "PRAGMA table_info(decisions)").fetchall()}
        if "kwargs" not in cols:
            self._db.execute(
                "ALTER TABLE decisions ADD COLUMN kwargs TEXT")
        if "status" not in cols:
            self._db.execute(
                "ALTER TABLE decisions ADD COLUMN status TEXT")
        if "decider" not in cols:
            self._db.execute(
                "ALTER TABLE decisions ADD COLUMN decider TEXT "
                "NOT NULL DEFAULT 'rule'")
        if "fallback_reason" not in cols:
            self._db.execute(
                "ALTER TABLE decisions ADD COLUMN fallback_reason "
                "TEXT")
        if "detail" not in cols:
            self._db.execute(
                "ALTER TABLE decisions ADD COLUMN detail TEXT")
        # Backfill: every pre-step-2 row was a rule tick by
        # configuration (the model never decided), so it reads
        # decider_rule, not a failure. Idempotent: only rows
        # still missing a reason are touched.
        self._db.execute(
            "UPDATE decisions SET fallback_reason = 'decider_rule' "
            "WHERE decider = 'rule' AND fallback_reason IS NULL")
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS decisions_tick "
            "ON decisions(tick)")
        # GLM Tier 1 diary arrivals: daemon_events gains a year
        # column, so a day's journal events filter by year instead
        # of mixing same-day events from other years (the tick
        # column is year-local). Old rows keep year NULL — readers
        # treat that as "unknown year", never as a mismatch.
        _ev_cols = {r[1] for r in self._db.execute(
            "PRAGMA table_info(daemon_events)").fetchall()}
        if "year" not in _ev_cols:
            self._db.execute(
                "ALTER TABLE daemon_events ADD COLUMN year INTEGER")
        self._db.commit()

    _DECISION_COLUMNS = (
        "id, at, tick, year, priority, domain, decision, reason, "
        "action, goal_key, ok, result, took_ms, kwargs, status, "
        "decider, fallback_reason, detail")
    _DECISION_KEYS = (
        "id", "at", "tick", "year", "priority", "domain", "decision",
        "reason", "action", "goal_key", "ok", "result", "took_ms",
        "kwargs", "status", "decider", "fallback_reason", "detail")

    #: The domains decide() can assign (design §1.2). The read API
    #: rejects anything else as a 400 rather than serving an empty
    #: list for a typo.
    DECISION_DOMAINS = ("threat", "needs", "nobles", "production",
                        "expansion")

    #: Hard cap on the read API's limit, like /v1/journal's.
    DECISIONS_MAX_LIMIT = 1000

    @staticmethod
    def _kwargs_from_db(raw: Any) -> Optional[dict[str, Any]]:
        """Parse a stored kwargs JSON value. NULL (a pre-step-1
        row) or an unparseable / non-dict value reads as None —
        "not recorded", never a raise and never a guessed dict."""
        if raw is None or isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    @staticmethod
    def _detail_from_db(raw: Any) -> Optional[dict[str, Any]]:
        """Parse a stored detail JSON value. Same contract as
        _kwargs_from_db: NULL (a pre-M2-evidence row, or an
        action that recorded no detail) or an unparseable /
        non-dict value reads as None — never a raise, never a
        guessed dict."""
        return Journal._kwargs_from_db(raw)

    def _decisions_from_rows(
            self, rows: list[tuple]) -> list[dict[str, Any]]:
        out = []
        for r in rows:
            d = dict(zip(self._DECISION_KEYS, r))
            d["kwargs"] = self._kwargs_from_db(d["kwargs"])
            d["detail"] = self._detail_from_db(d["detail"])
            out.append(d)
        return out

    @_locked
    def log_decision(self, decision: Decision, tick: Optional[int],
                     year: Optional[int], ok: Optional[bool] = None,
                     result: Optional[str] = None,
                     took_ms: Optional[int] = None,
                     status: Optional[str] = None,
                     decider: str = "rule",
                     fallback_reason: Optional[str] = None,
                     detail: Optional[dict[str, Any]] = None) -> int:
        """Record one decision. ``status`` is executed / failed /
        logged / deferred / blocked / backoff (decision-log step
        1); when omitted it is derived from ``ok`` (True ->
        "executed", False -> "failed", None -> NULL, i.e. not
        recorded). ``kwargs`` is stored as JSON — a value that
        cannot be serialised is stringified rather than failing
        the tick, and a still-unserialisable kwargs stores NULL.
        ``detail`` is the action result's detail dict (M2
        journal-evidence: e.g. designate_gather's job_evidence,
        the full job list the summarized reason no longer
        carries), stored as JSON when non-empty and NULL
        otherwise — same never-fail-the-tick rule as kwargs.
        ``decider`` is "rule", "hal", or "llm:<model id>" (LLM
        live play, step 2); ``fallback_reason`` is NULL exactly
        when the LLM or HAL decided, and the model-failure
        error class — or
        "decider_rule" when the rule engine is the configured
        decider, or "safety_net" when a rule guardrail fired
        alongside a successful model tick — when the rule engine
        decided. A rule row with a NULL fallback_reason is a data
        bug, and an LLM or HAL row with one is too: both raise
        ValueError here, at the write, instead of landing
        silently wrong in the journal.
        """
        if status is None and ok is not None:
            status = "executed" if ok else "failed"
        if (not isinstance(decider, str) or not decider
                or (decider not in ("rule", "hal")
                    and not decider.startswith("llm:"))):
            raise ValueError(
                f"bad decider: {decider!r} (want 'rule', 'hal' "
                f"or 'llm:<model id>')")
        if decider == "rule" and fallback_reason is None:
            raise ValueError(
                "rule decision without fallback_reason: a rule row "
                "must name why the rule engine decided "
                "('decider_rule' when it is the configured decider, "
                "else the model-failure error class)")
        if decider != "rule" and fallback_reason is not None:
            raise ValueError(
                "LLM decision with fallback_reason set: an LLM row "
                "must carry fallback_reason NULL")
        if (fallback_reason is not None
                and (not isinstance(fallback_reason, str)
                     or not fallback_reason.strip())):
            raise ValueError(
                f"bad fallback_reason: {fallback_reason!r}")
        try:
            kwargs_json = json.dumps(decision.kwargs, default=str)
        except (TypeError, ValueError):
            kwargs_json = None
        if isinstance(detail, dict) and detail:
            try:
                detail_json = json.dumps(detail, default=str)
            except (TypeError, ValueError):
                detail_json = None
        else:
            detail_json = None
        cur = self._db.execute(
            "INSERT INTO decisions (at, tick, year, priority, domain, "
            "decision, reason, action, goal_key, ok, result, took_ms, "
            "kwargs, status, decider, fallback_reason, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), tick, year, decision.priority, decision.domain,
             decision.decision, decision.reason, decision.action,
             decision.goal_key,
             None if ok is None else (1 if ok else 0),
             result, took_ms, kwargs_json, status, decider,
             fallback_reason, detail_json))
        self._db.commit()
        return cur.lastrowid

    @_locked
    def log_event(self, kind: str, detail: str = "",
                  tick: Optional[int] = None,
                  year: Optional[int] = None) -> int:
        cur = self._db.execute(
            "INSERT INTO daemon_events (at, tick, year, kind, detail) "
            "VALUES (?, ?, ?, ?, ?)",
            (time.time(), tick, year, kind, detail))
        self._db.commit()
        return cur.lastrowid

    @_locked
    def refuted_deaths(self) -> dict[tuple[int, int], int]:
        """The durable death refutations this journal holds:
        ``(unit_id, death_tick) -> sample_tick`` for every
        ``death_refuted`` daemon_event whose detail parses
        (see death_backfill.parse_refuted_death_detail).

        VG-41: the rewind-clear wipes the Store samples the
        VG-40 feed gate relied on, but journal.db is
        append-only and is never rewound — so a refutation
        established when the evidence existed survives, and
        the feed gate consults this map in addition to the
        Store. A row whose detail does not parse is skipped
        (fail-open, never a guessed refutation); a SQLite
        error yields {} rather than failing the feed. First
        occurrence wins for a duplicated pair. The detail's
        death tick is the key — it is the record the backfill
        wrote, and it agrees with the row's tick column.
        """
        try:
            rows = self._db.execute(
                "SELECT detail FROM daemon_events "
                "WHERE kind = 'death_refuted' ORDER BY id ASC"
                ).fetchall()
        except sqlite3.Error:
            return {}
        out: dict[tuple[int, int], int] = {}
        for (detail,) in rows:
            refuted = parse_refuted_death_detail(detail)
            if refuted is None:
                continue
            out.setdefault((refuted.unit_id, refuted.death_tick),
                           refuted.sample_tick)
        return out

    @_locked
    def recent_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT " + self._DECISION_COLUMNS + " FROM decisions "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return self._decisions_from_rows(rows)

    @_locked
    def _boundary_suspend_history(self, key_prefix: str,
                                  limit: int = 200
                                  ) -> list[dict[str, Any]]:
        """A boundary rule's own suspend/resume rows, newest
        first (``key_prefix`` is "needs:eat" or "needs:drink").

        Run-review item 6: the Planner rebuilds its boundary
        resume maps from these at construction, so a restart
        does not lose the pending resumes. Only
        suspend_job/resume_job rows whose goal_key is the
        rule's own (<prefix>-suspend: / <prefix>-resume:) —
        a model suspend, a construction suspend, or any other
        rule's record stays out. ``limit`` is validated like
        any public read parameter: a non-int (bools included)
        or below-1 limit raises ValueError; a huge limit is
        clamped to the read cap (DECISIONS_MAX_LIMIT).
        """
        if (not isinstance(limit, int) or isinstance(limit, bool)
                or limit < 1):
            raise ValueError(
                f"limit must be a positive int, got {limit!r}")
        limit = min(limit, self.DECISIONS_MAX_LIMIT)
        rows = self._db.execute(
            "SELECT " + self._DECISION_COLUMNS + " FROM decisions "
            "WHERE action IN ('suspend_job', 'resume_job') "
            "AND (goal_key LIKE ? OR goal_key LIKE ?) "
            "ORDER BY id DESC LIMIT ?",
            (key_prefix + "-suspend:%",
             key_prefix + "-resume:%", limit)).fetchall()
        return self._decisions_from_rows(rows)

    def eat_suspend_history(self, limit: int = 200
                            ) -> list[dict[str, Any]]:
        """The eat rule's suspend/resume rows (see
        :meth:`_boundary_suspend_history`)."""
        return self._boundary_suspend_history("needs:eat", limit)

    def drink_suspend_history(self, limit: int = 200
                              ) -> list[dict[str, Any]]:
        """The drink rule's suspend/resume rows (see
        :meth:`_boundary_suspend_history`)."""
        return self._boundary_suspend_history("needs:drink", limit)

    @_locked
    def craft_futility_history(self, limit: int = 200
                               ) -> list[dict[str, Any]]:
        """The craft-futility block/unblock events, oldest first.

        The Planner rebuilds its craft-futility block + count
        from these at construction (audit #12 follow-up): the
        ``loop_blocked`` event ``_block`` writes when the block
        engages and the ``loop_unblocked`` event
        ``_prune_failures`` (or the rewind guard) writes when it
        clears — both carry the block reason, which holds the
        ``CRAFT_FUTILE_REASON`` marker and the "fell from <a>
        to <b>" focus pair. Only events whose detail carries the
        marker: any other rule's block/unblock stays out.
        ``limit`` is validated like ``eat_suspend_history``'s:
        a non-int (bools included) or below-1 limit raises
        ValueError; a huge limit is clamped to the read cap
        (DECISIONS_MAX_LIMIT).

        RR4-1: the newest ``limit`` events PLUS the opener of a
        still-open craft block however old — the outcome_history
        (RR3-10) shape. The old read was ``ORDER BY id ASC LIMIT
        200``: the OLDEST 200, so once 200 marker rows existed a
        fresh engagement was never read at all and every restart
        re-ran the futile queues. The scan reads every marker
        row (one per engagement/clear, so it grows with planner
        episodes, not game ticks) and returns at most ``limit``
        + 1 rows.
        """
        if (not isinstance(limit, int) or isinstance(limit, bool)
                or limit < 1):
            raise ValueError(
                f"limit must be a positive int, got {limit!r}")
        limit = min(limit, self.DECISIONS_MAX_LIMIT)
        rows = self._db.execute(
            "SELECT id, at, tick, year, kind, detail "
            "FROM daemon_events "
            "WHERE kind IN ('loop_blocked', 'loop_unblocked') "
            "AND detail LIKE ? "
            "ORDER BY id ASC",
            (f"%{CRAFT_FUTILE_REASON}%",)).fetchall()
        keys = ("id", "at", "tick", "year", "kind", "detail")
        out = [dict(zip(keys, r)) for r in rows]
        if len(out) <= limit:
            return out
        # The still-open opener, by rebuild_craft_futility's own
        # acceptance (marker + goal=needs:craft): a later clear
        # closes it, marker rows for other goals never touch it.
        opener = None
        for row in out:
            detail = row["detail"]
            if not isinstance(detail, str) \
                    or "goal=needs:craft" not in detail:
                continue
            opener = row if row["kind"] == "loop_blocked" else None
        keep = {row["id"] for row in out[-limit:]}
        if opener is not None:
            keep.add(opener["id"])
        return [row for row in out if row["id"] in keep]

    @_locked
    def loop_block_history(self, limit: int = 1000
                           ) -> list[dict[str, Any]]:
        """Every loop block/unblock event, oldest first (LP-6).

        The Planner rebuilds its general failure memory
        (``_failed``) from these at construction, so a daemon
        restart resumes with the known blocks instead of
        re-running the loop until severity 2 re-engages. The
        newest ``limit`` events are returned PLUS the opener of
        every still-open block however old (RR4-1, the
        outcome_history RR3-10 shape): a newest-1000 window alone
        lost a still-open block older than the window on restart
        — the loop then re-ran until severity 2 re-engaged,
        exactly what LP-6 exists to prevent. A block whose
        unblock is inside the window replays as a no-op clear; a
        cleared block never resurrects (its opener is kept only
        while no later unblock for the same key exists). The
        scan reads every block/unblock row (10 + 10 on the live
        journal, 2026-12-13; one row per engagement/clear) and
        returns at most ``limit`` + one row per open block.
        ``limit`` is validated like ``craft_futility_history``'s.
        """
        if (not isinstance(limit, int) or isinstance(limit, bool)
                or limit < 1):
            raise ValueError(
                f"limit must be a positive int, got {limit!r}")
        limit = min(limit, self.DECISIONS_MAX_LIMIT)
        rows = self._db.execute(
            "SELECT id, at, tick, year, kind, detail "
            "FROM daemon_events "
            "WHERE kind IN ('loop_blocked', 'loop_unblocked') "
            "ORDER BY id ASC").fetchall()
        keys = ("id", "at", "tick", "year", "kind", "detail")
        out = [dict(zip(keys, r)) for r in rows]
        if len(out) <= limit:
            return out
        # Still-open openers, keyed by rebuild_loop_blocks' own
        # parse (_loop_block_key): an unparseable row neither
        # opens nor clears, exactly as the rebuild treats it.
        openers: dict[tuple, dict[str, Any]] = {}
        for row in out:
            key = _loop_block_key(row["detail"])
            if key is None:
                continue
            if row["kind"] == "loop_blocked":
                openers[key] = row
            else:
                openers.pop(key, None)
        keep = {row["id"] for row in out[-limit:]}
        keep.update(row["id"] for row in openers.values())
        return [row for row in out if row["id"] in keep]

    @_locked
    def outcome_history(self, limit: int = 1000
                        ) -> list[dict[str, Any]]:
        """Every outcome-verification event, oldest first.

        The Planner rebuilds its outcome bans + pending
        expectations from these at construction
        (outcome.rebuild_outcome), so a daemon restart resumes
        with a failed route still banned instead of re-running
        it until the window re-expires. Each row gains
        ``abs_tick`` — the absolute game tick from its year +
        year-local tick columns, or None when either half is
        missing/malformed (a ban verdict without one is skipped
        by the rebuild, never guessed). The newest ``limit``
        events are returned PLUS every older row that still
        determines the rebuilt state — the opener of a
        still-pending expectation and the verdict that engaged
        a still-open ban, per (need, route), however old
        (outcome.open_state_row_ids, RR3-10: a newest-1000
        window alone lost a still-open ban older than the
        window on restart). The scan reads every outcome row
        (141 on the live journal, 2026-12-13; one row per
        survival-action verdict, so it grows with planner
        ticks, not game ticks) and returns at most ``limit``
        + 2 rows per route. ``limit`` is validated like
        ``loop_block_history``'s.
        """
        if (not isinstance(limit, int) or isinstance(limit, bool)
                or limit < 1):
            raise ValueError(
                f"limit must be a positive int, got {limit!r}")
        limit = min(limit, self.DECISIONS_MAX_LIMIT)
        rows = self._db.execute(
            "SELECT id, at, tick, year, kind, detail "
            "FROM daemon_events "
            "WHERE kind IN ('outcome_expected', 'outcome_verified',"
            " 'outcome_failed', 'outcome_dropped',"
            " 'outcome_cleared') "
            "ORDER BY id ASC").fetchall()
        keys = ("id", "at", "tick", "year", "kind", "detail")
        out = []
        for r in rows:
            row = dict(zip(keys, r))
            tick, year = row["tick"], row["year"]
            row["abs_tick"] = (
                year * TICKS_PER_YEAR + tick
                if type(tick) is int and type(year) is int
                and year >= 1 and 0 <= tick < TICKS_PER_YEAR
                else None)
            out.append(row)
        if len(out) <= limit:
            return out
        from .outcome import open_state_row_ids
        keep = open_state_row_ids(out)
        keep.update(row["id"] for row in out[-limit:])
        return [row for row in out if row["id"] in keep]

    @_locked
    def deferred_history(self) -> list[dict[str, Any]]:
        """The still-open deferred decisions, oldest first (RR4-1).

        The Planner rebuilds its deferred ages
        (``_deferred_first_seen``) from these at construction, so
        a daemon restart resumes with an aged decision still
        aged — THR-B's starved tier needs ``STARVED_AGE_TICKS``
        (10000) game ticks of deferral, and a restart used to
        reset every age to 0 and re-starve the row. Each deferred
        row already journals ``detail.age_ticks`` (THR
        measurement pass), so the episode's first-seen tick is
        ``abs_tick - age_ticks`` on the latest deferred row; no
        new schema, no writes.

        A deferral episode is still open only when its latest
        deferred row sits in the journal's latest decision batch
        (same tick/year as the newest decision row): in memory,
        ``tick()`` prunes first-seen entries for every goal not
        deferred that tick, so a goal absent from — or executed
        in — a later batch had its age reset live, and replay
        must not resurrect it. A later non-deferred row for the
        same goal_key (executed/blocked/backoff in the same
        batch, journalled after the deferred row) also closes
        the episode. Rows a rewind guard cleared
        (``deferred_age_cleared`` events naming the deferred row
        id, written by ``_prune_rebuilt_deferred``) stay closed
        across later restarts. Each row gains ``abs_tick`` (the
        absolute tick of the latest batch; a missing/malformed
        latest tick/year reads as no open episodes, never a
        guessed clock). One row per goal_key: the latest.
        """
        latest = self._db.execute(
            "SELECT tick, year FROM decisions "
            "WHERE tick IS NOT NULL AND year IS NOT NULL "
            "ORDER BY id DESC LIMIT 1").fetchone()
        if latest is None:
            return []
        tick, year = latest
        if type(tick) is not int or type(year) is not int \
                or year < 1 or not 0 <= tick < TICKS_PER_YEAR:
            return []
        rows = self._db.execute(
            "SELECT " + self._DECISION_COLUMNS + " FROM decisions "
            "WHERE status = 'deferred' AND tick = ? AND year = ? "
            "ORDER BY id ASC", (tick, year)).fetchall()
        by_goal: dict[str, dict[str, Any]] = {}
        for row in self._decisions_from_rows(rows):
            goal = row.get("goal_key")
            if isinstance(goal, str) and goal:
                by_goal[goal] = row  # latest deferred row wins
        if not by_goal:
            return []
        # A later non-deferred row for the goal closes the
        # episode (it executed / blocked / backed off after the
        # deferral was journalled).
        for goal, row in list(by_goal.items()):
            later = self._db.execute(
                "SELECT 1 FROM decisions WHERE goal_key = ? "
                "AND id > ? AND COALESCE(status, '') != 'deferred' "
                "LIMIT 1", (goal, row["id"])).fetchone()
            if later is not None:
                del by_goal[goal]
        if not by_goal:
            return []
        # Rewind clears: a deferred_age_cleared event naming a
        # deferred row id at or past this episode's row keeps it
        # closed. Malformed clear rows are skipped, never raised
        # over — the rewind guard re-runs on the first live tick
        # either way, so a lost clear costs one re-check.
        cleared: dict[str, int] = {}
        for (detail,) in self._db.execute(
                "SELECT detail FROM daemon_events "
                "WHERE kind = 'deferred_age_cleared'").fetchall():
            try:
                parsed = json.loads(detail) if detail else None
            except (TypeError, ValueError):
                continue
            if not isinstance(parsed, dict):
                continue
            goal = parsed.get("goal_key")
            row_id = parsed.get("deferred_id")
            if isinstance(goal, str) and goal \
                    and type(row_id) is int:
                cleared[goal] = max(cleared.get(goal, 0), row_id)
        out = []
        for goal, row in by_goal.items():
            if cleared.get(goal, 0) >= row["id"]:
                continue
            row["abs_tick"] = year * TICKS_PER_YEAR + tick
            out.append(row)
        out.sort(key=lambda r: r["id"])
        return out

    @_locked
    def decisions_in_range(self, tick_start: int,
                           tick_end: int) -> list[dict[str, Any]]:
        """Decisions whose tick falls in [tick_start, tick_end],
        oldest first. The fortress-history season record counts
        jobs/buildings from these (docs/HISTORY.md wiring point 1).
        """
        rows = self._db.execute(
            "SELECT " + self._DECISION_COLUMNS + " FROM decisions "
            "WHERE tick >= ? AND tick <= ? ORDER BY id ASC",
            (tick_start, tick_end)).fetchall()
        return self._decisions_from_rows(rows)

    @_locked
    def log_battle_event(self, event: dict[str, Any]) -> bool:
        """Persist one battle play-by-play event (R2-30).

        Stored as a daemon_events row of the event's kind with
        the full validated event JSON as detail, tick/year in
        the row columns. Dedupe is deterministic: a row whose
        detail carries the same ``key`` already exists -> no
        write, returns False (a daemon restart re-observing
        the same tick never double-records). Malformed events
        raise via battle.validate_battle_event, at the write.
        """
        from .battle import validate_battle_event
        ev = validate_battle_event(event)
        rows = self._db.execute(
            "SELECT detail FROM daemon_events WHERE kind = ? "
            "AND tick = ? AND year = ?",
            (ev["kind"], ev["tick"], ev["year"])).fetchall()
        for (detail,) in rows:
            try:
                prior = json.loads(detail) if detail else None
            except (TypeError, ValueError):
                continue
            if isinstance(prior, dict) \
                    and prior.get("key") == ev["key"]:
                return False
        self._db.execute(
            "INSERT INTO daemon_events (at, tick, year, kind, "
            "detail) VALUES (?, ?, ?, ?, ?)",
            (time.time(), ev["tick"], ev["year"], ev["kind"],
             json.dumps(ev, sort_keys=True)))
        self._db.commit()
        return True

    @_locked
    def battle_events(self) -> list[dict[str, Any]]:
        """Every persisted battle event, chronological.

        Rows whose detail does not parse/validate are skipped
        (a corrupt row is not a battle fact); duplicates by
        deterministic key collapse to the first row, so a
        journal written before dedupe still replays clean.
        """
        from .battle import BATTLE_KINDS, validate_battle_event
        kinds = sorted(BATTLE_KINDS)
        rows = self._db.execute(
            "SELECT detail FROM daemon_events WHERE kind IN ("
            + ",".join("?" * len(kinds)) + ") ORDER BY id ASC",
            kinds).fetchall()
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for (detail,) in rows:
            try:
                ev = validate_battle_event(json.loads(detail))
            except (TypeError, ValueError):
                continue
            if ev["key"] in seen:
                continue
            seen.add(ev["key"])
            out.append(ev)
        out.sort(key=lambda e: (e["year"], e["tick"], e["kind"],
                                e.get("unit_id", -1)))
        return out

    @_locked
    def battle_play_by_play(
            self, deaths: Optional[list[dict[str, Any]]] = None,
            *, since: Optional[tuple[int, int]] = None,
            until: Optional[tuple[int, int]] = None,
            limit: Optional[int] = None) -> dict[str, Any]:
        """The siege replay (R2-30): battle events + shelter
        decision rows + Store deaths (passed in; the journal
        does not own the Store), merged chronologically by
        battle.assemble_play_by_play. ``until`` is the fort's
        current (year, tick): void-future rows from before a
        rewind never replay."""
        from .battle import SHELTER_GOAL_PREFIXES, \
            assemble_play_by_play
        rows = self._db.execute(
            "SELECT " + self._DECISION_COLUMNS
            + " FROM decisions WHERE "
            + " OR ".join("goal_key LIKE ?"
                          for _ in SHELTER_GOAL_PREFIXES)
            + " ORDER BY id ASC",
            [p + "%" for p in SHELTER_GOAL_PREFIXES]).fetchall()
        return assemble_play_by_play(
            self.battle_events(), self._decisions_from_rows(rows),
            deaths or [], since=since, until=until, limit=limit)

    @_locked
    def recent_events(self, limit: int = 100,
                      kind: Optional[str] = None
                      ) -> list[dict[str, Any]]:
        """Newest-first daemon_events rows, optionally one kind.

        The kind filter runs in SQL, not over a fetched window:
        rejection reasons (``model_action_rejected``) are rare
        next to the tick-rate event kinds, so filtering the
        newest 100 rows in Python would miss every rejection
        older than a few ticks — the audit trail must reach
        back to the rejection itself (R3-P2-11). A non-string
        or empty kind raises ValueError (the route maps it to
        a 400). No limit clamp here: internal readers ask for
        wider windows (the diary feed reads 10000); the HTTP
        route clamps its own limit."""
        if kind is not None and (not isinstance(kind, str)
                                 or not kind.strip()):
            raise ValueError(
                f"bad event kind: {kind!r} (want a non-empty "
                "string)")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError(
                f"bad limit: {limit!r} is not an integer")
        if limit < 1:
            raise ValueError(f"bad limit: {limit} is below 1")
        if kind is None:
            rows = self._db.execute(
                "SELECT id, at, tick, year, kind, detail "
                "FROM daemon_events ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        else:
            rows = self._db.execute(
                "SELECT id, at, tick, year, kind, detail "
                "FROM daemon_events WHERE kind = ? "
                "ORDER BY id DESC LIMIT ?",
                (kind, limit)).fetchall()
        keys = ("id", "at", "tick", "year", "kind", "detail")
        return [dict(zip(keys, r)) for r in rows]

    @_locked
    def decision_counts(self) -> dict[str, int]:
        rows = self._db.execute(
            "SELECT domain, COUNT(*) FROM decisions GROUP BY domain"
            ).fetchall()
        return {d: n for d, n in rows}

    @staticmethod
    def _decision_filter(tick_start: Optional[int],
                         tick_end: Optional[int],
                         domain: Optional[str],
                         ok: Optional[bool],
                         before_id: Optional[int] = None
                         ) -> tuple[str, list[Any]]:
        """Shared WHERE clause for decisions_query / decision_count.

        Validates the filter values (they come from the HTTP query
        string, untrusted): a bad value raises ValueError, which
        the route maps to a 400 — never a 500, never a guessed
        filter. ``ok`` is a real bool here (the route coerces the
        "true"/"false" string first); an int 1/0 is rejected so a
        caller cannot smuggle a different type through.
        """
        where: list[str] = []
        params: list[Any] = []
        if tick_start is not None:
            if isinstance(tick_start, bool) or not isinstance(
                    tick_start, int) or tick_start < 0:
                raise ValueError(
                    f"bad tick_start: {tick_start!r} is not a "
                    "non-negative integer")
            where.append("tick >= ?")
            params.append(tick_start)
        if tick_end is not None:
            if isinstance(tick_end, bool) or not isinstance(
                    tick_end, int) or tick_end < 0:
                raise ValueError(
                    f"bad tick_end: {tick_end!r} is not a "
                    "non-negative integer")
            where.append("tick <= ?")
            params.append(tick_end)
        if (tick_start is not None and tick_end is not None
                and tick_start > tick_end):
            raise ValueError(
                f"bad tick range: tick_start {tick_start} is after "
                f"tick_end {tick_end}")
        if domain is not None:
            if domain not in Journal.DECISION_DOMAINS:
                raise ValueError(
                    f"bad domain: {domain!r} (want one of "
                    f"{', '.join(Journal.DECISION_DOMAINS)})")
            where.append("domain = ?")
            params.append(domain)
        if ok is not None:
            if not isinstance(ok, bool):
                raise ValueError(
                    f"bad ok: {ok!r} is not a boolean")
            where.append("ok = ?")
            params.append(1 if ok else 0)
        if before_id is not None:
            if isinstance(before_id, bool) or not isinstance(
                    before_id, int) or before_id < 0:
                raise ValueError(
                    f"bad before_id: {before_id!r} is not a "
                    "non-negative integer")
            where.append("id < ?")
            params.append(before_id)
        return (" WHERE " + " AND ".join(where)) if where else "", params

    @_locked
    def decisions_query(self, tick_start: Optional[int] = None,
                        tick_end: Optional[int] = None,
                        domain: Optional[str] = None,
                        ok: Optional[bool] = None,
                        limit: int = 100,
                        before_id: Optional[int] = None
                        ) -> list[dict[str, Any]]:
        """Filtered decisions, newest first. The read API behind
        GET /v1/decisions (decision-log step 2). ``limit`` is
        clamped to DECISIONS_MAX_LIMIT (1000, like /v1/journal);
        a non-int limit or one below 1 raises ValueError."""
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError(
                f"bad limit: {limit!r} is not an integer")
        if limit < 1:
            raise ValueError(f"bad limit: {limit} is below 1")
        limit = min(limit, self.DECISIONS_MAX_LIMIT)
        clause, params = self._decision_filter(
            tick_start, tick_end, domain, ok, before_id)
        rows = self._db.execute(
            "SELECT " + self._DECISION_COLUMNS + " FROM decisions"
            + clause + " ORDER BY id DESC LIMIT ?",
            (*params, limit)).fetchall()
        return self._decisions_from_rows(rows)

    @_locked
    def decision_count(self, tick_start: Optional[int] = None,
                       tick_end: Optional[int] = None,
                       domain: Optional[str] = None,
                       ok: Optional[bool] = None) -> int:
        """How many decisions match the filters (no limit, no
        cursor) — the ``total`` the read API reports beside the
        page it returns."""
        clause, params = self._decision_filter(
            tick_start, tick_end, domain, ok)
        row = self._db.execute(
            "SELECT COUNT(*) FROM decisions" + clause,
            params).fetchone()
        return row[0] if row else 0

    @_locked
    def decision_total(self) -> int:
        """Total decisions in the journal, unfiltered — the N in
        the window's "showing latest 500 of N" line."""
        row = self._db.execute(
            "SELECT COUNT(*) FROM decisions").fetchone()
        return row[0] if row else 0

    @_locked
    def latest_decision_id(self) -> Optional[int]:
        """The highest decision id, or None when the journal is
        empty. The daemon's per-tick refresh check: one indexed
        query, so a tick that journalled nothing skips the render."""
        row = self._db.execute(
            "SELECT MAX(id) FROM decisions").fetchone()
        return row[0] if row and row[0] is not None else None

    # -- goals -----------------------------------------------------------
    @_locked
    def create_goal(self, name: str, expression: str, task: str,
                    priority: int = 5) -> int:
        cur = self._db.execute(
            "INSERT INTO goals (name, expression, task, priority, "
            "created_at) VALUES (?, ?, ?, ?, ?)",
            (name, expression, task, priority, time.time()))
        self._db.commit()
        return cur.lastrowid

    @_locked
    def list_goals(self) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT id, name, expression, task, priority, created_at, "
            "done FROM goals ORDER BY priority, id").fetchall()
        keys = ("id", "name", "expression", "task", "priority",
                "created_at", "done")
        return [dict(zip(keys, r)) for r in rows]

    @_locked
    def get_goal(self, goal_id: int) -> Optional[dict[str, Any]]:
        row = self._db.execute(
            "SELECT id, name, expression, task, priority, created_at, "
            "done FROM goals WHERE id = ?", (goal_id,)).fetchone()
        if row is None:
            return None
        keys = ("id", "name", "expression", "task", "priority",
                "created_at", "done")
        return dict(zip(keys, row))

    @_locked
    def mark_goal_done(self, goal_id: int) -> bool:
        cur = self._db.execute(
            "UPDATE goals SET done = 1 WHERE id = ?", (goal_id,))
        self._db.commit()
        return cur.rowcount > 0

    @_locked
    def delete_goal(self, goal_id: int) -> bool:
        cur = self._db.execute(
            "DELETE FROM goals WHERE id = ?", (goal_id,))
        self._db.commit()
        return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._db.close()


def rebuild_craft_futility(events: Any) -> dict[str, Any]:
    """Rebuild the craft-futility block + count from journal rows.

    Audit #12 follow-up: the block (``_failed``) and the futility
    count (``_craft_futile``) were per daemon run, so every restart
    re-ran up to 4 futile needs:craft queues before re-engaging.
    The durable journal already records every engagement
    (``loop_blocked``, written by ``_block``) and every clear
    (``loop_unblocked``, written by ``_prune_failures`` or the
    rewind guard), so the state is re-derived here at Planner
    construction by replaying those events oldest -> newest (by
    id): a craft-futility ``loop_blocked`` sets the block, count,
    and backoff record; a later ``loop_unblocked`` for the same
    block clears all three. Only the latest engagement survives
    a re-engagement after a clear.

    The rows are the live loop's own: the ``loop_blocked`` detail
    carries the full block reason — the ``CRAFT_FUTILE_REASON``
    marker, the "fell from <a> to <b>" focus pair (the engagement
    focus is <b>), and the named labor fix — plus the engagement
    tick and wall time. No new schema, no writes: read-only
    derivation, like ``rebuild_eat_suspended``.

    What the rebuild can and cannot restore: the block, the count
    (``CRAFT_FUTILE_MAX`` — the block engaged, so the count was
    there), the engagement focus and tick, and the backoff record
    (wall time from the event, so a restart within the backoff
    still waits it out; past it the record reads expired, exactly
    as it would live). It cannot restore the needy dwarf's id —
    the event names him but never records it — so ``needy`` reads
    None ("unknown", never a guessed id); see
    ``_craft_futility_observe`` for how an unknown needy is
    treated on the next observation. And it cannot restore a
    partial count: the executed-queue decision rows carry no
    focus, so 1-2 futile queues below the threshold leave no
    recoverable trace — a restart after those still loses them
    (only the engaged block is durable). Rows of any other kind,
    rows without the marker or without ``goal=needs:craft``, and
    malformed rows (a non-int tick, a non-numeric ``at``, no
    focus pair — the focus then reads None and the cause check
    falls back to the need/labor legs) are skipped, never raised
    over — one corrupt row must not lose the good records, and a
    journal failure rebuilds to an empty state (the Planner wraps
    this call so construction never dies on it).
    """
    from .stress_relief import CRAFT_FUTILE_MAX

    state: dict[str, Any] = {
        "failed": None,
        "futile": {"count": 0, "focus": None, "needy": None,
                   "tick": None},
        "last_failure": None,
        "engaged_tick": None}
    if not isinstance(events, list):
        return state
    rows = [r for r in events if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("id")
              if isinstance(r.get("id"), int)
              and not isinstance(r.get("id"), bool) else 0)
    for row in rows:
        kind = row.get("kind")
        if kind not in ("loop_blocked", "loop_unblocked"):
            continue
        detail = row.get("detail")
        if not isinstance(detail, str):
            continue
        if CRAFT_FUTILE_REASON not in detail:
            continue
        if "goal=needs:craft" not in detail:
            continue
        if kind == "loop_unblocked":
            state = {"failed": None,
                     "futile": {"count": 0, "focus": None,
                                "needy": None, "tick": None},
                     "last_failure": None,
                     "engaged_tick": None}
            continue
        reason = (detail.rsplit(" :: ", 1)[-1]
                  if " :: " in detail else detail)
        if CRAFT_FUTILE_REASON not in reason:
            continue
        tick = row.get("tick")
        if not isinstance(tick, int) or isinstance(tick, bool):
            tick = None
        at = row.get("at")
        if (not isinstance(at, (int, float))
                or isinstance(at, bool)):
            at = 0.0
        focus: Optional[int] = None
        _m = re.search(r"fell from (-?\d+) to (-?\d+)", reason)
        if _m is not None:
            try:
                focus = int(_m.group(2))
            except ValueError:
                focus = None
        state = {
            "failed": {"reason": reason, "tick": tick, "site": ()},
            "futile": {"count": CRAFT_FUTILE_MAX, "focus": focus,
                       "needy": None, "tick": tick},
            "last_failure": {"t": float(at), "action": "queue_job",
                             "kwargs": {"job": "make_craft"},
                             "reason": reason},
            "engaged_tick": tick}
    return state


# The detail shape _block / _prune_failures write:
# "<action> goal=<goal_key>[ at [x, y, z]] is blocked until its
# cause clears :: <reason>" and the loop_unblocked twin ("is back
# on the table — ... :: <reason>", plus the rewind guards' "the
# fort rewound past its engagement (tick N < M) :: <reason>").
# goal_key is matched lazily up to the site / verb tail, so a
# goal_key containing spaces still parses; a detail that does not
# match this shape is not a block record this rebuild can trust.
_LOOP_BLOCK_DETAIL = re.compile(
    r"^(?P<action>\S+) goal=(?P<goal>.+?)"
    r"(?: at \[(?P<site>-?\d+(?:, -?\d+)*)\])?"
    r" is (?:blocked until its cause clears|back on the table)"
    r"(?: — [^:]*)? :: (?P<reason>.*)$", re.DOTALL)


def _loop_block_key(detail: Any) -> Optional[tuple]:
    """The (action, goal_key, site) a loop block/unblock detail
    names, or None when it does not parse as a block record
    (non-string, wrong shape, site not a 3- or 6-int pos/box).
    Shared by ``Journal.loop_block_history`` (which openers are
    still open, RR4-1) and ``rebuild_loop_blocks`` so the two
    can never disagree about which block a row opens or clears.
    """
    if not isinstance(detail, str):
        return None
    m = _LOOP_BLOCK_DETAIL.match(detail.strip())
    if m is None:
        return None
    site: tuple = ()
    if m.group("site") is not None:
        try:
            site = tuple(int(v) for v in
                         m.group("site").split(", "))
        except ValueError:
            return None
        if len(site) not in (3, 6):
            return None
    return (m.group("action"), m.group("goal"), site)


def rebuild_loop_blocks(events: Any) -> dict[str, Any]:
    """Rebuild the general failure memory from journal rows (LP-6).

    The R2-1 block (``_failed``) was per daemon run (the
    craft-futility block alone was rebuilt, audit #12 follow-up),
    so every restart reset every other known loop block and the
    loop had to re-establish — six executed failures spread over
    the 180 s backoff, ~20 min — before severity 2 re-blocked it.
    The durable journal already records every engagement
    (``loop_blocked``, written by ``_block``) and every clear
    (``loop_unblocked``, written by ``_prune_failures`` or a
    rewind guard), so the still-open blocks are re-derived here
    at Planner construction by replaying those events oldest ->
    newest (by id): a ``loop_blocked`` sets the
    (action, goal_key, site) record, a later ``loop_unblocked``
    for the same key clears it. Returns {"failed": {key: record},
    "engaged_ticks": {key: tick}} — the engagement ticks feed the
    rewind guard, exactly like the craft rebuild's.

    Craft-futility rows are skipped: ``rebuild_craft_futility``
    owns that block (it also restores the count and backoff), and
    double-owning it here would fight its rewind guard. Rows of
    any other kind, rows whose detail does not parse as a block
    record, and a site that is not a 3- or 6-int pos/box are
    skipped, never raised over — one corrupt row must not lose
    the good records, and a journal failure rebuilds to empty
    (the Planner wraps this call so construction never dies).
    A non-int tick still engages the block (the cause check at
    tick start is the backstop) but leaves no engagement tick,
    so the rewind guard cannot compare — fail closed, the craft
    rebuild's rule.
    """
    failed: dict[tuple[str, str, tuple], dict[str, Any]] = {}
    engaged: dict[tuple[str, str, tuple], int] = {}
    if not isinstance(events, list):
        return {"failed": failed, "engaged_ticks": engaged}
    rows = [r for r in events if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("id")
              if isinstance(r.get("id"), int)
              and not isinstance(r.get("id"), bool) else 0)
    for row in rows:
        kind = row.get("kind")
        if kind not in ("loop_blocked", "loop_unblocked"):
            continue
        detail = row.get("detail")
        if not isinstance(detail, str):
            continue
        if CRAFT_FUTILE_REASON in detail:
            continue  # rebuild_craft_futility owns this block
        key = _loop_block_key(detail)
        if key is None:
            continue
        m = _LOOP_BLOCK_DETAIL.match(detail.strip())
        assert m is not None  # _loop_block_key just matched it
        site = key[2]
        if kind == "loop_unblocked":
            failed.pop(key, None)
            engaged.pop(key, None)
            continue
        tick = row.get("tick")
        if not isinstance(tick, int) or isinstance(tick, bool):
            tick = None
        reason = m.group("reason").strip() or "unknown cause"
        failed[key] = {"reason": reason, "tick": tick,
                       "site": site}
        if tick is None:
            engaged.pop(key, None)
        else:
            engaged[key] = tick
    return {"failed": failed, "engaged_ticks": engaged}


def rebuild_deferred_first_seen(rows: Any) -> dict[str, Any]:
    """Rebuild the deferred ages from journal rows (RR4-1).

    ``_deferred_first_seen`` was per daemon run, so every restart
    reset every deferral age to 0 — and THR-B's starved tier
    needs ``STARVED_AGE_TICKS`` (10000) game ticks of deferral,
    so a restart loop shorter than that re-starved an aged
    decision forever (live journal: needs:craft deferred at age
    26544, id 971, then ages reset on restart and no starved row
    since). The durable journal already records each deferral
    with ``detail.age_ticks`` (THR measurement pass), so the
    first-seen tick is ``abs_tick - age_ticks`` on the episode's
    latest deferred row (``Journal.deferred_history`` selects
    the still-open episodes). Returns {"first_seen": {goal_key:
    abs tick}, "rebuilt": {goal_key: {"first_seen", "last_abs",
    "row_id"}}, "records": [deferred-queue records]} — the
    rebuilt markers feed the rewind guard
    (``_prune_rebuilt_deferred``), the records republish the
    queue for the snapshot before the first post-restart tick.

    Malformed rows are skipped, never raised over: a non-list
    input, a non-dict row, a missing/empty goal_key, a non-int
    ``abs_tick``, or an age that would put first-seen before
    tick 0. A missing/malformed ``age_ticks`` (a pre-THR row, a
    corrupt detail) reads as age 0 — first-seen is the deferral
    tick itself, the conservative direction (never a promotion
    the journal cannot prove). A journal failure rebuilds to
    empty (the Planner wraps this call so construction never
    dies on it).
    """
    state: dict[str, Any] = {"first_seen": {}, "rebuilt": {},
                             "records": []}
    if not isinstance(rows, list):
        return state
    for row in rows:
        if not isinstance(row, dict):
            continue
        goal = row.get("goal_key")
        abs_tick = row.get("abs_tick")
        if not isinstance(goal, str) or not goal:
            continue
        if not isinstance(abs_tick, int) \
                or isinstance(abs_tick, bool) or abs_tick < 0:
            continue
        detail = row.get("detail")
        age = detail.get("age_ticks") \
            if isinstance(detail, dict) else None
        if not isinstance(age, int) or isinstance(age, bool) \
                or age < 0:
            age = 0
        first_seen = abs_tick - age
        if first_seen < 0:
            continue
        state["first_seen"][goal] = first_seen
        row_id = row.get("id")
        state["rebuilt"][goal] = {
            "first_seen": first_seen, "last_abs": abs_tick,
            "row_id": row_id if type(row_id) is int else None}
        eff = detail.get("effective_priority") \
            if isinstance(detail, dict) else None
        if not isinstance(eff, int) or isinstance(eff, bool):
            priority = row.get("priority")
            eff = (effective_priority(priority, age)
                   if isinstance(priority, int)
                   and not isinstance(priority, bool) else None)
        record = {
            "priority": row.get("priority"),
            "domain": row.get("domain"),
            "decision": row.get("decision"),
            "reason": row.get("reason"),
            "action": row.get("action"),
            "kwargs": row.get("kwargs")
            if isinstance(row.get("kwargs"), dict) else {},
            "goal_key": goal, "status": "deferred", "ok": None,
            "age_ticks": age}
        if eff is not None:
            record["effective_priority"] = eff
        state["records"].append(record)
    return state


# ----------------------------------------------------------------------
# Planner: decide + execute (stateful: backoff, cooldowns)
# ----------------------------------------------------------------------

# Throughput step A (batch verification): interference targets.
#
# Two actions in one tick interfere when they touch the same target:
# the same building id, the same lever, the same job, the same unit,
# the same build pos, or the same designation box. A shared target
# means the second action's effect can mask the first's in the
# batch-end state, so the pair falls back to per-action verification
# (the old R2-2 path, one collect each) instead of the batch collect.
# The key names are the ones postcondition.verify reads for the same
# actions — the interference keys and the verifier keys must agree,
# or a pair the verifier would confuse is batched as independent.

_TARGET_INT_KEYS: dict[str, str] = {
    "building_id": "building",
    "lever_id": "lever",
    "target_id": "target",
    "order_id": "order",
    "job_id": "job",
}


def _action_targets(d: Decision) -> frozenset:
    """Target keys one executed action touches (throughput step A).

    Defensive by construction: kwargs come from decide() (internal,
    not untrusted), but a malformed value never raises and never
    invents a key — a non-int id, a non-int pos/box element, or a
    non-sequence box/pos is skipped, so the worst case is a missed
    fallback (batched verification of a pair that should have been
    per-action), never a crash. ``unit`` accepts an int id or a
    non-empty name string, matching postcondition's labor check.
    """
    kwargs = d.kwargs
    if not isinstance(kwargs, dict):
        return frozenset()
    targets: set = set()
    for name, kind in _TARGET_INT_KEYS.items():
        value = kwargs.get(name)
        if isinstance(value, int) and not isinstance(value, bool):
            targets.add((kind, value))
    unit = kwargs.get("unit")
    if isinstance(unit, int) and not isinstance(unit, bool):
        targets.add(("unit", unit))
    elif isinstance(unit, str) and unit:
        targets.add(("unit", unit))
    pos = kwargs.get("pos")
    if isinstance(pos, (list, tuple)) and len(pos) == 3 and all(
            isinstance(v, int) and not isinstance(v, bool)
            for v in pos):
        targets.add(("pos", tuple(pos)))
    box = kwargs.get("box")
    if isinstance(box, (list, tuple)) and len(box) == 6 and all(
            isinstance(v, int) and not isinstance(v, bool)
            for v in box):
        targets.add(("box", tuple(box)))
    return frozenset(targets)


def _interfering_indices(decisions: list[Decision]) -> frozenset:
    """Indices of act() decisions sharing a target with another
    act() decision in the same tick (throughput step A).

    Only actions that run through act() are candidates: ``log`` /
    ``pause`` / ``ui:`` decisions never reach the verifier, so they
    cannot interfere with it. The check is deliberately conservative:
    it runs over the whole tick's list, not just the actions that end
    up executing — a deferred twin still forces its partner onto the
    per-action path (one extra collect on a rare tick), because the
    executed set is only known once failures have freed slots, and a
    missed fallback would misattribute a verification. The common
    case (no shared target) costs nothing.

    One rule beyond shared targets: two ``designate_dig`` decisions
    interfere when either clears (``mode == "clear"``). The dig check
    reads the global ``dig_total`` — a clear pulls it down while a
    designate pushes it up, so a batched clear + designate can net
    to ~0 and false-fail both. decide() emits no clear today (only
    dig / up-stair / down-stair), so this is a guard for a future
    rule, not a live path.
    """
    candidates: list[tuple[int, frozenset]] = []
    for idx, d in enumerate(decisions):
        if d.action in ("log", "pause") \
                or d.action.startswith("ui:"):
            continue
        candidates.append((idx, _action_targets(d)))
    interfering: set[int] = set()
    for i, (idx_a, targets_a) in enumerate(candidates):
        for idx_b, targets_b in candidates[i + 1:]:
            if targets_a & targets_b:
                interfering.add(idx_a)
                interfering.add(idx_b)
                continue
            _da = decisions[idx_a]
            _db = decisions[idx_b]
            if (_da.action == "designate_dig"
                    and _db.action == "designate_dig"
                    and ((isinstance(_da.kwargs, dict)
                          and _da.kwargs.get("mode") == "clear")
                         or (isinstance(_db.kwargs, dict)
                             and _db.kwargs.get("mode") == "clear"))):
                interfering.add(idx_a)
                interfering.add(idx_b)
    return frozenset(interfering)


#: fallback_reason for a safety-net decision: a rule-guardrail
#: row that fired alongside a successful model tick. It is NOT
#: a model failure (assembler.previous_tick_fallback exempts it)
#: and NOT "decider_rule" (the model was attempted and decided).
#: The journal's rule-row invariant (a rule row always names
#: its reason — Journal.log_decision raises otherwise) is what
#: forces a value here at all; the value names the guardrail.
SAFETY_NET_REASON = "safety_net"


def _model_suppresses_threat(model: Decision,
                             net_d: Decision) -> bool:
    """True when the model's own decision this tick already
    orders what the net's threat step would (safety-net-
    threat): same burrow create/retarget by name, same alert
    direction (raise Shelter vs lower — a model lowering the
    alert mid-siege must NOT suppress the net's raise), same
    door lock/unlock by building, same wall build/remove by
    tile, same stockpile category, same shelter dig box/mode,
    any door placement, any make_door queue. The merge's
    goal_key/action+kwargs dedup is the backstop; this covers
    the model's digest goal keys and partial kwargs."""
    mk = model.kwargs if isinstance(model.kwargs, dict) else {}
    nk = net_d.kwargs if isinstance(net_d.kwargs, dict) else {}
    if model.action != net_d.action:
        return False
    if net_d.action in ("create_burrow", "retarget_burrow"):
        return mk.get("burrow_name") == nk.get("burrow_name")
    if net_d.action == "set_civilian_alert":
        return mk.get("burrow_name") == nk.get("burrow_name")
    if net_d.action in ("lock_door", "unlock_door"):
        return mk.get("building_id") == nk.get("building_id")
    if net_d.action in ("build_wall", "remove_wall"):
        return list(mk.get("pos") or []) == list(
            nk.get("pos") or [])
    if net_d.action == "create_stockpile":
        return mk.get("category") == nk.get("category")
    if net_d.action == "dig_to_completion":
        return (mk.get("mode") == nk.get("mode")
                and list(mk.get("box") or [])
                == list(nk.get("box") or []))
    if net_d.action == "build_furniture":
        return mk.get("kind") == nk.get("kind")
    if net_d.action == "queue_job":
        return mk.get("job") == nk.get("job")
    return mk == nk


def _safety_net_decisions(state: dict[str, Any],
                          events: Optional[list[dict[str, Any]]],
                          sites: Optional[dict[str, Any]],
                          decisions: list[Decision],
                          manager: Optional[bool] = None,
                          broker: Optional[bool] = None,
                          blocked: Optional[frozenset] = None,
                          chop_box: Optional[tuple[int, ...]] = None,
                          farm_plan: Optional[dict[Any, Any]] = None,
                          dig_site: Optional[dict[str, Any]] = None,
                          readiness: Optional[dict[str, Any]] = None,
                          threat_sealed_doors: Any = None,
                          gather_box: Optional[tuple[int, ...]] = None,
                          trends: Optional[dict[str, Any]] = None,
                          eat_suspended: Any = None,
                          drink_suspended: Any = None,
                          construction_suspended: Any = None,
                          deaths: Any = None,
                          refuted_deaths: Any = None,
                          hospital_step: Any = None,
                          hospital_zone_site: Any = None,
                          fort_save_dir: str = "",
                          distress_sig: Any = None,
                          distress_tick: Any = None,
                          now_tick: Any = None,
                          ghost_name: Any = None,
                          engraved_slabs: Any = 0,
                          slab_site: Any = None,
                          logged_suspended_constructions:
                          Any = None,
                          suspended_reachable: Any = None,
                          animals: Any = None,
                          fishing: Any = None,
                          depot_plan: Any = None
                          ) -> list[Decision]:
    """The safety-net decisions for one model tick, or [].

    The rule engine's extremis band (1d2/1e0/1d/1e2/1e3),
    threat/seal, survival chains, trend/death/distress/
    hospital, breaking-dwarf + idle-hands steps (1f/1g
    craft/meal relief, 1h meeting area, 1i idle hands) plus the
    rule 3 manager appoint, run even when the model decided
    the tick. The wiring before
    this: _decide_tick returned the model's decisions whenever
    the model answered, so the rule engine — and with it rules
    1h/1i — only ever ran on model-failure ticks. S2 journal
    proof, 2026-12-04: zero decisions ever with an ``idle:`` or
    ``needs:meeting-area`` goal key, all 382 rule rows fallbacks
    (network / circuit_breaker_open / timeout / http_502), and
    decisions 785–791 all ``llm:deepseek-v4-flash``. A rule
    that never fires is not a safety net, so the net runs on
    every model tick and merges in _merge_safety_net below.

    The steps are the same factored functions decide() calls
    (stress_relief.craft_step / cook_step, idle
    .meeting_area_step / idle_hands_step), with the same
    conditions — including the LP-26 guard boost (a
    break-imminent tick runs the relief at priority 1) and
    the last-dwarf-insane gate — and the same site discipline:
    a build/zone claims the first free site no decision this
    tick already claimed, counting the model's decisions as
    claimed. Each row credits the rule engine (decider "rule",
    fallback_reason SAFETY_NET_REASON), never the model that
    decided the tick. A failure inside a step degrades to no
    net decision for that step, never a dead tick — the model
    decisions stand on their own.
    """
    try:
        s = _summary(state)
    except Exception:  # noqa: BLE001 - no net on a bad summary
        return []
    workshop_sites = []
    if isinstance(sites, dict):
        workshop_sites = sites.get("workshop_sites") or []
    living = [c for c in s["citizen_list"]
              if isinstance(c, dict)]
    last_dwarf_insane = (
        len(living) == 1 and _is_mood_insane(living[0]))
    claimed: list[Decision] = list(decisions)
    net: list[Decision] = []
    _blocked = blocked or frozenset()

    def _credit(d: Decision) -> Decision:
        d.decider = "rule"
        d.fallback_reason = SAFETY_NET_REASON
        return d

    # Threat/seal/shelter (safety-net-threat): FIRST in net
    # order, ahead of craft relief — the siege steps are P1
    # threat (survival budget, domain rank 0 in the merge
    # sort), and the sealable-shelter route is P2 threat
    # (survival budget since this track; as non-survival it
    # deferred behind aged craft relief in the other budget).
    # Before this the threat block lived in decide() only:
    # on model ticks burrow/alert/lock/wall/stand-down and
    # the shelter route fired only if the model chose them
    # (daemon siege window = more frequent model ticks, not
    # deterministic steps; escalation candidates are
    # food/drink only). No double-fire: blocked goal keys
    # skip, a model copy suppresses the net copy
    # (_model_suppresses_threat), merge dedup backstops.
    # Not gated on last_dwarf_insane: decide() emits the
    # shelter steps for a sole insane citizen too (the route
    # self-gates on >=2 sane), and parity is the point.
    try:
        for _threat_d in _threat_decisions(
                state, s, readiness=readiness,
                threat_sealed_doors=threat_sealed_doors,
                dig_site=dig_site, net=True):
            if _threat_d.goal_key in _blocked:
                continue
            if any(_model_suppresses_threat(d, _threat_d)
                   for d in claimed):
                continue
            net.append(_credit(_threat_d))
            claimed.append(_threat_d)
    except Exception:  # noqa: BLE001 - threat stays out
        pass
    # Extremis band (RR3-5 remainder2): rules 1d2
    # (last-dwarf-insane diagnosis), 1e0 (imminent-break
    # guard log), 1d (no able worker cook/brew/gather),
    # 1e2 (construction boundary suspend/resume) and 1e3
    # (game-suspended construction log/resume) lived in
    # decide() only. On model ticks the guard reason
    # boosted relief but never journaled, a no-able-worker
    # fort's P1 cook/brew/gather waited for the escalation
    # ladder, a pending workshop construction never got
    # its boundary suspend, and a game-suspended
    # construction stayed silent — the exact extremis
    # states where a later tick is worse. The shared
    # helpers run here in decide() order, after threat,
    # before the level chains (1d's brew/cook/gather
    # suppresses the level copy via
    # _model_suppresses_survival, as decide()'s sort-dedup
    # kept the 1d copy). Logs journal: 1d2/1e0/1d-held/
    # 1e3-blocked are diagnoses, not held logs — 1e3's is
    # rate-limited by tick()'s logged set off the merged
    # list, the rest journal per tick exactly as rule
    # ticks do. Gathers respect _gather_gate_open.
    # Blocked keys skip; each family isolated. The slab
    # dig gates recompute from the summary (stone_dig
    # .dig_gate, decide()'s own read); malformed slab
    # inputs fail closed inside the helper's reads.
    guard_reason: Optional[str] = None
    try:
        from .stone_dig import dig_gate as _net_dig_gate
        _net_gate = _net_dig_gate(s, dig_site)
    except Exception:  # noqa: BLE001 - slab diagnosis degrades
        _net_gate = {"plan": None, "ready": False,
                     "hold_reason": None, "no_pick": False}
    _extremis_families = (
        lambda: _last_dwarf_insane_decisions(
            s, _effective_ghost_name(s, ghost_name),
            workshop_sites,
            engraved_slabs
            if type(engraved_slabs) is int else 0,
            slab_site, _net_gate.get("plan"),
            _net_gate.get("ready"),
            _net_gate.get("hold_reason"),
            _net_gate.get("no_pick")),
        lambda: _no_able_worker_decisions(
            s, gather_box, manager, claimed),
        lambda: _construction_boundary_decisions(
            s, construction_suspended=construction_suspended,
            eat_suspended=eat_suspended,
            drink_suspended=drink_suspended),
        lambda: _suspended_construction_decisions(
            s,
            logged_suspended_constructions=
            logged_suspended_constructions,
            suspended_reachable=suspended_reachable))
    # 1e0 runs between 1d2 and 1d (decide() order); its
    # reason is captured for the relief boost below
    # instead of recomputing break_imminent a second time.
    _extremis_rows: list[Decision] = []
    for _idx, _family in enumerate(_extremis_families):
        if _idx == 1:
            try:
                guard_reason, _guard_rows = \
                    _break_guard_decisions(s, events)
                _extremis_rows.extend(_guard_rows)
            except Exception:  # noqa: BLE001 - guard stays out
                guard_reason = None
        try:
            _extremis_rows.extend(_family())
        except Exception:  # noqa: BLE001 - family stays out
            continue
    try:
        _gather_open = _gather_gate_open(s)
    except Exception:  # noqa: BLE001 - fail closed
        _gather_open = False
    for _xd in _extremis_rows:
        if _xd.goal_key in _blocked:
            continue
        if _xd.action == "designate_gather" \
                and not _gather_open:
            continue
        if _model_suppresses_survival(claimed, _xd):
            continue
        net.append(_credit(_xd))
        claimed.append(_xd)
    # Drink/food chains + survival labors + eat/drink
    # boundary (safety-net-drink, RR3-5 head): rules 1b
    # (HERBALIST/BREWER/COOK/MILK/BUTCHER; PLANT stays with
    # the farm rule below), 1c (MINE), 1e/1e4 (boundary
    # suspend/resume), 2 (brew/gather/barrels/Still at
    # critical P1 and warn P2, second Still) and 2b (cook/
    # gather at critical/warn) lived in decide() only. On
    # model ticks the survival-escalation ladder was the only
    # deterministic route: ONE candidate per tick, after 2
    # confirmed-ignored ticks (1 for boundary/immediate) —
    # so parallel warn brew+cook, the labor toggles that
    # staff them, and the gathers queued behind each other
    # at planner cadence while stocks fell. The shared
    # blocks now ride the net at their decide() priorities
    # (needs P1/P2 = survival budget; execution still spends
    # 2 survival slots/tick, deferred rows age). Order:
    # boundary first (a dwarf stuck mid-job cannot eat/drink
    # whatever supply does), labors next (a brew/cook queued
    # with no BREWER/COOK sits unclaimed; at warn both are
    # P2 and stable order puts hands first), then drink,
    # then food. Held logs stay rule-tick only (well
    # precedent). Gathers respect the VG-35/backlog gates
    # (_gather_gate_open) exactly as decide()'s tail strip.
    # No double-fire: blocked keys skip, a model (or earlier
    # net) copy suppresses via _model_suppresses_survival,
    # and the escalation ladder skips candidates the net
    # already carries this tick. Trend/death/distress/
    # hospital ride the net below (RR3-5 remainder);
    # animal/fishing/kitchen-exclusion ride below too
    # (RR3-5 remainder3).
    if not last_dwarf_insane:
        try:
            from .survival import parse_trends as _parse_trends
            _survival_rows: list[Decision] = []
            for _block in (
                    lambda: _boundary_decisions(
                        s, eat_suspended=eat_suspended,
                        drink_suspended=drink_suspended,
                        construction_suspended=
                        construction_suspended),
                    lambda: _survival_labor_decisions(
                        s, _parse_trends(trends),
                        exclude=frozenset({"PLANT"}),
                        all_wants=True),
                    lambda: _miner_labor_decisions(s, dig_site),
                    lambda: _drink_decisions(
                        s, gather_box, workshop_sites, claimed),
                    lambda: _food_decisions(
                        s, gather_box, manager)):
                try:
                    _survival_rows.extend(_block())
                except Exception:  # noqa: BLE001 - block stays out
                    continue
            try:
                _gather_open = _gather_gate_open(s)
            except Exception:  # noqa: BLE001 - fail closed
                _gather_open = False
            for _sd in _survival_rows:
                if _sd.action == "log":
                    continue
                if _sd.goal_key in _blocked:
                    continue
                if _sd.action == "designate_gather" \
                        and not _gather_open:
                    continue
                if _model_suppresses_survival(claimed, _sd):
                    continue
                net.append(_credit(_sd))
                claimed.append(_sd)
        except Exception:  # noqa: BLE001 - chains stay out
            pass
    # Animal / fertilizer / fishing / kitchen exclusions
    # (RR3-5 remainder3): rules 2b3/2b3b/2b4/2b1 lived in
    # decide() only, so on model ticks a starving fort's
    # milk/slaughter/fish step and the kitchen lever that
    # protects the brew/food stock waited for the
    # escalation ladder (one candidate, after ignored
    # ticks) or the model. The shared helpers run here in
    # decide() order, after the level chains, before
    # trend, at decide() priorities. Held logs stay
    # rule-tick only (well precedent). Gathers (K4 buffer)
    # respect the gather gate. No double-fire: blocked
    # keys skip, _model_suppresses_survival covers
    # goal/labor/gather copies, and a model copy of the
    # same route step (same queue job / manager order /
    # kitchen exclusion plant+type / assign unit /
    # fertilize plot / furniture kind) suppresses the net
    # copy. Each family isolated; malformed animals/
    # fishing payloads are silence inside the modules.
    def _route_suppressed(net_d: Decision) -> bool:
        if _model_suppresses_survival(claimed, net_d):
            return True
        nkw = net_d.kwargs if isinstance(net_d.kwargs, dict) \
            else {}
        for d in claimed:
            if d.action != net_d.action:
                continue
            kw = d.kwargs if isinstance(d.kwargs, dict) else {}
            if net_d.action == "queue_job" and \
                    kw.get("job") == nkw.get("job"):
                return True
            if net_d.action == "manager_order_create" and \
                    kw.get("job_type") == nkw.get("job_type"):
                return True
            if net_d.action == "set_kitchen_exclusion" and \
                    kw.get("plant") == nkw.get("plant") and \
                    kw.get("exc_type") == nkw.get("exc_type"):
                return True
            if net_d.action in ("assign_pasture",
                                "assign_restraint",
                                "assign_training") and \
                    kw.get("unit") == nkw.get("unit"):
                return True
            if net_d.action == "set_fertilize" and \
                    kw.get("building_id") == \
                    nkw.get("building_id"):
                return True
            if net_d.action == "build_furniture" and \
                    kw.get("kind") == nkw.get("kind"):
                return True
            if net_d.action == "build_workshop" and \
                    kw.get("kind") == nkw.get("kind"):
                return True
            if net_d.action == "create_zone" and \
                    kw.get("zone_type") == \
                    nkw.get("zone_type"):
                return True
            if net_d.action == "build_depot" and \
                    d.action == "build_depot":
                return True
            # Model dig only: an earlier net dig (stone
            # supply) coexists with the stairwell carve in
            # decide() too — different budgets, both run.
            if net_d.action == "dig_to_completion" and \
                    d.fallback_reason != SAFETY_NET_REASON and \
                    d.action in ("dig_to_completion",
                                 "designate_dig"):
                return True
        return False

    try:
        _gather_open = _gather_gate_open(s)
    except Exception:  # noqa: BLE001 - fail closed
        _gather_open = False
    for _family in (
            lambda: _animal_route_decisions(
                s, animals, sites, workshop_sites, claimed,
                last_dwarf_insane),
            lambda: _fertilizer_route_decisions(
                s, workshop_sites, claimed,
                last_dwarf_insane, manager=manager),
            lambda: _fishing_route_decisions(
                s, fishing, workshop_sites, claimed,
                last_dwarf_insane),
            lambda: _kitchen_exclusion_decisions(
                s, gather_box, last_dwarf_insane)):
        try:
            _family_rows = _family()
        except Exception:  # noqa: BLE001 - family stays out
            continue
        for _rd in _family_rows:
            if _rd.action == "log":
                continue
            if _rd.goal_key in _blocked:
                continue
            if _rd.action == "designate_gather" \
                    and not _gather_open:
                continue
            if _route_suppressed(_rd):
                continue
            net.append(_credit(_rd))
            claimed.append(_rd)
    # Trend / death-diagnosis / distress / hospital
    # (RR3-5 remainder): rules 2b2 (+ trend-warn barrel
    # top-up), 2d, 2c and 2e lived in decide() only, so on
    # model ticks a trend-critical brew waited for the
    # escalation ladder's patience, a thirst-death response
    # fired one candidate after the ignored count, the
    # distress log never journaled, and a wounded fort got
    # no hospital zone/staffing step unless the model chose
    # it. The shared helpers run here at decide()
    # priorities, after the level chains (death escalation
    # re-keys the net's own level rows in place; a model
    # row is never re-keyed — family suppression covers it).
    # Held logs stay rule-tick only (well precedent) except
    # distress: already rate-limited by signature/day, so
    # it journals on model ticks exactly like rule ticks
    # and tick()'s signature update reads it back. Gathers
    # respect the VG-35/backlog gate like decide()'s tail
    # strip. Hospital: a model hospital zone / same-labor
    # enable suppresses the net copy. Not gated on
    # last_dwarf_insane as a block: trend/death self-gate,
    # distress/hospital never gated in decide() either.
    try:
        _now_abs = absolute_tick_from_state(state)
        if _now_abs is None and type(now_tick) is int:
            _now_abs = now_tick
        _death_needs = recent_death_needs(
            deaths, refuted_deaths, _now_abs, s["year"],
            fort_save_dir if isinstance(fort_save_dir, str)
            else "")
    except Exception:  # noqa: BLE001 - death rule abstains
        _now_abs = None
        _death_needs = {"thirst": 0, "hunger": 0,
                        "thirst_tick": None,
                        "hunger_tick": None}
    try:
        _gather_open = _gather_gate_open(s)
    except Exception:  # noqa: BLE001 - fail closed
        _gather_open = False
    for _family in (
            lambda: _trend_decisions(
                s, trends, gather_box, workshop_sites,
                claimed, manager=manager),
            lambda: _death_decisions(
                s, _death_needs, _now_abs, gather_box,
                workshop_sites, net, manager=manager),
            lambda: _distress_decisions(
                s, distress_sig
                if isinstance(distress_sig, tuple) else None,
                distress_tick
                if type(distress_tick) is int else None),
            lambda: _hospital_decisions(
                hospital_step, hospital_zone_site, _blocked)):
        try:
            _family_rows = _family()
        except Exception:  # noqa: BLE001 - family stays out
            continue
        for _fd in _family_rows:
            if _fd.action == "log" \
                    and _fd.goal_key != "needs:distress":
                continue
            if _fd.goal_key in _blocked:
                continue
            if _fd.action == "designate_gather" \
                    and not _gather_open:
                continue
            if _model_suppresses_survival(claimed, _fd):
                continue
            if _fd.action == "create_zone" and any(
                    d.action == "create_zone"
                    and isinstance(d.kwargs, dict)
                    and d.kwargs.get("zone_type") == "hospital"
                    for d in claimed):
                continue
            net.append(_credit(_fd))
            claimed.append(_fd)
        # Death escalation may have replaced net rows in
        # place; claimed must carry the escalated copies,
        # not the pre-escalation objects.
        claimed[:] = list(decisions) + net
    # Strange mood / justice (RR3-5 remainder3): rules
    # 2f/2g lived in decide() only, so on model ticks a
    # moody dwarf's missing workshop was built only if
    # the model chose it (a failed mood is insanity), and
    # a jail short of restraints never got its designate/
    # forge step deterministically. The shared helpers run
    # here in decide() order, after trend/death/distress/
    # hospital. Their logs are diagnosis rows (mood
    # material, justice downgrade/mandate/no-sheriff/jail
    # gap) and journal on model ticks like distress —
    # filtering them would leave justice log-only families
    # out of the net entirely. Blocked keys skip; a model
    # copy suppresses via _route_suppressed / merge kind
    # dedup. Each family isolated; malformed mood/justice
    # sections degrade inside the helpers.
    for _family in (
            lambda: _mood_decisions(
                state, s, workshop_sites, claimed),
            lambda: _justice_decisions(state, s, manager)):
        try:
            _family_rows = _family()
        except Exception:  # noqa: BLE001 - family stays out
            continue
        for _md in _family_rows:
            if _md.goal_key in _blocked:
                continue
            if _route_suppressed(_md):
                continue
            net.append(_credit(_md))
            claimed.append(_md)
    # guard_reason was captured by the 1e0 family above
    # (RR3-5 remainder2) — same break_imminent read the
    # relief boost always used, now also journaled.
    if not last_dwarf_insane:
        from .stress_relief import cook_step as _cook_step_fn
        from .stress_relief import craft_step as _craft_step_fn
        for _relief in (_craft_step_fn(s, workshop_sites),
                        _cook_step_fn(s, workshop_sites,
                                      manager=manager)):
            if _relief is None:
                continue
            # A loop-detector-blocked relief step must not be
            # re-emitted every model tick: live Zokunthob the
            # futile craft-relief queue_job was journaled as
            # blocked on decisions 532-575 while food was
            # critical, consuming the safety-net slot the
            # burial/well steps already respect via _blocked.
            if _relief.get("goal_key") in _blocked:
                continue
            try:
                _relief_kwargs = dict(_relief["kwargs"])
                if _relief["action"] == "build_workshop":
                    _site = _first_free_site(workshop_sites, claimed)
                    if _site is None:
                        continue
                    _relief_kwargs["pos"] = list(_site)
                _d = Decision(
                    1 if guard_reason is not None
                    else _relief["priority"], _relief["domain"],
                    _relief["decision"], _relief["reason"],
                    _relief["action"], _relief_kwargs,
                    goal_key=_relief["goal_key"])
                net.append(_credit(_d))
                claimed.append(_d)
            except Exception:  # noqa: BLE001 - that step stays out
                continue
        try:
            from .idle import meeting_area_step as _meeting_step_fn
            _meeting = _meeting_step_fn(
                s, _first_free_site(workshop_sites, claimed))
            if _meeting is not None:
                _d = Decision(
                    _meeting["priority"], _meeting["domain"],
                    _meeting["decision"], _meeting["reason"],
                    _meeting["action"], _meeting["kwargs"],
                    goal_key=_meeting["goal_key"])
                net.append(_credit(_d))
                claimed.append(_d)
        except Exception:  # noqa: BLE001 - the zone stays out
            pass
        # Labor strip (rule 1h2, LP-26/VG-49): same
        # reasoning as the meeting area — the
        # non-working-dwarf relief must not starve on model
        # ticks. Guard boost like 1f/1g.
        try:
            from .idle import labor_strip_step as _strip_step_fn
            _strip = _strip_step_fn(s)
            if _strip is not None \
                    and _strip["goal_key"] not in _blocked:
                _d = Decision(
                    1 if guard_reason is not None
                    else _strip["priority"],
                    _strip["domain"],
                    _strip["decision"], _strip["reason"],
                    _strip["action"], _strip["kwargs"],
                    goal_key=_strip["goal_key"])
                net.append(_credit(_d))
                claimed.append(_d)
        except Exception:  # noqa: BLE001 - the strip stays out
            pass
    try:
        from .idle import idle_hands_step as _idle_step_fn
        _idle_step = _idle_step_fn(s)
        # Same-labor suppression (safety-net-drink): the
        # survival-labor rows above may already enable this
        # labor this tick; a second enable on another dwarf
        # is the double-fire. Distinct labors still toggle
        # in parallel — budget + aging sequence execution.
        if _idle_step is not None and not (
                _idle_step["action"] == "labor_toggle" and any(
                    d.action == "labor_toggle"
                    and isinstance(d.kwargs, dict)
                    and d.kwargs.get("labor")
                    == _idle_step["kwargs"].get("labor")
                    and d.kwargs.get("on") is True
                    for d in claimed)):
            _d = Decision(
                _idle_step["priority"], _idle_step["domain"],
                _idle_step["decision"], _idle_step["reason"],
                _idle_step["action"], _idle_step["kwargs"],
                goal_key=_idle_step["goal_key"])
            net.append(_credit(_d))
            claimed.append(_d)
    except Exception:  # noqa: BLE001 - the toggle stays out
        pass
    # Corpse burial (rule 4a2, G1/VG-37): same reasoning as the
    # manager appoint below — under decider llm decide() only
    # runs on model failure, so without the net the burial
    # route would starve while corpses rot into ghosts. Site
    # discipline: first verified bed site no decision this
    # tick claimed (model decisions count as claimed).
    try:
        from .burial import next_burial_step as _burial_fn
        _claimed_pos = {
            tuple(d.kwargs["pos"]) for d in claimed
            if isinstance(d.kwargs, dict)
            and isinstance(d.kwargs.get("pos"), (list, tuple))
            and len(d.kwargs["pos"]) == 3}
        _bsite = None
        if isinstance(sites, dict):
            for _cand in _bed_sites(sites.get("bed_sites")):
                if tuple(_cand) not in _claimed_pos \
                        and not _site_occupied(
                            s["buildings"], _cand):
                    _bsite = _cand
                    break
        _bstep = _burial_fn(
            s, place_site=_bsite,
            exclude_professions=_NONWORKING_PROFESSIONS,
            manager=manager)
        if _bstep is not None \
                and _bstep["goal_key"] not in _blocked:
            _bd = Decision(
                _bstep["priority"], _bstep["domain"],
                _bstep["decision"], _bstep["reason"],
                _bstep["action"], dict(_bstep["kwargs"]),
                goal_key=_bstep["goal_key"])
            net.append(_credit(_bd))
            claimed.append(_bd)
    except Exception:  # noqa: BLE001 - burial stays out
        pass
    # Well (rule 4a3, R2-12): same reasoning as burial — an
    # urgent water need must not starve on model ticks. Only
    # the urgent half rides the net (proactive component
    # production is rule-tick work); site discipline mirrors
    # burial (first well site no decision claimed).
    try:
        from .wells import next_well_step as _well_fn
        from .wells import well_counts as _well_counts_fn
        if _well_counts_fn(s)["urgent"]:
            _wclaimed = {
                tuple(d.kwargs["pos"]) for d in claimed
                if isinstance(d.kwargs, dict)
                and isinstance(d.kwargs.get("pos"), (list, tuple))
                and len(d.kwargs["pos"]) == 3}
            _wsite = None
            if isinstance(sites, dict):
                for _cand in _bed_sites(sites.get("well_sites")):
                    if tuple(_cand) not in _wclaimed:
                        _wsite = _cand
                        break
            _wshops = {}
            for _kind, _sub in (("mason", "Masons"),
                                ("carpenter", "Carpenters"),
                                ("mechanic", "Mechanics")):
                _shop = _workshop(s, _sub)
                if _shop is not None \
                        and isinstance(_shop.get("id"), int):
                    _wshops[_kind] = _shop["id"]
            _wstep = _well_fn(
                s, well_site=_wsite, workshops=_wshops,
                workshop_site=_first_free_site(
                    workshop_sites, claimed),
                manager=manager)
            # Held logs stay rule-tick only: a log every model
            # tick is journal spam, not a safety net.
            if _wstep is not None \
                    and _wstep["action"] != "log" \
                    and _wstep["goal_key"] not in _blocked:
                _wd = Decision(
                    _wstep["priority"], _wstep["domain"],
                    _wstep["decision"], _wstep["reason"],
                    _wstep["action"], dict(_wstep["kwargs"]),
                    goal_key=_wstep["goal_key"])
                net.append(_credit(_wd))
                claimed.append(_wd)
    except Exception:  # noqa: BLE001 - well stays out
        pass
    # Pump/reservoir (rule 4a4, R2-12 breadth): urgent half
    # only, same reasoning as the well net above.
    try:
        from .pumps import next_pump_step as _pump_fn
        from .pumps import pump_counts as _pump_counts_fn
        if _pump_counts_fn(s)["urgent"]:
            _psite = None
            if isinstance(sites, dict):
                from .pumps import _valid_site as _psite_ok
                _raw = sites.get("pump_sites")
                for _cand in (_raw if isinstance(_raw, list)
                              else []):
                    _v = _psite_ok(_cand)
                    if _v is not None:
                        _psite = _v
                        break
            _pshops = {}
            for _kind, _sub in (("mason", "Masons"),
                                ("carpenter", "Carpenters")):
                _shop = _workshop(s, _sub)
                if _shop is not None \
                        and isinstance(_shop.get("id"), int):
                    _pshops[_kind] = _shop["id"]
            _pstep = _pump_fn(
                s, pump_site=_psite, workshops=_pshops,
                workshop_site=_first_free_site(
                    workshop_sites, claimed))
            if _pstep is not None \
                    and _pstep["action"] != "log" \
                    and _pstep["goal_key"] not in _blocked:
                _pd = Decision(
                    _pstep["priority"], _pstep["domain"],
                    _pstep["decision"], _pstep["reason"],
                    _pstep["action"], dict(_pstep["kwargs"]),
                    goal_key=_pstep["goal_key"])
                net.append(_credit(_pd))
                claimed.append(_pd)
    except Exception:  # noqa: BLE001 - pump stays out
        pass
    # Food stockpile (food-buffer-rot): same reasoning as burial
    # / well / manager — under decider llm decide() only runs on
    # model failure, and the old expansion-P5 rule deferred 6/6
    # proposals on the non-survival budget, so the live fort
    # reached tick 267926 with no stockpile and gathered food
    # rotting on the ground. The step is needs P2 (survival
    # budget). Held logs stay rule-tick only (well precedent):
    # no verified site = no net decision, never journal spam.
    if not last_dwarf_insane \
            and FOOD_STOCKPILE_GOAL not in _blocked:
        try:
            _food_box = (sites.get("food_stockpile_box")
                         if isinstance(sites, dict) else None)
            _sp_step = food_stockpile_decision(s, _food_box)
            if _sp_step is not None:
                net.append(_credit(_sp_step))
                claimed.append(_sp_step)
        except Exception:  # noqa: BLE001 - storage stays out
            pass
    # Farm (safety-net-farm + RR3-5 remainder4): every
    # actionable step of the shared _farm_decisions rule —
    # fallow seeded plot crop set, urgent underground staple
    # build when the surface biome is dead / food-drink
    # critical, the P5 farm-scaling builds (surface plot to
    # target, peacetime underground staple/irrigation), and
    # the PLANT toggle. Before this the farm rule lived in
    # decide() only, so on model ticks it never fired
    # deterministically (live food 0 edible, decision 860;
    # PLANT improvised by the model, decision 859).
    # Held/fallow logs stay rule-tick work (net=True filters
    # them). No double-fire with the model: a model crop set
    # on the same plot, any model farm-plot build, or a model
    # PLANT enable this tick suppresses the net's copy (the
    # merge's goal_key/action dedup is the backstop). Order:
    # before wood — the crop set is ripen-windowed (growdur
    # 300 = 25 days; live scratch 2026-12-13 the step deferred
    # 3 ticks behind wood/escalation and the season plan then
    # named no crop: window crossed); wood felling is not
    # time-boxed.
    if not last_dwarf_insane:
        try:
            _farm_site = (sites.get("farm_site")
                          if isinstance(sites, dict) else None)
            _still = _workshop(s, "Still")
            for _farm_d in _farm_decisions(
                    s, sites, _farm_site, farm_plan, None,
                    _still, net=True):
                if _farm_d.goal_key in _blocked:
                    continue
                if _farm_d.action == "set_farm_crop" and any(
                        d.action == "set_farm_crop"
                        and isinstance(d.kwargs, dict)
                        and d.kwargs.get("building_id")
                        == _farm_d.kwargs.get("building_id")
                        for d in claimed):
                    continue
                if _farm_d.action == "build_farm_plot" and any(
                        d.action == "build_farm_plot"
                        for d in claimed):
                    continue
                if _farm_d.action == "labor_toggle" and any(
                        d.action == "labor_toggle"
                        and isinstance(d.kwargs, dict)
                        and d.kwargs.get("labor") == "PLANT"
                        and d.kwargs.get("on") is True
                        for d in claimed):
                    continue
                net.append(_credit(_farm_d))
                claimed.append(_farm_d)
        except Exception:  # noqa: BLE001 - farm stays out
            pass
    # Wood supply (wood-supply): same reasoning as the food
    # stockpile — felling is the barrel/bed/door input and a
    # model tick must not starve it. Held logs stay rule-tick
    # only (well precedent): no chop box = no net log, but the
    # labor/stockpile steps still ride. Claimed stockpile
    # positions count the model's and the net's own.
    if not last_dwarf_insane:
        try:
            from .wood_supply import wood_supply_steps as _wsteps
            _claimed_pos = [
                tuple(d.kwargs["pos"]) for d in claimed
                if d.action == "create_stockpile"
                and isinstance(d.kwargs, dict)
                and isinstance(d.kwargs.get("pos"), (list, tuple))
                and len(d.kwargs["pos"]) == 3]
            for _wstep in _wsteps(
                    s, chop_box,
                    sites.get("wood_stockpile_box")
                    if isinstance(sites, dict) else None,
                    food_box=sites.get("food_stockpile_box")
                    if isinstance(sites, dict) else None,
                    claimed_stockpile_pos=_claimed_pos):
                if _wstep["action"] == "log":
                    continue
                if _wstep["goal_key"] in _blocked:
                    continue
                _wd = Decision(
                    _wstep["priority"], _wstep["domain"],
                    _wstep["decision"], _wstep["reason"],
                    _wstep["action"], dict(_wstep["kwargs"]),
                    goal_key=_wstep["goal_key"])
                net.append(_credit(_wd))
                claimed.append(_wd)
        except Exception:  # noqa: BLE001 - wood stays out
            pass
    # Barrel supply (barrel-throughput): the standing
    # empty-barrel floor rides the net for the same reason
    # wood does — under the LLM decider the drink branches
    # never run on a model tick, and at drink 331u they would
    # not fire anyway; model brew batches drained the empties
    # to 0 and brewing blocked (live 973/980/989). No
    # double-fire: a model make_barrel / drink:barrels decision
    # this tick suppresses the net copy, and the queued-job
    # guard inside the step stops duplicate orders while the
    # carpenter works.
    if not last_dwarf_insane and "drink:barrels" not in _blocked:
        try:
            if not any(
                    d.goal_key.startswith("drink:barrels")
                    or (d.action == "queue_job"
                        and isinstance(d.kwargs, dict)
                        and d.kwargs.get("job") == "make_barrel")
                    for d in claimed):
                for _bd in _barrel_supply_steps(
                        s, claimed, workshop_sites):
                    if _bd.goal_key in _blocked:
                        continue
                    net.append(_credit(_bd))
                    claimed.append(_bd)
        except Exception:  # noqa: BLE001 - barrels stay out
            pass
    # Stone supply (stone-supply): same reasoning as wood —
    # digging is the mason/smelter/forge/wood-furnace/slab
    # input and a model tick must not starve it (live decisions
    # 900/901 stone 0, model improvising the dig). Held logs
    # stay rule-tick only. No double-fire: a model dig this
    # tick suppresses the net dig, a model MINE/HAUL_STONE
    # enable suppresses that toggle; claimed stockpile
    # positions count the model's and the net's own.
    if not last_dwarf_insane:
        try:
            from .stone_supply import stone_supply_steps as _ssteps
            _claimed_pos = [
                tuple(d.kwargs["pos"]) for d in claimed
                if d.action == "create_stockpile"
                and isinstance(d.kwargs, dict)
                and isinstance(d.kwargs.get("pos"), (list, tuple))
                and len(d.kwargs["pos"]) == 3]
            for _sstep in _ssteps(
                    s, dig_site,
                    (sites.get("stone_stockpile_boxes")
                     or sites.get("stone_stockpile_box"))
                    if isinstance(sites, dict) else None,
                    food_box=sites.get("food_stockpile_box")
                    if isinstance(sites, dict) else None,
                    wood_box=sites.get("wood_stockpile_box")
                    if isinstance(sites, dict) else None,
                    claimed_stockpile_pos=_claimed_pos):
                if _sstep["action"] == "log":
                    continue
                if _sstep["goal_key"] in _blocked:
                    continue
                if _sstep["action"] == "dig_to_completion" and any(
                        d.action in ("dig_to_completion",
                                     "designate_dig")
                        for d in claimed):
                    continue
                # Same-labor suppression (safety-net-drink):
                # distinct survival labors toggle in parallel
                # now, so only a MINE enable already claimed
                # this tick suppresses the stone MINE toggle —
                # the old any-toggle rule would starve it
                # behind re-emitted 1b wants every tick.
                if _sstep["action"] == "labor_toggle" and any(
                        d.action == "labor_toggle"
                        and isinstance(d.kwargs, dict)
                        and d.kwargs.get("labor")
                        == _sstep["kwargs"].get("labor")
                        and d.kwargs.get("on") is True
                        for d in claimed):
                    continue
                _sd = Decision(
                    _sstep["priority"], _sstep["domain"],
                    _sstep["decision"], _sstep["reason"],
                    _sstep["action"], dict(_sstep["kwargs"]),
                    goal_key=_sstep["goal_key"])
                net.append(_credit(_sd))
                claimed.append(_sd)
        except Exception:  # noqa: BLE001 - stone stays out
            pass
    # Production / clothing / beds / industries, expansion
    # digging, trade depot (RR3-5 remainder4): rules 4, 4c,
    # 4b, 4d, the section-5 stairwell extension and the depot
    # build lived in decide() only, so on model ticks the
    # carpenter/kitchen/loom/clothier builds, the weave/shoe/
    # shirt/trouser jobs, bed placement and making, the metal
    # chain (furnace/smelter/forge/charcoal/smelt/lye), the
    # stairwell carve toward stranded thread and the depot
    # waited for a rule tick or the model — the last RR3-5
    # families. The shared helpers run here in decide()
    # order, after stone supply, at decide() priorities
    # (P4 production / P5 expansion+depot spend the
    # non-survival budget and age; the forge-labor toggle is
    # P2 needs as in decide()). The farm-scaling P5 builds
    # ride in the farm block above. Held logs stay rule-tick
    # only (the forge held log; well precedent). Blocked keys
    # skip; a model copy suppresses via _route_suppressed /
    # _model_suppresses_survival (same queue job, manager
    # order, workshop/furniture kind, depot, dig, labor
    # enable), and a build whose tile a claimed decision
    # already took waits a tick (the carpenter/kitchen fixed
    # sites and the bed/depot pos read no claimed list in
    # decide(); on a model tick the model's own build counts).
    # One-build-per-tick gates inside clothing/industries
    # read claimed, so an earlier net/model workshop build
    # sequences them exactly as an earlier decide() build
    # did. Not gated on last_dwarf_insane: decide() emits
    # these ungated too, and parity is the point. Each
    # family isolated; malformed clothing/industries/
    # stairwell/depot inputs degrade inside the helpers.
    try:
        _net_bed_sites: Any = _bed_sites(
            sites.get("bed_sites")
            if isinstance(sites, dict) else None)
    except Exception:  # noqa: BLE001 - beds stay out
        _net_bed_sites = None
    try:
        _net_shelter_route = _sealable_shelter_decision(
            state, s, dig_site,
            bool(_net_gate.get("no_pick")))
        if _route_held_by_alert(state, _net_shelter_route):
            _net_shelter_route = None
        _net_shelter_digging = (
            _net_shelter_route is not None
            and _net_shelter_route.action
            == "dig_to_completion")
    except Exception:  # noqa: BLE001 - fail closed
        _net_shelter_digging = True
    for _family in (
            lambda: _production_workshop_decisions(
                s, workshop_sites, claimed, _blocked),
            lambda: _clothing_decisions(
                state, s, workshop_sites, claimed),
            lambda: (_bed_decisions(s, _net_bed_sites, claimed)
                     if _net_bed_sites is not None else []),
            lambda: _industry_decisions(
                state, s, workshop_sites, claimed,
                manager=manager),
            lambda: _expansion_dig_decisions(
                state, s, dig_site, None,
                _net_shelter_digging,
                bool(_net_gate.get("allowed")),
                bool(_net_gate.get("no_pick"))),
            lambda: _depot_decisions(s, depot_plan)):
        try:
            _family_rows = _family()
        except Exception:  # noqa: BLE001 - family stays out
            continue
        for _pd in _family_rows:
            if _pd.action == "log":
                continue
            if _pd.goal_key in _blocked:
                continue
            if _route_suppressed(_pd):
                continue
            _pkw = _pd.kwargs if isinstance(_pd.kwargs, dict) \
                else {}
            _pos = _pkw.get("pos")
            if _pd.action in ("build_workshop",
                              "build_furniture",
                              "build_depot",
                              "create_zone") \
                    and isinstance(_pos, (list, tuple)) \
                    and len(_pos) == 3 and any(
                        d.action in ("build_workshop",
                                     "build_furniture",
                                     "build_depot",
                                     "create_zone")
                        and isinstance(d.kwargs, dict)
                        and isinstance(
                            d.kwargs.get("pos"), (list, tuple))
                        and list(d.kwargs["pos"]) == list(_pos)
                        for d in claimed):
                continue
            net.append(_credit(_pd))
            claimed.append(_pd)
    # Manager appoint (rule 3): the net runs on model ticks, where
    # decide() never runs — without this a missing manager waits
    # for a rule tick, and HAL decides ~70% of ticks, so the
    # appointment starved for 30+ minutes after decision 2999
    # (2026-12-06) even though the rule would have re-fired it.
    # Skipped while nobles:manager is in backoff (a failed
    # appointment retries after 180s, like any act() failure).
    if manager is False and "nobles:manager" not in _blocked:
        try:
            _appoint = _manager_appoint_decision(s["citizen_list"])
        except Exception:  # noqa: BLE001 - that step stays out
            _appoint = None
        if _appoint is not None:
            net.append(_credit(_appoint))
    # Broker appoint (rule 3b, R2-5): same reasoning as the
    # manager — model ticks never run decide(), and a caravan
    # window does not wait for a rule tick. Same gates as
    # decide(): known-absent broker, depot visible, not in
    # backoff.
    if (broker is False and "nobles:broker" not in _blocked
            and s.get("has_buildings") and any(
                isinstance(b, dict)
                and b.get("type") == "TradeDepot"
                for b in s["buildings"])):
        try:
            _broker_appt = _broker_appoint_decision(
                s["citizen_list"])
        except Exception:  # noqa: BLE001 - that step stays out
            _broker_appt = None
        if _broker_appt is not None:
            net.append(_credit(_broker_appt))
    return net


def _merge_safety_net(model_decisions: list[Decision],
                      net_decisions: list[Decision],
                      deferred_first_seen: Any,
                      now_tick: Any) -> list[Decision]:
    """Merge a model tick's decisions with the safety net's.

    A net copy is dropped when the model already ordered the
    same thing: the same goal_key (the model may supply a
    stable slug like ``food:cook``), the same action+kwargs,
    or — for a build/zone — the same kind at any site (one
    meeting area suffices; the rule's own has_meeting_area
    check cannot see the model's not-yet-created zone). The
    merged list is sorted by (effective priority with aging,
    domain rank), the same sort decide() applies, so a
    guard-boosted relief (priority 1) outranks the model's
    brews on a break-imminent tick, a deferred net decision
    ages into execution instead of deferring forever, and the
    model's own decisions keep their priority order (they were
    already validated and sorted by decision_llm._validate —
    the merge only adds aging). Dedup identical actions keeps
    the first (highest-priority) copy, like decide().
    """
    model_keys = {d.goal_key for d in model_decisions}
    model_kinds = {
        (d.action, d.kwargs.get("kind")
         or d.kwargs.get("zone_type")
         or d.kwargs.get("category"))
        for d in model_decisions
        if d.action in ("build_workshop", "create_zone",
                        "create_stockpile", "build_farm_plot")}
    kept: list[Decision] = []
    for d in net_decisions:
        if d.goal_key in model_keys:
            continue
        if d.action in ("build_workshop", "create_zone",
                        "create_stockpile", "build_farm_plot"):
            kind = d.kwargs.get("kind") \
                or d.kwargs.get("zone_type") \
                or d.kwargs.get("category")
            if (d.action, kind) in model_kinds:
                continue
        kept.append(d)
    merged = list(model_decisions) + kept
    ages = _deferred_ages(deferred_first_seen, now_tick)
    merged.sort(key=lambda d: _decision_sort_key(d, ages))
    seen: set[tuple[str, str]] = set()
    deduped: list[Decision] = []
    for d in merged:
        key = (d.action, json.dumps(d.kwargs, sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(d)
    return deduped


class Planner:
    """Runs :func:`decide` against live state and executes the top
    decisions through the verified action layer.

    Throughput step B: ``execute`` spends slots from two budgets
    per tick — ``max_actions_per_tick`` (default 2) for survival
    decisions (threat P1/P2 + needs P1/P2) and
    ``max_other_actions_per_tick`` (default 1) for everything
    else (production, nobles, expansion, and lower-priority
    needs/threat) — so the non-survival slot fires every tick
    even when survival items run constantly. Effective cap is
    the sum (3/tick). Goals in backoff are skipped (a failure
    waits ``backoff_s`` before retry) and decisions whose action
    is "log" are recorded, not executed. The game is left paused
    by the action layer after every action; the daemon owns
    unpausing.
    """

    def __init__(self, client: DFHackClient, journal: Journal,
                 backoff_s: float = DEFAULT_BACKOFF_S,
                 max_actions_per_tick: int = 2,
                 display: Optional[str] = None,
                 ui_appoint: Optional[Callable[..., dict]] = None,
                 ui_stockpile: Optional[Callable[..., dict]] = None,
                 lock: Optional[threading.RLock] = None,
                 # Throughput step B: appended last so no existing
                 # positional arg shifts — the non-survival budget.
                 max_other_actions_per_tick: int = 1,
                 # LLM live play (step 2): the model decider, or
                 # None for rule-only ticks. Appended last like the
                 # step-B budget, so no existing positional arg
                 # shifts. The decider object is duck-typed
                 # (decision_llm.ModelDecider): decide() returns a
                 # ModelAttempt — decisions, or None for a rule
                 # fallback. The daemon owns it and passes it in.
                 model_decider: Any = None,
                 # Composed tasks (R2-14 drain, G6 task:*): the
                 # daemon's task runner, or None. Appended last
                 # like the decider. drain_flood and task:<name>
                 # are live-loop actions but not act() names —
                 # the execute loop routes them here, to
                 # daemon.run_task, instead of act(). None
                 # (tests, standalone use) means a task decision
                 # fails loud, never silently.
                 task_runner: Any = None,
                 # R2-16: ui.activate_justice, appended last like
                 # the others. None (tests, standalone) means a
                 # ui:activate_justice decision fails loud.
                 ui_justice: Optional[Callable[..., dict]] = None,
                 ) -> None:
        self.client = client
        self.journal = journal
        self._model_decider = model_decider
        self._task_runner = task_runner
        # The decider + fallback reason for the tick in progress
        # (LLM live play, step 2): set by _decide_tick before the
        # execute loop, read by every log_decision below, so the
        # journal row carries who decided. Defaults are the
        # rule-configured values — a tick that never decides
        # (decide() raised) journals nothing, so the defaults are
        # never written for a tick that did not run.
        self._tick_decider = "rule"
        self._tick_fallback_reason: Optional[str] = "decider_rule"
        self.backoff_s = backoff_s
        self.max_actions_per_tick = _coerce_budget(
            max_actions_per_tick, "max_actions_per_tick")
        self.max_other_actions_per_tick = _coerce_budget(
            max_other_actions_per_tick,
            "max_other_actions_per_tick")
        # The daemon's own Xvfb display (live :99, scratch
        # :98/:97). None means unconfigured: _run_ui raises instead
        # of ever defaulting to :99 — a scratch daemon that guessed
        # the display would send keystrokes to the live fort's game.
        self.display = display
        self._ui_appoint = ui_appoint
        self._ui_stockpile = ui_stockpile
        self._ui_justice = ui_justice
        # The daemon's RPC lock, for the postcondition verifier's
        # paused read (R2-2): paused_read requires the caller to
        # hold the lock so no other thread can unpause between the
        # pause check and the read. None (tests, standalone use)
        # means verification is skipped (unverifiable), never an
        # unsafe read.
        self._lock = lock
        self._last_attempt: dict[str, float] = {}
        # Threat seal bookkeeping (military-invasion-response):
        # door building ids the invasion response itself locked
        # (goal_key threat:seal:bldg_<id>), maintained from
        # lock/unlock outcomes in _finish_action. decide() re-opens
        # exactly these doors — and only ones that still read
        # locked — once the map is clear of hostiles, so a seal
        # never strands the fort and a door the model locked for
        # its own reasons is never silently re-opened. Per daemon
        # run, never persisted: a restart forgets the seals, and
        # the doors stay locked until a human or the model
        # unlocks them — a restart must never silently unseal.
        self._threat_sealed_doors: set[int] = set()
        # Manager-office chain (2026-12-06, decision 3040): a
        # manager the loop appointed has no office until one is
        # ensured — orders sit unvalidated without it, and the
        # office is invisible to the snapshot (rooms.lua is not
        # an observe section), so no rule can fire on it. The
        # Planner remembers instead: a successful manager
        # appoint arms the ensure (see the ui: branch in tick()),
        # and the next tick with a manager injects the
        # ensure_manager_office decision (see tick(), after
        # _decide_tick). A landed ensure clears the arm (see
        # _finish_action). The arm is earned ONLY by an appoint
        # this run observes — a first-tick arm from the manager
        # verdict alone was tried and reverted: it injected an
        # unasked action into every fresh Planner's first tick
        # (44 offline tick tests broke on the extra row), and a
        # manager appointed before a restart is already covered
        # by task:cook's internal office ensure. Per daemon run,
        # never persisted.
        self._manager_office_pending = False
        # The backoff memory: goal_key -> failure record {"t",
        # "action", "kwargs", "reason"}. A failed goal waits
        # ``backoff_s`` before retry (see tick()). The record
        # carries the action + kwargs that failed, not just the
        # time: the goal_key alone is opaque for model decisions
        # (the decider derives ``queue_job:<digest>`` when the
        # model omits one), so blocked_goals() can only render
        # what the model must not repeat when the failing action
        # is on the record. "reason" is the cause when known —
        # the postcondition verdict's reason for an ok action
        # whose effect is absent (M5/M6), else the action's own
        # reason — so the Blocked section can say why, not just
        # what and when. Records are per daemon run, never
        # persisted — except the needs:craft record, which the
        # craft-futility rebuild re-derives from the journal at
        # construction (see _craft_futile above).
        self._last_failure: dict[str, dict[str, Any]] = {}
        # R2-1 loop detector: fed once per executed action.
        # _loop_logged maps (kind, goal_key) to the highest
        # severity already journalled, so a verdict is logged
        # once per episode and again on each escalation. The
        # detector's failure memory (history, episodes, open
        # loops) and _loop_logged are snapshotted to the state
        # dir after every observation and restored here
        # (outcome-bans-restart): the LP-6 rebuild already
        # restored the blocks, but the detector itself reset, so
        # a loop that had not yet reached severity 2 — or one
        # whose block had cleared — had to re-establish from
        # zero after every restart. The snapshot carries the
        # absolute tick of its last observation; the first live
        # clock settles it (see _loop_state_rewind_check): a
        # clock behind it means the fort rewound past the
        # snapshot, and the void timeline's memory is dropped,
        # never applied to the restored one (LP-25).
        self._loop_detector = LoopDetector()
        self._loop_logged: dict[tuple[str, str], int] = {}
        self._loop_state_abs: Optional[int] = None
        self._load_loop_state()
        # Audit #12 craft futility: consecutive needs:craft queues
        # that executed while the neediest dwarf's CraftObject
        # focus kept falling (the crafts were made by another
        # dwarf, not the needy one — live S2: 236 completions,
        # focus -69585 -> -130735). {"count", "focus", "needy",
        # "tick"}: the count of futile queues since the last
        # improvement, the worst focus at the last executed queue,
        # that dwarf's id, and the game tick it executed on (a
        # same-tick re-queue carries no new evidence). Rebuilt
        # from the durable journal at construction (audit #12
        # follow-up, rebuild just below): a restart no longer
        # re-runs the futile queues — the block, the count, and
        # the backoff record are re-derived from the
        # loop_blocked / loop_unblocked events. A rebuilt record
        # has needy None (the event names the dwarf, never his
        # id) and engaged_tick in _craft_futile_rebuilt_tick
        # until the live clock confirms the timeline (see
        # _prune_rebuilt_craft_futility).
        self._craft_futile: dict[str, Any] = {
            "count": 0, "focus": None, "needy": None, "tick": None}
        # The engagement tick of a journal-rebuilt craft-futility
        # block, or None (no rebuild, or the live clock already
        # confirmed the timeline). The rewind guard clears it.
        # The rebuild itself runs below, after _failed exists —
        # it writes the rebuilt block into _failed.
        self._craft_futile_rebuilt_tick: Optional[int] = None
        # R2-1 intervention (Mikey 2026-11-29): the failure memory.
        # The detector only pauses (a 180s backoff) and then retries
        # the same failure — it detects, it does not redirect.
        # _failed records what failed and why, keyed on
        # (action, goal_key, site) where site is the pos/box the
        # action targeted (or () for a non-spatial action). A
        # decision matching a record is NOT re-proposed while the
        # cause still holds; it is unblocked only when the cause
        # clears (the site becomes free, an entrance is known),
        # never by a timer. This is general — it keys on the
        # failing action+site and the failure reason, never on a
        # named action — so any action that loops is redirected,
        # and the freed ticks go to the next decision in the list
        # (brew / gather while the fort runs dry).
        self._failed: dict[tuple[str, str, tuple], dict[str, Any]] = {}
        # Craft-futility rebuild (audit #12 follow-up): rebuild
        # the block + count from the durable journal at
        # construction — a restart wipes the in-memory block and
        # count, and without it the loop re-runs up to 4 futile
        # queues before re-engaging. A journal failure rebuilds
        # to the empty state above, never kills startup (the rule
        # re-derives the count from the next queues).
        try:
            _rebuilt = rebuild_craft_futility(
                self.journal.craft_futility_history())
            if _rebuilt["failed"] is not None:
                self._failed[("queue_job", "needs:craft", ())] = (
                    dict(_rebuilt["failed"]))
                self._craft_futile = dict(_rebuilt["futile"])
                if _rebuilt["last_failure"] is not None:
                    self._last_failure["needs:craft"] = dict(
                        _rebuilt["last_failure"])
                self._craft_futile_rebuilt_tick = (
                    _rebuilt["engaged_tick"])
        except Exception:  # noqa: BLE001 - never kill startup
            self._craft_futile = {
                "count": 0, "focus": None, "needy": None,
                "tick": None}
            self._craft_futile_rebuilt_tick = None
        # LP-6: rebuild the general failure memory the same way —
        # every still-open loop block (not just craft futility)
        # resumes across a restart, so the first post-restart
        # repeat is refused "blocked" instead of re-running the
        # loop for ~20 min until severity 2 re-engages. The
        # engagement ticks are kept per key for the rewind guard
        # (_prune_rebuilt_loop_blocks). A journal failure rebuilds
        # to no blocks, never kills startup. (The detector's own
        # history/severity is restored from its state-dir
        # snapshot above, outcome-bans-restart.)
        self._loop_rebuilt_ticks: dict[tuple[str, str, tuple],
                                       int] = {}
        try:
            _blocks = rebuild_loop_blocks(
                self.journal.loop_block_history())
            for _key, _rec in _blocks["failed"].items():
                # Never overwrite a live/craft record for the
                # same key (the craft rebuild ran first).
                self._failed.setdefault(_key, dict(_rec))
            self._loop_rebuilt_ticks = {
                k: v for k, v in _blocks["engaged_ticks"].items()
                if k in self._failed}
        except Exception:  # noqa: BLE001 - never kill startup
            self._loop_rebuilt_ticks = {}
        # Prerequisite chain (planner-prerequisite-chain): the
        # (action, kind/job) pairs already announced with a
        # prerequisite_chain journal event this run, so the event
        # fires once per chain, not once per tick while the dig
        # runs — the substituted dig decision rows themselves
        # recur every tick with the chain in their reason, which
        # is the per-tick evidence.
        self._chain_announced: set[tuple[str, str]] = set()
        # LP-13 distress gate: the last logged distress signature
        # + tick, so decide() fires the log on a set change or
        # once per in-game day, not every tick.
        self._distress_sig: Optional[tuple] = None
        self._distress_tick: Optional[int] = None
        # VG-23 eat boundary: the resume map (unit id -> SET of
        # job ids) for jobs rule 1e suspended and not yet
        # resumed. A SET, not one record (chain gap, live
        # 2026-12-06: Mestthos #5412 suspended once on
        # GatherPlants #364, took #265 instead and kept working
        # to hunger 44722 — the VG-35 construction rule already
        # re-suspends each new link this way): the rule
        # re-suspends each new long job the dwarf takes at the
        # boundary a suspend creates, and resumes ALL of them
        # once fed. decide() cannot tell our suspension from
        # the game's from state alone, so the map lives here,
        # is threaded into decide() each tick, and is updated
        # from the suspend/resume outcomes in tick() below. It
        # is re-derived from the durable journal at construction
        # (run-review item 6, rebuild just below): a restart no
        # longer loses it, so a job suspended by us is resumed
        # after the meal even across a restart — see
        # INTEGRATION-VG23.md. Only a journal failure leaves
        # the map empty, and the rule then re-derives it from
        # the next suspend.
        self._eat_suspended: dict[int, set[int]] = {}
        # Run-review item 6: rebuild the eat-suspended map from
        # the durable journal at construction — a restart wipes
        # the in-memory map, and without it the resume could
        # never fire after one. A journal failure rebuilds to
        # an empty map, never kills startup (the rule
        # re-derives the map from the next suspend). The import
        # is deferred (survival is pure — no harness imports —
        # so this cannot go circular, but the module already
        # defers its survival imports the same way).
        try:
            from .survival import rebuild_eat_suspended
            self._eat_suspended = rebuild_eat_suspended(
                self.journal.eat_suspend_history())
        except Exception:  # noqa: BLE001 - never kill startup
            self._eat_suspended = {}
        # Drink boundary (hunger-preemption): the thirst mirror
        # of the eat map, rebuilt from the journal the same way
        # so a restart does not lose pending drink resumes.
        self._drink_suspended: dict[int, set[int]] = {}
        try:
            from .survival import rebuild_drink_suspended
            self._drink_suspended = rebuild_drink_suspended(
                self.journal.drink_suspend_history())
        except Exception:  # noqa: BLE001 - never kill startup
            self._drink_suspended = {}
        # VG-34 construction boundary: the same shape for jobs
        # rule 1e2 suspended and not yet resumed — VG-35, unit ->
        # SET of job ids (one entry per re-suspension), because
        # the dwarf can take a new long job at each created
        # boundary. Separate from the eat map because the resume
        # trigger differs (no workshop construction pending, not
        # hunger below the resume line); tick() routes outcomes
        # by the exact 1e2 goal keys (needs:construction-suspend:
        # / needs:construction-resume: — the VG-35b 1e3 resume
        # key needs:construction-suspended-resume: is NOT routed
        # here, so a game-suspended job never lands in this map),
        # and a decision deduped to the eat copy records only
        # there — the maps never double-claim one suspension.
        self._construction_suspended: dict[int, set[int]] = {}
        # VG-35b: job ids of game-suspended constructions whose
        # blocked decision rule 1e3 already journaled (one log
        # per suspension, not one per tick). Pruned each tick to
        # jobs still suspended, so a cleared suspension re-logs
        # if it suspends again. Per daemon run, like the maps
        # above: a restart re-logs a still-suspended construction
        # (and the diagnoser re-journals construction_suspended
        # the same way).
        self._suspended_construction_logged: set[int] = set()
        # planner-farm-rule-alignment (2026-12-04): (plot_id,
        # why) pairs whose farm-fallow log the rule already
        # journaled (one log per fallow, not one per tick — the
        # 1e3 shape). Pruned each tick to fallows the current
        # plan still names, so a reason that changes re-logs and
        # a planted plot stops logging. Per daemon run, like the
        # set above: a restart re-logs a still-fallow plot.
        self._farm_fallow_logged: set[tuple[int, str]] = set()
        # Throughput step E (observability): the deferred queue.
        # _deferred_first_seen maps a goal_key to the absolute
        # game tick it was first seen deferred; _deferred holds
        # the last tick's deferred records, each carrying
        # ``age_ticks`` (game ticks since first deferral). Ages
        # are in game ticks — the same unit as the jobs section's
        # job ages — so the two sections never disagree about
        # what "ticks" means. Rebuilt from the durable journal at
        # construction (RR4-1, rebuild just below): a restart no
        # longer resets every age to 0 and re-starves an aged
        # decision below THR-B's STARVED_AGE_TICKS tier. The
        # rebuilt markers (_deferred_rebuilt) feed the rewind
        # guard (_prune_rebuilt_deferred): a restart onto a save
        # rewound past the last deferral drops exactly those
        # ages, durably. A journal failure rebuilds to empty,
        # never kills startup (ages then re-accrue from the next
        # deferral, as before this rebuild).
        self._deferred_first_seen: dict[str, int] = {}
        self._deferred: list[dict[str, Any]] = []
        self._deferred_rebuilt: dict[str, dict[str, Any]] = {}
        try:
            _ages = rebuild_deferred_first_seen(
                self.journal.deferred_history())
            self._deferred_first_seen = dict(_ages["first_seen"])
            self._deferred = list(_ages["records"])
            self._deferred_rebuilt = dict(_ages["rebuilt"])
        except Exception:  # noqa: BLE001 - never kill startup
            self._deferred_first_seen = {}
            self._deferred = []
            self._deferred_rebuilt = {}
        # Survival escalation (2026-12-04): the ignored-need
        # count, need goal_key -> consecutive model ticks that
        # ignored it while the rule engine's survival answer
        # persisted, and the goal keys the ladder injected this
        # tick (for status(); the per-row decider override in
        # _decider_for uses the injected Decision object
        # itself, below). Per daemon run, like the maps above:
        # a restart resets every count to 0, and the journal's
        # survival_escalation events are the durable record.
        self._survival_ignored: dict[str, int] = {}
        self._survival_escalated: set[str] = set()
        # The injected Decision object itself (identity, not
        # goal_key: a model decision could forge the same key,
        # and matching by key would mislabel the model's row as
        # rule work). _decider_for checks this first.
        self._survival_escalated_decision: Optional[Decision] = None
        # Survival escalation, landed counting (2026-12-05):
        # the families the model's last tick proposed, the
        # planner tick that proposed them, the families whose
        # effects positively landed last tick, and the planner
        # tick that landed them. The ladder resolves pending
        # against landed only when the two ticks match - a
        # tick that died before executing leaves no landing
        # record, so its proposals are neither credited nor
        # blamed. This tick's accumulation lives in
        # _survival_landed_this_tick (filled by _finish_action,
        # published as _survival_landed_last_tick at the end
        # of tick()).
        self._survival_pending_families: set[str] = set()
        self._survival_pending_tick: int = 0
        self._survival_landed_this_tick: set[str] = set()
        self._survival_landed_last_tick: set[str] = set()
        self._survival_landed_tick: int = 0
        # Exact-target suspend/resume (2026-12-05): the
        # (action, job_id, unit) of the eat-suspend/resume
        # need the ladder is judging this tick, or None. A
        # model suspend_job/resume_job carries a digest
        # goal_key, so model_survival_families cannot see it
        # as an eat address - the ladder sets this when a
        # model decision targets the need's exact job and unit,
        # _finish_action credits the landing against it, and
        # it is cleared at the end of the tick so it can never
        # leak into another tick's credit.
        self._survival_exact_target: Any = None
        # Outcome verification (2026-12-12, outcome.py): pending
        # expected outcomes of executed survival actions + failed
        # -route bans. ok=1 meant jobs spawned, never yield — a
        # route whose metric does not move inside its window is
        # banned for a bounded span and the planner escalates to
        # the next route (gather->cook->butcher/fish/farm,
        # brew->gather->farm) instead of repeating it. Durable
        # across restarts (outcome-bans-restart): the tracker is
        # rebuilt from the journal's outcome_* events at
        # construction, like the LP-6 loop blocks — a restart
        # (VM replacements restart the daemon often) resumes
        # with the ban in force instead of re-running the known
        # -failing route for another window. A journal failure
        # rebuilds to an empty tracker, never kills startup.
        # _outcome_baseline/_outcome_tick carry this tick's
        # metrics + absolute tick to _finish_action, which records
        # the expectation when an action lands ok.
        # _outcome_diagnosed dedups the blocked-route diagnosis
        # log per (need, failed-set) signature — one row per
        # episode, not one per tick (the disease being fixed).
        from .outcome import OutcomeTracker, rebuild_outcome
        try:
            self._outcome = rebuild_outcome(
                self.journal.outcome_history())
        except Exception:  # noqa: BLE001 - never kill startup
            self._outcome = OutcomeTracker()
        self._outcome_baseline: dict[str, Any] = {}
        self._outcome_tick: Optional[int] = None
        self._outcome_diagnosed: set[tuple] = set()
        self.ticks = 0
        self.decisions_made = 0
        self.actions_ok = 0
        self.actions_failed = 0

    # -- the decide dispatch (LLM live play, step 2) -----------------
    def _decide_tick(
            self, state: dict[str, Any],
            events: Optional[list[dict[str, Any]]] = None,
            *, tick: Optional[int] = None,
            manager: Optional[bool] = None,
            broker: Optional[bool] = None,
            blocked: Any = frozenset(),
            dig_site: Optional[dict[str, Any]] = None,
            sites: Optional[dict[str, Any]] = None,
            gather_box: Optional[tuple[int, ...]] = None,
            chop_box: Optional[tuple[int, ...]] = None,
            trends: Optional[dict[str, Any]] = None,
            readiness: Optional[dict[str, Any]] = None,
            ghost_name: Optional[str] = None,
            engraved_slabs: int = 0,
            slab_site: Optional[tuple[int, int, int]] = None,
            depot_plan: Optional[dict[str, Any]] = None,
            farm_plan: Optional[dict[Any, Any]] = None,
            suspended_reachable: Optional[Any] = None,
            now_tick: Any = None,
            snapshot_text: Optional[str] = None,
            buildings: Any = None,
            jobs: Any = None,
            deaths: Optional[list[dict[str, Any]]] = None,
            refuted_deaths: Any = None,
            hospital_step: Optional[dict[str, Any]] = None,
            hospital_zone_site: Optional[tuple[int, ...]] = None,
            fort_save_dir: str = "",
            animals: Optional[dict[str, Any]] = None,
            fishing: Optional[dict[str, Any]] = None
            ) -> tuple[list[Decision], str, Optional[str]]:
        """Decide one tick: the model when a decider is attached
        and it returns decisions, else the rule engine. A model
        tick still runs the safety net (_safety_net_decisions:
        rules 1f/1g/1h/1i plus the rule 3 manager appoint) and
        merges its rows in, so the breaking-dwarf and idle-hands
        guardrails fire even when the model answers — the rule
        engine alone only runs on model failure, and S2 shows
        those rules then never fire.

        Returns (decisions, decider, fallback_reason): decider is
        "llm:<model>" with fallback_reason None when the model
        decided, "rule" with the model-failure error class when
        the model was attempted and failed, and "rule" with
        "decider_rule" when no decider is attached. A decider
        that raises is a model failure ("decider_error"), never a
        dead tick — the rule engine decides instead. A rule
        decide() failure still raises, for tick()'s existing
        planner_error path: the fallback is per-tick, not a
        catch-all for the rule engine itself. Safety-net rows
        inside a model tick credit the rule engine on
        themselves (Decision.decider "rule", fallback_reason
        "safety_net") — the tick's decider above is the
        model's, the rows' own credit is honest.
        """
        # Threat seal bookkeeping, before either path
        # (safety-net-threat: the net's stand-down unlock reads
        # the sealed set on model ticks too): drop sealed doors
        # the tick-start state no longer shows locked
        # (deconstructed, or unlocked by another actor) so
        # stand-down never chases a ghost door. Only when the
        # buildings section reads: an unreadable section leaves
        # the set untouched (unknown is never read as "no doors
        # sealed").
        if self._threat_sealed_doors \
                and doors_in_state(state) is not None:
            self._threat_sealed_doors &= {
                _d["id"] for _d in locked_doors(state)}
        attempt = None
        fallback: Optional[str] = None
        if self._model_decider is not None:
            try:
                attempt = self._model_decider.decide(
                    snapshot_text, tick=tick, dig_site=dig_site,
                    buildings=buildings, jobs=jobs)
            except Exception as exc:  # noqa: BLE001 - fall back
                self.journal.log_event(
                    "model_failure",
                    f"decider_error: {exc}"[:300], tick=tick)
                fallback = "decider_error"
            if attempt is not None \
                    and attempt.decisions is not None:
                # The safety net (breaking-dwarf + idle-hands
                # rules) runs on a model tick too: without it
                # rules 1h/1i only fire when the model fails,
                # and S2 shows they then never fire at all.
                # The tick's decider stays the model's; the net
                # rows credit the rule engine on themselves.
                _net = _safety_net_decisions(
                    state, events, sites, attempt.decisions,
                    manager=manager, broker=broker,
                    blocked=blocked, chop_box=chop_box,
                    farm_plan=farm_plan, dig_site=dig_site,
                    readiness=readiness,
                    threat_sealed_doors=frozenset(
                        self._threat_sealed_doors),
                    gather_box=gather_box, trends=trends,
                    eat_suspended=self._eat_suspended,
                    drink_suspended=self._drink_suspended,
                    construction_suspended=
                    self._construction_suspended,
                    deaths=deaths,
                    refuted_deaths=refuted_deaths,
                    hospital_step=hospital_step,
                    hospital_zone_site=hospital_zone_site,
                    fort_save_dir=fort_save_dir,
                    distress_sig=self._distress_sig,
                    distress_tick=self._distress_tick,
                    now_tick=now_tick,
                    ghost_name=ghost_name,
                    engraved_slabs=engraved_slabs,
                    slab_site=slab_site,
                    logged_suspended_constructions=
                    self._suspended_construction_logged,
                    suspended_reachable=suspended_reachable,
                    animals=animals, fishing=fishing,
                    depot_plan=depot_plan)
                _merged = _merge_safety_net(
                    attempt.decisions, _net,
                    self._deferred_first_seen, now_tick)
                # Collect-blindness, model half: the model
                # decided from a snapshot whose survival
                # sections failed. Name the hold here; tick()'s
                # gate (after its injections) is the single
                # place that drops + journals held rows blocked,
                # so model rows get the same blocked journaling
                # as injected ones instead of vanishing here.
                if survival_blind_sections(state) and not any(
                        d.goal_key == COLLECT_BLIND_GOAL
                        for d in _merged):
                    _held = _blind_gate(_merged, state)[1]
                    _hold = _blind_hold_log(state, _held)
                    _hold.decider = "rule"
                    _hold.fallback_reason = SAFETY_NET_REASON
                    _merged.insert(0, _hold)
                return (_merged, attempt.decider, None)
            if fallback is None and attempt is not None:
                fallback = attempt.fallback_reason
        decisions = decide(
            state, events, manager=manager, broker=broker,
            blocked=blocked,
            dig_site=dig_site, sites=sites,
            gather_box=gather_box, chop_box=chop_box,
            trends=trends,
            readiness=readiness,
            threat_sealed_doors=frozenset(self._threat_sealed_doors),
            ghost_name=ghost_name,
            engraved_slabs=engraved_slabs, slab_site=slab_site,
            distress_sig=self._distress_sig,
            distress_tick=self._distress_tick,
            depot_plan=depot_plan,
            farm_plan=farm_plan,
            logged_farm_fallow=self._farm_fallow_logged,
            eat_suspended=self._eat_suspended,
            drink_suspended=self._drink_suspended,
            construction_suspended=self._construction_suspended,
            logged_suspended_constructions=
            self._suspended_construction_logged,
            suspended_reachable=suspended_reachable,
            deferred_first_seen=self._deferred_first_seen,
            now_tick=now_tick,
            deaths=deaths, refuted_deaths=refuted_deaths,
            hospital_step=hospital_step,
            hospital_zone_site=hospital_zone_site,
            fort_save_dir=fort_save_dir, animals=animals,
            fishing=fishing)
        if self._model_decider is not None:
            # A decider that returns a fallback with no reason is
            # itself a decider error — a rule row with a NULL
            # fallback_reason must never reach the journal.
            return decisions, "rule", fallback or "decider_error"
        return decisions, "rule", "decider_rule"

    def _apply_prerequisite_chains(
            self, decisions: list[Decision],
            summary: dict[str, Any], state: dict[str, Any],
            dig_site: Optional[dict[str, Any]],
            tick: Optional[int], year: Optional[int],
            records: list[dict[str, Any]]) -> list[Decision]:
        """Replace stone-blocked builds/queues with their dig.

        Prerequisite chain (planner-prerequisite-chain): a build
        or queue decision that cannot run for want of stone
        (stone known 0 — see prerequisite.substitute) never
        reaches act(). It is replaced in place with the dig that
        produces the stone, so the dig spends the build's budget
        slot that tick; when the dig cannot run either (no site,
        no able miner, no pick) the build is journaled as
        "blocked" with the hold reason and dropped, so the tick's
        remaining actions go to the next decision in the list.
        The substitution is keyed on the action + material, never
        on the model's goal_key — a retry at a different site
        (a different goal_key digest) substitutes the same way,
        which is what closes the S2 loop (decisions 767/772
        retried the mason build instead of digging).

        A substitution is announced once per (action, kind/job)
        with a prerequisite_chain journal event; the substituted
        dig decision rows recur every tick with the chain in
        their reason, which is the per-tick evidence. The row
        text names the harness as the actor — the decider column
        stays the tick's decider, and the reason is the honest
        attribution for the single substituted row.
        """
        from . import prerequisite as _prereq
        out: list[Decision] = []
        for d in decisions:
            _kind, _payload = _prereq.substitute(
                d.to_dict(), summary, state, dig_site)
            if _kind == "dig":
                _key = (d.action, str(d.kwargs.get("kind")
                        or d.kwargs.get("job") or ""))
                if _key not in self._chain_announced:
                    self._chain_announced.add(_key)
                    self.journal.log_event(
                        "prerequisite_chain",
                        (f"{d.action} {d.kwargs} needs stone 0 — "
                         f"digging first (chain); the build "
                         f"retries once stone is in stock")[:300],
                        tick=tick)
                out.append(Decision(
                    _payload["priority"], _payload["domain"],
                    _payload["decision"], _payload["reason"],
                    _payload["action"], _payload["kwargs"],
                    goal_key=_payload["goal_key"]))
            elif _kind == "held":
                _reason = str(_payload)
                self.journal.log_decision(
                    d, tick, year, ok=None, status="blocked",
                    result=f"blocked: prerequisite unmet — {_reason}",
                    decider=self._tick_decider,
                    fallback_reason=self._tick_fallback_reason)
                records.append({**d.to_dict(), "status": "blocked",
                                "ok": None})
            else:
                out.append(d)
        return out

    def _row_credit(self, d: Decision
                    ) -> tuple[str, Optional[str]]:
        """(decider, fallback_reason) for one decision's journal
        rows: a survival-ladder injection credits the rule
        engine as "survival_escalation"; a safety-net decision
        credits the rule engine (its own decider /
        fallback_reason, set by _safety_net_decisions);
        anything else credits the tick's decider, set by
        _decide_tick. The decision-log window labels live rows
        by who decided — a rule row journaled as an LLM row
        would lie about that, and a rule row with a NULL
        fallback_reason is a data bug (Journal.log_decision
        raises)."""
        if d is self._survival_escalated_decision:
            return "rule", "survival_escalation"
        if d.decider is not None:
            return d.decider, d.fallback_reason
        return self._tick_decider, self._tick_fallback_reason
    def _decider_for(self, d: Decision
                     ) -> tuple[str, Optional[str]]:
        """The (decider, fallback_reason) for one journal row — _row_credit, the single credit rule
        (see there): a
        survival-ladder injection reads decider "rule" +
        fallback_reason "survival_escalation", never the
        model's label, so the journal shows who really decided
        it (the Journal validates the pair: a rule row must
        carry a fallback reason, an LLM row must not)."""
        return self._row_credit(d)
    def _log_decision(self, d: Decision, tick: Optional[int],
                      year: Optional[int], **kwargs: Any) -> int:
        """Journal one decision with the tick's decider (see
        _decider_for). Every tick-path log_decision goes through
        here, so an escalated row is never journaled under the
        model's label by accident. Callers pass every other
        log_decision kwarg through."""
        decider, fallback = self._decider_for(d)
        kwargs.setdefault("decider", decider)
        kwargs.setdefault("fallback_reason", fallback)
        return self.journal.log_decision(d, tick, year, **kwargs)

    def _survival_escalate(
            self, state: dict[str, Any],
            decisions: list[Decision], *,
            events: Optional[list[dict[str, Any]]] = None,
            manager: Optional[bool] = None,
            blocked: Any = frozenset(),
            dig_site: Optional[dict[str, Any]] = None,
            sites: Optional[dict[str, Any]] = None,
            gather_box: Optional[tuple[int, ...]] = None,
            chop_box: Optional[tuple[int, ...]] = None,
            trends: Optional[dict[str, Any]] = None,
            readiness: Optional[dict[str, Any]] = None,
            ghost_name: Optional[str] = None,
            engraved_slabs: int = 0,
            slab_site: Optional[tuple[int, int, int]] = None,
            depot_plan: Optional[dict[str, Any]] = None,
            farm_plan: Optional[dict[Any, Any]] = None,
            suspended_reachable: Optional[Any] = None,
            now_tick: Any = None,
            deaths: Optional[list[dict[str, Any]]] = None,
            refuted_deaths: Any = None,
            fort_save_dir: str = "",
            animals: Optional[dict[str, Any]] = None,
            fishing: Optional[dict[str, Any]] = None) -> None:
        """The survival escalation ladder (2026-12-04): the
        backstop for a model that keeps ignoring a survival
        need. Only ever called on a tick the model decided
        (tick() guards on the decider) — on a rule tick the
        rule engine already decided, so there is nothing to
        escalate against and the ignored-need count resets
        there instead.

        Ladder: the rule engine's survival answer for this
        state (the same decide() call the fallback path runs,
        with the same args) is the need. The count is
        LANDING-counted (2026-12-05), not proposal-counted:
        a need counts as addressed only when the model's own
        action in that family actually changed state - its
        execution returned ok AND the postcondition
        positively observed the effect (a brew queued at
        the still, a gather designated, an order created).
        A proposal alone resets nothing: it HOLDS the count
        for one tick while its execution is judged, and a
        proposal that fails (ok=0, or ok=1 with no effect
        observed, or unverifiable) counts as an unaddressed
        tick at the next ladder run. Each tick's proposed
        families are recorded as pending; at the next ladder
        run the pending families are resolved against the
        families that landed last tick (paired by planner
        tick, so a tick that died before executing cannot
        credit or blame the model): a landed family deletes
        every counter in it, a failed family adds one to
        the need under evaluation. A tick the model ignores
        adds one more. At SURVIVAL_IGNORE_TICKS (2)
        confirmed-unaddressed ticks - or on the FIRST such
        tick when the need is immediate (a dwarf at a dying
        line, or a recent diagnosed need-death) - the ladder
        injects the rule engine's top survival decision at the
        FRONT of the tick's decisions, marked in its reason,
        and journals a survival_escalation event. A fresh
        proposal does not buy another grace tick once the
        count is already at the line: the ladder fires
        anyway, because two confirmed failures are the
        threshold, not three proposals. The injected
        decision then runs through the normal execute loop:
        the survival budget, the backoff check, and the
        failure-memory block all apply to it, so a failing
        step backs off for 180 s instead of hammering, and a
        step that lands removes that candidate (the brew is
        queued at that still, the meal is in flight) — with
        several stills the rule may offer the same need at the
        next still, and the ladder takes it while the need
        persists; it stops when no candidate remains, the model
        takes a survival step, or the need clears. Bounds: at most
        ONE injected action per tick, only while the need
        persists, only a survival-candidate goal key
        (survival.is_escalation_candidate — brew/cook/gather,
        the still/barrels builds, the survival labors, the eat
        suspend/resume; never production, expansion, or a
        log-only block note). The counter is per need goal_key:
        a need that clears and returns starts over, and a need
        the model genuinely addresses - its step landed, judged
        at the next ladder run - resets then. A decide() failure
        here never kills the tick — the ladder stays silent and
        the model's decisions stand (the failure is journaled
        as planner_error, the same shape as the other advisory
        prunes in tick()).
        """
        from .survival import (
            SURVIVAL_IGNORE_TICKS, family_addressed,
            is_escalation_candidate, model_survival_families,
            rule_survival_family, survival_immediate)
        self._survival_escalated = set()
        self._survival_escalated_decision = None
        s = _summary(state)
        # Last dwarf insane (rule 1d2): no supply step can save
        # him, and rule 1b's labor enables are NOT gated on it —
        # without this guard the ladder would enable a labor on
        # a dwarf who will not work. The ladder stays silent
        # here, exactly like rules 2/2b/2b2.
        _living = [c for c in s["citizen_list"]
                   if isinstance(c, dict)]
        if len(_living) == 1 and _is_mood_insane(_living[0]):
            self._survival_ignored.clear()
            self._survival_pending_families.clear()
            self._survival_pending_tick = 0
            self._survival_exact_target = None
            return
        # Only the model's OWN decisions are pending: the
        # decisions list also carries the safety net's rows
        # (_merge_safety_net) and the ladder's own injection,
        # and neither is the model's proposal - the landing side
        # credits only "llm:" rows (see _finish_action), so a
        # safety-net row recorded here could never land and
        # would be misread as a confirmed model failure.
        model_families = model_survival_families(
            [d for d in decisions
             if _is_model_decider(self._row_credit(d)[0])])
        # Landed counting (2026-12-05): resolve last tick's
        # proposals against what actually landed. A pending
        # family is judged only against the landing record of
        # its own tick (the planner tick pairs them - a tick
        # that died before executing leaves no landing record,
        # so its proposals are neither credited nor blamed).
        # A landed family deletes every counter in it; a
        # failed family is carried as a +1 the top-need
        # evaluation below applies (the counter may not exist
        # yet - a need the model only ever "addressed"
        # futilely has never had a count to increment).
        _failed_families: set[str] = set()
        if (self._survival_pending_tick
                == self._survival_landed_tick):
            for _fam in self._survival_pending_families:
                if _fam in self._survival_landed_last_tick:
                    for _key in list(self._survival_ignored):
                        if rule_survival_family(_key) == _fam:
                            del self._survival_ignored[_key]
                else:
                    _failed_families.add(_fam)
        # This tick's proposals are next tick's pending: the
        # count holds while they execute, and their landing
        # (or failure) is judged at the next ladder run.
        self._survival_pending_families = set(model_families)
        self._survival_pending_tick = self.ticks
        try:
            _rule = decide(
                state, events, manager=manager, blocked=blocked,
                dig_site=dig_site, sites=sites,
                gather_box=gather_box, chop_box=chop_box,
                trends=trends,
                readiness=readiness,
                threat_sealed_doors=frozenset(
                    self._threat_sealed_doors),
                ghost_name=ghost_name,
                engraved_slabs=engraved_slabs,
                slab_site=slab_site,
                distress_sig=self._distress_sig,
                distress_tick=self._distress_tick,
                depot_plan=depot_plan,
                farm_plan=farm_plan,
                logged_farm_fallow=self._farm_fallow_logged,
                eat_suspended=self._eat_suspended,
                drink_suspended=self._drink_suspended,
                construction_suspended=self._construction_suspended,
                logged_suspended_constructions=
                self._suspended_construction_logged,
                suspended_reachable=suspended_reachable,
                deferred_first_seen=self._deferred_first_seen,
                now_tick=now_tick,
                deaths=deaths, refuted_deaths=refuted_deaths,
                fort_save_dir=fort_save_dir, animals=animals,
                fishing=fishing)
        except Exception as exc:  # noqa: BLE001 - ladder is advisory
            self.journal.log_event(
                "planner_error",
                f"survival escalation decide() failed: {exc}",
                tick=s["tick"])
            return
        # Safety-net-drink: a candidate the net already
        # carries this tick is deterministically addressed —
        # injecting the ladder's copy would double-fire the
        # same brew/cook/gather/toggle/suspend (the count
        # only tracks the MODEL's proposals, so it reaches
        # the line while the net is already acting). The
        # ladder's remaining job is the decide()-only
        # remainder (animal/fishing/kitchen; trend/death
        # ride the net since RR3-5 remainder, so their
        # candidates are skipped here the same way).
        _net_keys = {d.goal_key for d in decisions
                     if d.fallback_reason == SAFETY_NET_REASON}
        _candidates = [d for d in _rule
                       if is_escalation_candidate(d)
                       and d.goal_key not in _net_keys]
        # Boundary suspend/resume first (hunger-preemption): a
        # dwarf stuck mid-long-job past the eat/drink suspend
        # line is the immediate need — cooking or brewing more
        # supply does not free him, and tracking only the top
        # supply candidate let the boundary need starve behind
        # it (live decisions 698-701: failed model suspends,
        # then cook/gather, the rule eat-suspend never took
        # over). Supply candidates keep their relative order
        # behind the boundary ones.
        _candidates.sort(key=lambda d: 0 if (
            isinstance(d.goal_key, str) and d.goal_key.startswith(
                ("needs:eat-", "needs:drink-"))) else 1)
        if not _candidates:
            self._survival_ignored.clear()
            self._survival_pending_families.clear()
            self._survival_pending_tick = 0
            self._survival_exact_target = None
            return
        _present = {d.goal_key for d in _candidates}
        for _key in list(self._survival_ignored):
            if _key not in _present:
                del self._survival_ignored[_key]
        _need = _candidates[0]
        _family = rule_survival_family(_need.goal_key)
        # Exact-target suspend/resume (2026-12-05): a model
        # suspend_job/resume_job carries a digest goal_key, so
        # model_survival_families cannot see it as an
        # eat-suspend/resume address - live, the ladder fired
        # on needs:eat-suspend:5074 while the model was
        # suspending the exact job the rule named. When the top
        # need is an eat-suspend/resume and a model decision
        # suspends/resumes the SAME job for the SAME unit, it
        # addresses the need: the family joins the pending
        # (held this tick, judged by its landing next tick)
        # and the target is remembered so _finish_action can
        # credit the landing. A suspend of a different job or
        # unit is not the need - it stays unaddressed.
        self._survival_exact_target = None
        if (_family in ("eat", "thirst")
                and isinstance(_need.goal_key, str)
                and _need.goal_key.startswith(
                    ("needs:eat-", "needs:drink-"))):
            _target = (_need.kwargs.get("job_id"),
                       _need.kwargs.get("unit"))
            if _target[0] is not None and _target[1] is not None:
                for _d in decisions:
                    if (_is_model_decider(self._row_credit(_d)[0])
                            and _d.action == _need.action
                            and (_d.kwargs.get("job_id"),
                                 _d.kwargs.get("unit")) == _target):
                        model_families.add(_family)
                        # The pending was already set from the
                        # proposal families above - the exact
                        # target joins it so the landing is
                        # judged at the next ladder run.
                        self._survival_pending_families.add(_family)
                        self._survival_exact_target = (
                            _d.action, _target[0], _target[1],
                            _family)
                        break
        # The count: last tick's confirmed failure (+1), plus
        # this tick's ignore (+1) - a proposal this tick adds
        # nothing either way. It HOLDS the count: the proposal
        # is judged at the next ladder run, so a landing step
        # still earns its reset and a failing step still earns
        # its +1, one tick later. A proposal does not buy a
        # grace tick once the count is already at the line -
        # the gate below fires on the confirmed count.
        _count = self._survival_ignored.get(_need.goal_key, 0)
        if _family in _failed_families:
            _count += 1
        if not family_addressed(_family, model_families):
            _count += 1
        if _count:
            self._survival_ignored[_need.goal_key] = _count
        _death_needs = recent_death_needs(
            deaths, refuted_deaths, now_tick, s["year"],
            fort_save_dir)
        _immediate = survival_immediate(s["citizen_list"],
                                        _death_needs)
        # Boundary suspend/resume fires on the FIRST
        # unaddressed tick (hunger-preemption): the step is
        # reversible, rule mode fires it instantly, and the
        # two-tick patience at live planner cadence (~2400
        # game ticks between decisions 697 and 698) is ~4800
        # hunger — a dwarf suspended at the 30000 line would
        # be freed near 34800 only if nothing credited the
        # family meanwhile, and past the ~39726 Eat threshold
        # when supply work did. The model still gets its tick:
        # an exact-target proposal holds the count (judged by
        # landing next tick), so this fires only when the model
        # did not take the boundary step itself.
        _boundary = (_family in ("eat", "thirst")
                     and not family_addressed(_family,
                                              model_families))
        if _count < SURVIVAL_IGNORE_TICKS and not (
                (_immediate or _boundary) and _count >= 1):
            return
        _injected = Decision(
            1, _need.domain, _need.decision,
            f"{_need.reason} (SURVIVAL ESCALATION: the model "
            f"ignored this survival need for {_count} tick(s) "
            f"while it persisted — the harness is taking the "
            f"step itself; it stops the moment the model takes "
            f"a survival step or the need clears)",
            _need.action, dict(_need.kwargs),
            goal_key=_need.goal_key)
        # Behind the threat steps (safety-net-threat): the
        # injected food/drink step is P1 needs and the execute
        # loop spends in list order, so inserting at 0 spent a
        # survival slot ahead of the safety net's burrow/alert
        # and deferred the alert a siege tick. Threat P1/P2
        # (domain rank 0) goes first; the escalation takes the
        # next slot or defers to the next tick.
        _at = 0
        while _at < len(decisions) and (
                decisions[_at].domain == "threat"
                and decisions[_at].priority in (1, 2)):
            _at += 1
        decisions.insert(_at, _injected)
        self._survival_escalated = {_need.goal_key}
        self._survival_escalated_decision = _injected
        self.journal.log_event(
            "survival_escalation",
            f"escalated {_need.goal_key} ({_need.action} "
            f"{_need.kwargs}) after {_count} ignored tick(s); "
            f"immediate={_immediate}",
            tick=s["tick"])

    # -- one tick --------------------------------------------------------
    def tick(self, state: dict[str, Any],
             events: Optional[list[dict[str, Any]]] = None,
             manager: Optional[bool] = None,
             broker: Optional[bool] = None,
             dig_site: Optional[dict[str, Any]] = None,
             sites: Optional[dict[str, Any]] = None,
             gather_box: Optional[tuple[int, ...]] = None,
             chop_box: Optional[tuple[int, ...]] = None,
             placement: Optional[dict[str, Any]] = None,
             from_pos: Optional[tuple[int, int, int]] = None,
             trends: Optional[dict[str, Any]] = None,
             readiness: Optional[dict[str, Any]] = None,
             ghost_name: Optional[str] = None,
             engraved_slabs: int = 0,
             slab_site: Optional[tuple[int, int, int]] = None,
             depot_plan: Optional[dict[str, Any]] = None,
             farm_plan: Optional[dict[Any, Any]] = None,
             suspended_reachable: Optional[Any] = None,
             # LLM live play (step 2): the tick's already-assembled
             # snapshot text, from the daemon's _record_snapshot.
             # None means the model cannot decide (no observation)
             # and the tick falls back to the rule engine.
             snapshot_text: Optional[str] = None,
             suggestion_text: Optional[str] = None,
             deaths: Optional[list[dict[str, Any]]] = None,
             refuted_deaths: Any = None,
             fort_save_dir: str = "",
             blocked: Optional[Any] = None,
             picked_out: Optional[Any] = None,
             hospital_step: Optional[dict[str, Any]] = None,
             hospital_zone_site: Optional[tuple[int, ...]] = None,
             animals: Optional[dict[str, Any]] = None,
             fishing: Optional[dict[str, Any]] = None
             ) -> list[dict[str, Any]]:
        """Decide + execute. Returns one journal-ready record per
        decision considered (executed, logged, or skipped).
        ``dig_site`` is the area-derived dig site, ``sites`` the
        area-derived site dict, ``gather_box`` the shrub-probed
        gather box (see decide). ``placement`` is the daemon's
        verified-site cache and ``from_pos`` the walkable origin —
        both are forwarded to the placement-aware build actions so
        a site-not-free failure names a verified alternative.
        ``blocked`` / ``picked_out`` are the daemon's
        blocked-sites / picked-out-areas memories
        (verified-sites-and-gather): a repeat build at a recorded
        blocked site is rebuilt at a verified alternative
        instead of failing again, and a repeat gather on a
        picked-out area fails fast — both forwarded to act()
        with every action, which consumes them for the actions
        they apply to.
        ``trends`` is the Store's burn/days-left dict (LP-13),
        ``readiness`` the military readiness the daemon derived
        from the buildings collect (seal half only until the
        phase-2 observation lands), ``ghost_name`` the haunting
        ghost's name or None,
        ``engraved_slabs`` the count of engraved slabs in stock
        (from the journal), ``slab_site`` a verified 1x1 furniture
        site for the memorial — all forwarded to decide().
        ``depot_plan`` is the trading cache's plan_depot result
        (or None) — forwarded to decide() for the depot rule.
        ``farm_plan`` is the daemon's season plan (or None) —
        forwarded to decide() for the farm-crop rule, so the
        rule's suggestion is the plan's crop.
        ``suspended_reachable`` is the set of game-suspended
        construction job ids a reachability probe says a path
        exists to again (VG-35b rule 1e3) — None means unknown,
        so no resume fires; forwarded to decide().
        ``deaths`` is the Store's diagnosed deaths and
        ``refuted_deaths`` the Journal's durable refutations —
        both forwarded to decide() for rule 2d (R3-P2-2); None
        means no death rule this tick.
        ``hospital_step`` is the daemon's one next hospital step
        (survival.hospital_next_step over hospital.
        hospital_summary: zone first, then staffing, then
        supplies; surgery is never auto-queued) and
        ``hospital_zone_site`` the verified zone site for it
        ((x, y, z) for 5x5, or (x, y, z, width, height)) — both
        forwarded to decide() for rule 2e (R2-11);
        None means no hospital step this tick.
        ``snapshot_text`` is the tick's already-assembled
        snapshot text (LLM live play, step 2): the model decider
        builds its prompt from it and never re-assembles. None
        means the model cannot decide and the tick is a rule
        tick.
        ``eat_suspended`` is not a tick() parameter: the VG-23
        resume map lives on the Planner (``self._eat_suspended``)
        and tick() threads it into decide() itself, updating it
        from the suspend/resume outcomes. The VG-34 construction
        map (``self._construction_suspended``) is threaded and
        updated the same way, and both maps hold SETS of job ids
        per unit (VG-35: one entry per re-suspension — the eat
        map since the chain-gap fix).
        """
        self.ticks += 1
        s = _summary(state)
        tick = s["tick"]
        year = s["year"]
        records: list[dict[str, Any]] = []
        now = time.time()
        # Throughput step B: the absolute game tick is the aging
        # clock — computed here, before decide(), so the sort can
        # age deferred decisions (step E already records
        # first-seen ticks on this clock; an unparseable clock
        # falls back to the planner tick count, best-effort ages
        # in a degraded state — the snapshot's other tick
        # sections degrade the same way). A reload re-bases a
        # first-seen tick forward instead of reporting a negative
        # age (the max(0, ...) in the sort's age map).
        now_tick = absolute_tick_from_state(state)
        _outcome_clock_ok = isinstance(now_tick, int)
        if not _outcome_clock_ok:
            now_tick = self.ticks
        # Outcome verification: judge pending expectations
        # against this collect BEFORE deciding, so a route that
        # just failed is banned + escalated this same tick, and
        # a verified route clears its ban. Only on a real game
        # clock — the planner-tick fallback above is a different
        # clock and must never judge game-tick deadlines.
        self._outcome_tick = now_tick if _outcome_clock_ok else None
        self._outcome_baseline = {}
        if _outcome_clock_ok:
            # Loop-detector memory restored from the snapshot is
            # settled against the live clock (rewind = drop it).
            try:
                self._loop_state_rewind_check(now_tick, tick)
            except Exception as exc:  # noqa: BLE001 - advisory
                self.journal.log_event(
                    "planner_error",
                    f"loop state rewind check failed: {exc}",
                    tick=tick)
            # RR4-1: journal-rebuilt deferred ages are settled
            # against the live clock BEFORE decide() ages on
            # them — a restart onto a rewound save must not
            # promote a decision on the void timeline's age.
            try:
                self._prune_rebuilt_deferred(now_tick, tick, year)
            except Exception as exc:  # noqa: BLE001 - advisory
                self.journal.log_event(
                    "planner_error",
                    f"prune_rebuilt_deferred failed: {exc}",
                    tick=tick)
            try:
                self._outcome_observe(s, now_tick, tick, year)
            except Exception as exc:  # noqa: BLE001
                try:
                    self.journal.log_event(
                        "planner_error",
                        f"outcome observe failed: {exc}",
                        tick=tick)
                except Exception:  # noqa: BLE001
                    pass
        # Craft-futility rebuild (audit #12 follow-up): a block
        # rebuilt from the journal is unconfirmed until the live
        # clock reaches its engagement tick — a restart onto a
        # save rewound past the engagement must clear exactly
        # that engagement, never more. Advisory like the prunes
        # below: a failure here never kills the tick.
        try:
            self._prune_rebuilt_craft_futility(tick)
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error",
                "prune_rebuilt_craft_futility failed: "
                f"{exc}",
                tick=tick)
        # LP-6: the same confirm-or-clear for the general
        # journal-rebuilt loop blocks, before _prune_failures
        # runs its cause check on what survives.
        try:
            self._prune_rebuilt_loop_blocks(tick)
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error",
                f"prune_rebuilt_loop_blocks failed: {exc}",
                tick=tick)
        blocked = frozenset(
            k for k, rec in self._last_failure.items()
            if now - self._failure_time(rec) < self.backoff_s)
        # R2-1 intervention: drop blocks whose cause cleared, so a
        # site that became free (or an entrance now known) is back
        # on the table before decide() runs. A prune failure never
        # kills the tick — the blocks stay and the tick proceeds.
        try:
            self._prune_failures(state, dig_site)
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error", f"prune_failures failed: {exc}",
                tick=tick)
        # VG-23: drop eat-suspension records whose job or citizen
        # is gone, or whose job is present but not suspended, so
        # a vanished job never blocks a resume that cannot happen
        # — and a rewound job never gets a phantom resume (same
        # advisory shape as _prune_failures).
        try:
            self._prune_eat_suspended(state)
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error", f"prune_eat_suspended failed: {exc}",
                tick=tick)
        try:
            self._prune_drink_suspended(state)
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error",
                f"prune_drink_suspended failed: {exc}",
                tick=tick)
        # VG-35: normalize legacy one-record resume-map values
        # (unit -> int) to sets before decide() runs, for all
        # three boundary maps (construction, eat, drink), so
        # the suspend/resume bookkeeping below only ever sees
        # sets. A malformed value drops out here (the prunes
        # would drop it too, with a journal event — this path
        # stays silent, it is a shape migration, not a
        # vanished job).
        for _map in (self._construction_suspended,
                     self._eat_suspended,
                     self._drink_suspended):
            for _uid, _value in list(_map.items()):
                if isinstance(_value, set):
                    continue
                if isinstance(_value, int) \
                        and not isinstance(_value, bool):
                    _map[_uid] = {_value}
                elif isinstance(_value, (list, tuple, frozenset)):
                    _ids = {j for j in _value
                            if isinstance(j, int)
                            and not isinstance(j, bool)}
                    if _ids:
                        _map[_uid] = _ids
                    else:
                        del _map[_uid]
                else:
                    del _map[_uid]
        # VG-34: same for construction-suspension records.
        try:
            self._prune_construction_suspended(state)
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error",
                f"prune_construction_suspended failed: {exc}",
                tick=tick)
        # VG-35b: prune the logged game-suspended set to jobs
        # still suspended, so a cleared suspension re-logs if it
        # suspends again. A missing jobs section prunes nothing:
        # the helper reads a non-list jobs section as "no
        # suspended construction", so a failed collect would
        # silently un-log a live suspension — the section check
        # guards that, like the map prunes.
        try:
            _jobs_section = state.get("jobs")
            if isinstance(_jobs_section, dict) and isinstance(
                    _jobs_section.get("list"), list):
                from .survival import \
                    suspended_workshop_constructions as _vg35b_susp
                _still = {j.get("id") for j in _vg35b_susp(
                    s["citizen_list"], s["jobs"], s["buildings"])}
                self._suspended_construction_logged &= _still
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error",
                f"prune suspended-construction log failed: {exc}",
                tick=tick)
        # Farm-fallow log prune (planner-farm-rule-alignment):
        # keep only (plot, reason) pairs the current plan still
        # names as fallow, so a reason that changes re-logs and
        # a planted plot stops logging. No plan on hand prunes
        # nothing — the set cannot be verified against it, and a
        # failed derivation must never silently un-log a live
        # fallow (the 1e3 shape above). A prune failure never
        # kills the tick.
        try:
            if isinstance(farm_plan, dict):
                _kept: set[tuple[int, str]] = set()
                for _pid, _why in self._farm_fallow_logged:
                    _entry = _farm_plan_entry(farm_plan, _pid)
                    if _entry is not None \
                            and _entry.get("plant") is None \
                            and _entry.get("why") == _why:
                        _kept.add((_pid, _why))
                self._farm_fallow_logged = _kept
        except Exception as exc:  # noqa: BLE001 - prune is advisory
            self.journal.log_event(
                "planner_error",
                f"prune farm-fallow log failed: {exc}",
                tick=tick)
        # R2-28 deviation detection (HARNESS_ROLE 6.2 step 1):
        # journal the suggestion in force BEFORE deciding, on
        # every tick a model decider could decide from, so the
        # audit record carries what the model was offered --
        # including "no suggestion" (null), the denominator
        # honesty deviation rates need. Rule-configured ticks
        # journal nothing: the rule engine cannot deviate from
        # its own suggestion. A journal failure never kills the
        # tick; detection then reads the tick as unassigned.
        # The record also carries fort identity + absolute tick
        # (R2-28 capture): fort/save_dir from this tick's status
        # collect (save_dir falls back to the daemon-derived
        # fort_save_dir), abs_tick only on a real game clock --
        # the planner-tick fallback is a different clock and
        # journals null, so capture refuses rather than mints
        # evidence on a fabricated tick.
        if self._model_decider is not None \
                and snapshot_text is not None:
            try:
                from .deviation import suggestion_job
                _offered = (suggestion_text
                            if isinstance(suggestion_text, str)
                            and suggestion_text.strip() else None)
                _status = state.get("status") \
                    if isinstance(state, dict) else None
                _status = _status if isinstance(_status, dict) \
                    else {}
                def _identity(value: Any) -> Optional[str]:
                    return (value.strip()[:200]
                            if isinstance(value, str)
                            and value.strip() else None)
                self.journal.log_event(
                    "suggestion_offered",
                    json.dumps(
                        {"suggestion": _offered,
                         "job": suggestion_job(_offered),
                         "fort": _identity(
                             _status.get("fort_name")),
                         "save_dir": (_identity(
                             _status.get("save_dir"))
                             or _identity(fort_save_dir)),
                         "abs_tick": (now_tick
                                      if _outcome_clock_ok
                                      else None)}),
                    tick=tick, year=year)
            except Exception as exc:  # noqa: BLE001 - advisory
                self.journal.log_event(
                    "planner_error",
                    f"suggestion journal failed: {exc}", tick=tick)
        try:
            decisions, _decider, _fallback = self._decide_tick(
                state, events, tick=tick, manager=manager,
                broker=broker,
                blocked=blocked, dig_site=dig_site,
                sites=sites, gather_box=gather_box,
                chop_box=chop_box,
                trends=trends, readiness=readiness,
                ghost_name=ghost_name,
                engraved_slabs=engraved_slabs,
                slab_site=slab_site,
                depot_plan=depot_plan,
                farm_plan=farm_plan,
                suspended_reachable=suspended_reachable,
                now_tick=now_tick, snapshot_text=snapshot_text,
                # The validator's existence checks (_bad_job_id /
                # _building_by_id) read the section DICTS
                # ({"list": [...]}); the summary's buildings/jobs
                # are flat lists, so passing s.get(...) made both
                # checks skip silently live (stale-suspend root
                # cause, 2026-12-06: a hallucinated job id sailed
                # through validation to act()). The raw sections
                # are the same collect the snapshot was assembled
                # from, so an id the prompt showed is in them.
                buildings=state.get("buildings"),
                jobs=state.get("jobs"),
                deaths=deaths, refuted_deaths=refuted_deaths,
                hospital_step=hospital_step,
                hospital_zone_site=hospital_zone_site,
                fort_save_dir=fort_save_dir, animals=animals,
                fishing=fishing)
            # The decider for THIS tick, for every journal row
            # the execute loop writes below.
            self._tick_decider = _decider
            self._tick_fallback_reason = _fallback
        except Exception as exc:  # noqa: BLE001 - planner must not die
            self.journal.log_event(
                "planner_error", f"decide() failed: {exc}", tick=tick)
            return records
        # Manager-office chain (2026-12-06, decision 3040): the
        # loop appointed a manager and never ensured his office,
        # so orders sat unvalidated while the model had already
        # created them — the order of appoint -> office -> order
        # lives here, not in the model. The flag is armed by a
        # successful manager appoint (ui: branch below) and
        # ONLY by that: a first-tick arm from the manager
        # verdict alone was tried and reverted — it injected an
        # unasked action into every fresh Planner's first tick.
        # The injected decision flows through the normal
        # machinery below — budget, backoff, batch verification,
        # journal — and is skipped when the tick already carries
        # an office ensure (a model-posted one), so the loop
        # never double-spends the slot. A manager verdict of
        # False clears a stale arm: there is no office to ensure
        # for a manager who is gone, and the next appoint
        # re-arms.
        if manager is False:
            self._manager_office_pending = False
        if (self._manager_office_pending and manager is True
                and not any(d.action == "ensure_manager_office"
                            for d in decisions)):
            decisions.append(Decision(
                2, "nobles", "ensure the manager's office",
                ("manager appointed with no office ensured yet — "
                 "manager orders sit unvalidated without one "
                 "(live 2026-12-06, decision 3040)"),
                "ensure_manager_office", {},
                goal_key="nobles:manager-office",
                decider="rule",
                fallback_reason=SAFETY_NET_REASON))
        # Prerequisite chain (planner-prerequisite-chain): a build
        # or queue that cannot run for want of stone is replaced
        # with the dig that produces it, or held with the reason
        # when the dig cannot run either — the model retrying the
        # same failed build never reaches act(). Runs on the
        # decide() output whichever decider produced it (the rule
        # engine's still-build branch can hit the same wall when
        # drink is critical and neither stone nor wood is on hand).
        decisions = self._apply_prerequisite_chains(
            decisions, s, state, dig_site, tick, year, records)
        # Survival escalation (2026-12-04): on a model tick the
        # ladder may inject the rule engine's survival step at
        # the front of the decisions (see _survival_escalate
        # for the ladder and its bounds). On a rule tick the
        # harness already decided, so the ignored-need count
        # resets instead of counting the rule engine's own
        # decisions as ignored.
        if _is_model_decider(self._tick_decider):
            self._survival_escalate(
                state, decisions, events=events,
                manager=manager, blocked=blocked,
                dig_site=dig_site, sites=sites,
                gather_box=gather_box, chop_box=chop_box,
                trends=trends,
                readiness=readiness, ghost_name=ghost_name,
                engraved_slabs=engraved_slabs, slab_site=slab_site,
                depot_plan=depot_plan,
                farm_plan=farm_plan,
                suspended_reachable=suspended_reachable,
                now_tick=now_tick,
                deaths=deaths, refuted_deaths=refuted_deaths,
                fort_save_dir=fort_save_dir, animals=animals,
                fishing=fishing)
        else:
            self._survival_ignored.clear()
            self._survival_escalated = set()
            self._survival_escalated_decision = None
            self._survival_pending_families.clear()
            self._survival_pending_tick = 0
            self._survival_exact_target = None
        # Outcome escalation: drop repeat decisions for routes
        # whose expected outcome just failed (or is still banned)
        # and inject the next available route — or one honest
        # blocked diagnosis naming every missing route. Runs on
        # rule and model ticks alike: the failure evidence is
        # deterministic, whichever decider proposed the repeat.
        if self._outcome_tick is not None:
            try:
                decisions = self._outcome_escalate(
                    decisions, s, sites=sites,
                    gather_box=gather_box, manager=manager,
                    now_tick=self._outcome_tick, fishing=fishing)
            except Exception as exc:  # noqa: BLE001
                try:
                    self.journal.log_event(
                        "planner_error",
                        f"outcome escalate failed: {exc}",
                        tick=tick)
                except Exception:  # noqa: BLE001
                    pass
        # Collect-blindness gate, tick half (food-chain audit
        # #2): the final guarantee, after every injection above
        # (manager-office, prerequisite dig substitution,
        # survival escalation) — no non-survival decision
        # reaches the execute loop on a tick whose collect
        # failed/degraded on stocks/units, whoever proposed it.
        # Held rows are journaled blocked with the reason, not
        # silently dropped; the hold log (decide()/model merge
        # already added one on their paths) is added here when
        # an injection was the only thing held.
        decisions, _blind_held = _blind_gate(decisions, state)
        if _blind_held:
            _blind = survival_blind_sections(state)
            for _d in _blind_held:
                self._log_decision(
                    _d, tick, year, ok=None, status="blocked",
                    result=(
                        "blocked: collect blind on "
                        f"{', '.join(_blind)} — non-survival "
                        "work held until stocks/units collect "
                        "cleanly"))
                records.append({**_d.to_dict(),
                                "status": "blocked", "ok": None})
            self.journal.log_event(
                "collect_blind_hold",
                (f"blind on {', '.join(_blind)}; held "
                 f"{len(_blind_held)} non-survival "
                 "decision(s): "
                 + ", ".join(d.goal_key or d.action
                             for d in _blind_held))[:300],
                tick=tick)
            if not any(d.goal_key == COLLECT_BLIND_GOAL
                       for d in decisions):
                _hold = _blind_hold_log(state, _blind_held)
                _hold.decider = "rule"
                _hold.fallback_reason = SAFETY_NET_REASON
                decisions.insert(0, _hold)
        # VG-35b: a blocked-log decision decide() emitted this
        # tick counts as logged — the execution loop below
        # journals it (status logged, or deferred when the action
        # cap is hit; either way the row exists), so rule 1e3
        # stays silent until the suspension clears and
        # re-appears. A resume decision is not recorded here:
        # the job was the game's suspension, not ours, and the
        # construction map is 1e2's alone.
        for _d in decisions:
            if _d.action == "log" and _d.goal_key.startswith(
                    "needs:construction-suspended-blocked:"):
                _jid = _d.kwargs.get("job_id")
                if isinstance(_jid, int) \
                        and not isinstance(_jid, bool):
                    self._suspended_construction_logged.add(_jid)
        # Farm fallow: a fallow-log decision decide() emitted
        # this tick counts as logged — the execution loop below
        # journals it (status logged), so the rule stays silent
        # until the fallow clears or its reason changes (the
        # prune above drops the pair then).
        for _d in decisions:
            if _d.action == "log" \
                    and _d.goal_key == "needs:farm-fallow":
                _pid = _d.kwargs.get("plot_id")
                _why = _d.kwargs.get("why")
                if isinstance(_pid, int) \
                        and not isinstance(_pid, bool) \
                        and isinstance(_why, str) and _why:
                    self._farm_fallow_logged.add((_pid, _why))
        # LP-13: record the distress log, so the gate fires again
        # only on a set change or the next in-game day.
        if any(d.goal_key == "needs:distress" for d in decisions):
            from .survival import distress_signature
            self._distress_sig = distress_signature(_distressed(s))
            self._distress_tick = s["tick"]
        # Throughput step B: slots are spent per budget, not from
        # one global counter — survival (threat P1/P2 + needs P1/P2)
        # and everything else draw from separate budgets, so the
        # non-survival slot fires every tick even when survival
        # items run constantly. A failed action frees its own
        # budget's slot exactly as before; step A pinned that a
        # batch-verification failure does NOT free it — the
        # provisional spend below stands.
        spent = {"survival": 0, "other": 0}

        def _spend(d: Decision) -> None:
            spent["survival" if _is_survival_decision(d)
                  else "other"] += 1

        # Throughput step A: which of this tick's act() decisions
        # share a target with another one. An interfering decision
        # verifies per-action, immediately after it runs (the old
        # R2-2 path); an independent one defers its verification to
        # the single batch collect at the end of the loop. The set
        # is computed over the whole list (see _interfering_indices
        # for why a deferred twin still forces the fallback).
        interfering = _interfering_indices(decisions)
        # (action, result, recorded reason, took_ms, now, record
        # position) for ok actions awaiting the batch collect.
        pending_batch: list[tuple] = []
        # THR-A observability (2026-12-14): the batch/per-action
        # split, the collect count, and every verdict were
        # unjournaled, so bars (1) one collect, (2) interfering
        # fallback, (3) failure defers, (5) nothing skipped were
        # unprovable from the journal after the fact (the same
        # gap thr-measure closed for deferred rows). Account
        # here; journal one `verification` event at tick end.
        self._verify_collects = 0
        self._verify_collect_ms = 0
        _verify_batch: list[dict[str, Any]] = []
        _verify_per_action: list[dict[str, Any]] = []
        _verify_failed = 0

        def _verify_row(d: Decision, verdict: Any) -> dict:
            outcome = getattr(verdict, "outcome", None)
            return {"action": str(d.action),
                    "goal_key": str(d.goal_key),
                    "outcome": outcome if outcome in (
                        "pass", "fail", "unverifiable")
                    else "unverifiable"}
        # Throughput step E: the deferred queue for this tick.
        # The clock is the ABSOLUTE game tick (LP-14) so ages
        # are in game ticks, the same unit as the jobs section's
        # job ages. now_tick was computed before decide()
        # (throughput step B: the sort ages on it); a reload
        # re-bases a first-seen tick forward instead of
        # reporting a negative age.
        deferred_now: list[dict[str, Any]] = []
        # Landed counting (2026-12-05): this tick's landed
        # survival families accumulate in _finish_action and
        # are published as last tick's at the end of tick().
        self._survival_landed_this_tick = set()
        for _idx, d in enumerate(decisions):
            # This row's journal credit: a safety-net decision
            # credits the rule engine, anything else the tick's
            # decider (see _row_credit).
            _dec, _fb = self._row_credit(d)
            _survival = _is_survival_decision(d)
            _bucket = "survival" if _survival else "other"
            _budget = (self.max_actions_per_tick if _survival
                       else self.max_other_actions_per_tick)
            if spent[_bucket] >= _budget:
                # Decision-log step 1: a deferred decision is a
                # journal row, not just a return value — the
                # pending queue the throughput design wants
                # visible is exactly this set, and until it is
                # recorded it exists only in daemon stdout.
                # THR measurement pass (2026-12-12): the row also
                # carries age_ticks / effective_priority / budget
                # in detail — before this, the Work queue ages
                # (step E) and the aging promotion (step B) were
                # unprovable from the journal: deferred rows had
                # detail NULL and only the static priority, so a
                # deferred-then-promoted decision read identically
                # to a fresh one. age_ticks here is the same value
                # the record/deferred_queue publish (0 on first
                # deferral, game ticks since first deferral after
                # that); effective_priority is the sort key
                # decide() used this tick.
                first_seen = self._deferred_first_seen.get(d.goal_key)
                if first_seen is None or now_tick < first_seen:
                    first_seen = now_tick
                    self._deferred_first_seen[d.goal_key] = first_seen
                _age = max(0, now_tick - first_seen)
                _eff = effective_priority(d.priority, _age)
                self._log_decision(
                    d, tick, year, ok=None, status="deferred",
                    result=(f"deferred: "
                            f"{'survival' if _survival
                              else 'non-survival'} budget cap "
                            f"reached ({_budget} per tick)"),
                    decider=_dec,
                    fallback_reason=_fb,
                    detail={"age_ticks": _age,
                            "effective_priority": _eff,
                            "budget": _bucket})
                record = {**d.to_dict(), "status": "deferred",
                          "ok": None,
                          "age_ticks": _age,
                          "effective_priority": _eff}
                records.append(record)
                deferred_now.append(record)
                continue
            # R2-1 intervention: a decision matching a failure
            # record is NOT executed — the failing action+site stays
            # off the table while its cause holds. It is recorded
            # as "blocked" (not silently dropped), and the tick's
            # remaining actions go to the next decision in the list
            # — the next-best goal (brew / gather), not the loop.
            rec = self._is_blocked(d)
            if rec is not None:
                _reason = (rec.get("reason") or "").strip() \
                    or "unknown cause"
                self._log_decision(
                    d, tick, year, ok=None, status="blocked",
                    result=f"blocked: {_reason}",
                    decider=_dec,
                    fallback_reason=_fb)
                records.append({**d.to_dict(), "status": "blocked",
                                "ok": None})
                continue
            now = time.time()
            last_fail = self._failure_time(
                self._last_failure.get(d.goal_key))
            if now - last_fail < self.backoff_s:
                self._log_decision(
                    d, tick, year, ok=None, status="backoff",
                    result=(f"backoff: {d.goal_key} failed "
                            f"{round(now - last_fail)}s ago"),
                    decider=_dec,
                    fallback_reason=_fb)
                records.append({**d.to_dict(), "status": "backoff",
                                "ok": None})
                continue
            self.decisions_made += 1
            if d.action == "log":
                self.journal.log_decision(d, tick, year, ok=True,
                                          result="logged",
                                          status="logged",
                                          decider=_dec,
                                          fallback_reason=_fb)
                records.append({**d.to_dict(), "status": "logged",
                                "ok": True})
                continue
            if d.action == "pause":
                try:
                    from .actions import set_paused
                    set_paused(self.client, bool(d.kwargs.get("paused")))
                    self.journal.log_decision(d, tick, year, ok=True,
                                              result="paused",
                                              status="executed",
                                              decider=_dec,
                                              fallback_reason=_fb)
                    records.append({**d.to_dict(), "status": "executed",
                                    "ok": True})
                    _spend(d)
                except Exception as exc:  # noqa: BLE001
                    self._record_failure(d.goal_key, now, d.action,
                                         d.kwargs,
                                         fail_reason=str(exc))
                    self.journal.log_decision(d, tick, year, ok=False,
                                              result=str(exc),
                                              status="failed",
                                              decider=_dec,
                                              fallback_reason=_fb)
                    records.append({**d.to_dict(), "status": "failed",
                                    "ok": False})
                continue
            if d.action.startswith("ui:"):
                ok, result = self._run_ui(d)
                self._record(d, tick, year, ok, result, now, records)
                if not ok and not result.startswith("ui action "):
                    self._record_failure(d.goal_key, now, d.action,
                                         d.kwargs,
                                         fail_reason=result)
                self._feed_loop_detector(
                    d, ok, tick, now,
                    fail_reason=result if not ok else None,
                    citizens=s["citizen_list"])
                if ok:
                    _spend(d)
                    # Manager-office chain: a manager appoint
                    # that landed arms the office ensure for the
                    # next tick (see _manager_office_pending).
                    # This branch is the single place every
                    # manager appoint flows through — rule 3 and
                    # the safety net alike — so the chain holds
                    # whichever decider appointed.
                    if (d.action == "ui:appoint_noble"
                            and d.kwargs.get("position")
                            == "manager"):
                        self._manager_office_pending = True
                continue
            started = time.monotonic()
            # GLM Tier 1 (read safety): execute the action
            # holding the shared RPC lock, so the poller's
            # check-then-read cannot interleave with an action's
            # unpause bursts (_wait_for_paused runs the game to
            # let jobs finish). The lock is the daemon's RLock,
            # so the nested acquisition in _collect_batch_state
            # on this thread is fine; None (tests, standalone
            # use) means no lock. The poller stalls for the
            # action's duration — the same trade-off the HTTP
            # route already makes (it holds the lock across
            # _dispatch_action, up to ~180s dig waits).
            # UI-keystroke actions (above) are not wrapped: they
            # run with the game paused and never unpause it.
            _rpc = (self._lock if self._lock is not None
                    else nullcontext())
            with _rpc:
                if d.action == "drain_flood" \
                        or d.action.startswith("task:"):
                    # A composed task is a live-loop action but
                    # not an act() name: it runs through the task
                    # runner the daemon passed in (daemon.run_task
                    # — the drain's cached detection + planned
                    # channel, a brew's still/barrel/plant chain,
                    # each verified by the task itself). The
                    # task's dict becomes an ActionResult so the
                    # shared tail below (batching, verification,
                    # journal, backoff, loop detector) treats it
                    # exactly like an act() result. A refused
                    # task — no flood, no still, a material
                    # shortage — comes back ok=False with the
                    # have/need reason + fix, journaled, never
                    # silent and never a whole-tick rule fallback
                    # for the proposal itself (G6).
                    result = self._run_task_action(d)
                else:
                    result = act(self.client, d.action, state=state,
                                 placement=placement, from_pos=from_pos,
                                 blocked=blocked, picked_out=picked_out,
                                 **d.kwargs)
            took_ms = round((time.monotonic() - started) * 1000)
            # The recorded result carries the fix (layer 4) so the
            # journal shows cause AND fix, and the loop detector can
            # see whether the next attempt changed approach.
            recorded = result.reason
            if result.fix:
                recorded = f"{result.reason} {result.fix}"
            # R2-2, throughput step A: verify the claimed effect.
            # A fail means the action reported ok but its effect is
            # absent — journal it and treat the action as failed
            # for backoff / loop-detector purposes. A pass or
            # unverifiable leaves the action's own ok. VG-47: an
            # action that reported ok=False claimed nothing, so
            # there is nothing to verify — running the check anyway
            # logs a postcondition_failed row for an effect the
            # action never attempted (a brew fail-fast refusal — 1
            # brewable plant against a x3 ask — logged 11 identical
            # 0 -> 0 rows live). The failure itself is still
            # journaled below with its reason + fix, so the cause
            # stays loud; only the mislabel goes away.
            #
            # Independent ok actions defer verification to the one
            # batch collect at the end of the tick (their verdict
            # lands in _finish_action there, in decide() order).
            # The slot is consumed provisionally on the action's own
            # ok: a batch-verification failure later does NOT free
            # it, where the old per-action path freed the slot and
            # let the next decision run in the same tick. That is
            # the one behavioural delta of batching, and only in
            # the postcondition-failure case — a failed action never
            # defers (VG-47: nothing to verify), so its slot is
            # freed exactly as before.
            if result.ok and _idx not in interfering:
                pending_batch.append(
                    (d, result, recorded, took_ms, now,
                     len(records)))
                _spend(d)
                continue
            verdict = (self._verify_postcondition(d, state)
                       if result.ok else None)
            if result.ok:
                _verify_per_action.append(_verify_row(d, verdict))
            else:
                _verify_failed += 1
            _record, effective_ok = self._finish_action(
                d, result, recorded, verdict, tick, year, now,
                took_ms, s["citizen_list"])
            records.append(_record)
            if effective_ok:
                _spend(d)
        # Throughput step A: the batch collect. One paused full
        # collect for every independent ok action this tick, each
        # verified against the (tick-start state, batch-end state)
        # pair. A failed collect leaves every verdict None
        # (unverifiable, never a failure — the action's own ok
        # stands, exactly as a refused per-action read did).
        # Records land in decide() order: each entry remembers the
        # records length at defer time, so inserting it there (plus
        # the batch records already placed) restores the order the
        # per-action path produced. The journal rows land in
        # finish order (end of tick), after this tick's
        # deferred/blocked rows — same tick, same content.
        if pending_batch:
            state_after = self._collect_batch_state()
            for _n, (_d, _result, _recorded, _took_ms, _now,
                     _pos) in enumerate(pending_batch):
                _verdict = (self._verify_against(
                    _d, state, state_after)
                    if state_after is not None else None)
                _verify_batch.append(_verify_row(_d, _verdict))
                _record, _ = self._finish_action(
                    _d, _result, _recorded, _verdict, tick, year,
                    _now, _took_ms, s["citizen_list"])
                records.insert(_pos + _n, _record)
        if _verify_batch or _verify_per_action or _verify_failed:
            self.journal.log_event(
                "verification",
                json.dumps({
                    "collects": self._verify_collects,
                    "collect_ms": self._verify_collect_ms,
                    "batch": _verify_batch,
                    "per_action": _verify_per_action,
                    "failed_not_verified": _verify_failed}),
                tick=tick, year=year)
        # Throughput step E: publish this tick's deferred queue
        # for the snapshot (daemon._record_snapshot / the
        # /v1/snapshot route read it via deferred_queue()), and
        # drop first-seen entries for goal keys that are no
        # longer deferred — executed, blocked, in backoff, or no
        # longer emitted — so a re-deferral starts its age over.
        # A decide() failure returns before this point, so the
        # previous tick's queue stands for one more tick.
        deferred_keys = {r["goal_key"] for r in deferred_now}
        for _key in list(self._deferred_first_seen):
            if _key not in deferred_keys:
                del self._deferred_first_seen[_key]
        self._deferred = deferred_now
        # Landed counting (2026-12-05): publish this tick's
        # landed survival families, with the tick that
        # produced them, for the next ladder run's pending
        # resolution.
        self._survival_landed_last_tick = set(
            self._survival_landed_this_tick)
        self._survival_landed_tick = self.ticks
        self._survival_exact_target = None
        return records

    def _finish_action(self, d: Decision, result: Any,
                       recorded: str, verdict: Optional[Any],
                       tick: Optional[int], year: Optional[int],
                       now: float, took_ms: Optional[int],
                       citizens: Optional[list[dict[str, Any]]]
                       ) -> tuple[dict[str, Any], bool]:
        """Shared tail of one executed act() action (throughput
        step A): apply the postcondition verdict, journal the
        record, feed the loop detector, update the suspend/resume
        maps and the counters. Called inline for an interfering or
        failed action and at end of tick for a batch-verified one —
        one code path, so the two cannot drift apart. Returns
        (record, effective_ok); the caller places the record in the
        tick's records list (append inline, insert-in-order for the
        batch). ``verdict`` is None when verification did not run
        (failed action, refused read, malformed input) — the
        action's own ok stands, exactly as before.
        """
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
        _dec, _fb = self._row_credit(d)
        self.journal.log_decision(
            d, tick, year, ok=effective_ok, result=recorded,
            took_ms=took_ms,
            status="executed" if effective_ok else "failed",
            decider=_dec,
            fallback_reason=_fb,
            # M2 journal-evidence: the action result's detail
            # (e.g. designate_gather's job_evidence) is persisted
            # with the row; the summarized reason above stays
            # short for the history line. A non-dict detail
            # (a test double's Mock attribute) records nothing
            # rather than landing garbage in the journal.
            detail=(result.detail
                    if isinstance(getattr(result, "detail", None),
                                  dict) else None))
        # Outcome verification: an ok survival action records
        # its expected outcome against this tick's baseline
        # metrics. A repeat ok while one is pending does not
        # extend the deadline (outcome.OutcomeTracker.record).
        if effective_ok and self._outcome_tick is not None:
            try:
                _exp = self._outcome.record(
                    d.action, d.kwargs, d.goal_key,
                    self._outcome_baseline, self._outcome_tick)
                if _exp is not None:
                    self.journal.log_event(
                        "outcome_expected", _exp.describe(),
                        tick=tick, year=year)
            except Exception:  # noqa: BLE001 - never kill a tick
                pass
        # Survival escalation, landed counting (2026-12-05):
        # a model survival action counts as "addressed" only
        # when its effect positively landed - a postcondition
        # pass. ok=True alone is not enough (an ok that queued
        # nothing is the same futility in a new coat), and an
        # unverifiable verdict (no state to check against) is
        # not a pass either - the count keeps rising and the
        # ladder may fire, the fail-closed direction. Only the
        # model's own decisions land here: the ladder's
        # injection credits "rule" and safety-net rows credit
        # their rule decider, so neither can reset a count the
        # model itself never addressed.
        if (verdict is not None and verdict.outcome == "pass"
                and _is_model_decider(_dec)):
            from .survival import model_survival_families
            landed = model_survival_families([d])
            if (not landed
                    and self._survival_exact_target is not None):
                _t = self._survival_exact_target
                _t_action, _t_job, _t_unit = _t[0], _t[1], _t[2]
                _t_family = _t[3] if len(_t) > 3 else "eat"
                if (d.action == _t_action
                        and d.kwargs.get("job_id") == _t_job
                        and d.kwargs.get("unit") == _t_unit):
                    landed = {_t_family}
            self._survival_landed_this_tick |= landed
        record = {**d.to_dict(),
                  "status": "executed" if effective_ok else "failed",
                  "ok": effective_ok, "result": recorded}
        # VG-32 stale-suspend race: the action proved from
        # tick-start evidence that the dwarf WAS on the named
        # job at collect and had moved on / gone idle by
        # execution (detail["stale_race"], set only on that
        # positive evidence — never on a hallucinated pairing
        # or unreadable state). Nothing was suspended, so the
        # row stays an honest failure, but it is a race, not a
        # goal failure: no loop-detector failure feed and no
        # backoff below, so the eat/construction rule re-fires
        # next tick on the dwarf's current job instead of
        # waiting out 180 s while he works hungry (live
        # decisions 1610/1863: the backoff outlived the idle
        # boundary and the suspend never landed).
        _stale_race = (
            not effective_ok
            and isinstance(getattr(result, "detail", None), dict)
            and result.detail.get("stale_race") is True)
        if not _stale_race:
            self._feed_loop_detector(
                d, effective_ok, tick, now,
                fail_reason=recorded if not effective_ok else None,
                citizens=citizens)
        self._last_attempt[d.goal_key] = now
        # VG-23: track the eat-suspension map from outcomes. A
        # suspend that landed adds its job to the unit's SET so
        # the resume rule can fire after the meal; a resume that
        # landed discards just that job. A failed suspend/resume
        # leaves the
        # map untouched — the rule re-fires next tick (after
        # backoff for a non-transport failure; a proven VG-32
        # stale race skips the backoff entirely). VG-34: a
        # suspend/resume rule 1e2 emitted (goal keys
        # needs:construction-suspend: / needs:construction-
        # resume:) belongs to the construction map, not the
        # eat map — the two rules own different resume
        # triggers (construction cleared vs. fed). VG-35b:
        # the 1e3 resume key (needs:construction-suspended-
        # resume:) is NOT routed here — that job was the
        # game's suspension, never ours. A decision deduped
        # to the eat copy (same action + kwargs, higher
        # priority) records only there, so the maps never
        # double-claim one suspension. VG-35: the
        # construction map holds a SET per unit (one entry per
        # re-suspension) — a suspend adds, a resume discards
        # just that job, and the unit key goes when the set
        # empties, so no suspended job is ever lost. The eat
        # map is a SET per unit too, since the chain-gap fix.
        # Stale-suspend reclassification (live S2 decisions
        # 3174/3202/3204/3205): an ok suspend whose detail says
        # already_gone suspended nothing — the job vanished
        # between the tick-start collect and the action — so it
        # must NOT land in the eat / construction map: the job is
        # gone, and a map entry for it would make the resume rule
        # chase a ghost (resume_job on a nonexistent job fails and
        # backs the goal off). A non-dict detail (a test double's
        # Mock attribute) reads as not already-gone, never a raise.
        _already_gone = (
            isinstance(getattr(result, "detail", None), dict)
            and result.detail.get("already_gone") is True)
        if (d.action in ("suspend_job", "resume_job")
                and effective_ok and not _already_gone):
            _unit = d.kwargs.get("unit")
            _job = d.kwargs.get("job_id")
            # Name-issued suspend/resume: the decision may carry
            # a dwarf NAME in kwargs["unit"] (the catalog invites
            # one, and the model passes one); the action resolved
            # it to its int id from a fresh units read and carried
            # the resolved id in result.detail["unit"] (plus
            # "unit_name"). Record against the resolved id — the
            # unit the action actually verified (VG-26: still on
            # the job, on suspend) and suspended/resumed for — so
            # a name-issued suspend lands in the map and a
            # name-issued resume clears it. The id comes from the
            # action's own detail, never from a second name lookup
            # here, so this cannot record against a different unit
            # than the action acted on (an ambiguous name is the
            # action's resolution to own, and the map follows the
            # action). A non-dict detail (a test double's Mock
            # attribute) reads as no resolved unit, and the kwargs
            # value stands; a detail with no int unit (None when
            # no unit was given) likewise changes nothing.
            _detail = getattr(result, "detail", None)
            if isinstance(_detail, dict):
                _resolved = _detail.get("unit")
                if (isinstance(_resolved, int)
                        and not isinstance(_resolved, bool)):
                    _unit = _resolved
            if (isinstance(_unit, int)
                    and not isinstance(_unit, bool)
                    and isinstance(_job, int)
                    and not isinstance(_job, bool)):
                # VG-35b: the 1e2 keys only — the VG-35b 1e3
                # resume key (needs:construction-suspended-
                # resume:) shares the "needs:construction-"
                # prefix but is a game-suspended job, never
                # ours, so it must not land in this map (the
                # old startswith("needs:construction-") would
                # have claimed it).
                _construction = d.goal_key.startswith(
                    "needs:construction-suspend:") or \
                    d.goal_key.startswith(
                        "needs:construction-resume:")
                # Drink boundary (hunger-preemption): its own
                # resume trigger (thirst below the resume line),
                # so its keys route to the drink map; every
                # other landed suspend (eat rule, model
                # improvisation) records in the eat map as
                # before.
                _drink = d.goal_key.startswith(
                    "needs:drink-suspend:") or \
                    d.goal_key.startswith("needs:drink-resume:")
                if d.action == "suspend_job":
                    if _construction:
                        self._construction_suspended.setdefault(
                            _unit, set()).add(_job)
                    elif _drink:
                        self._drink_suspended.setdefault(
                            _unit, set()).add(_job)
                    else:
                        # Chain gap: the eat map is a SET per
                        # unit (one entry per suspension) — a
                        # re-suspend adds, never clobbers the
                        # first job's entry. An already-gone
                        # suspend never reaches here (the
                        # _already_gone guard above), so a
                        # re-suspend that lands already-gone
                        # adds no ghost entry either.
                        self._eat_suspended.setdefault(
                            _unit, set()).add(_job)
                else:
                    if _construction or _drink:
                        _map = (self._construction_suspended
                                if _construction
                                else self._drink_suspended)
                        _jobs = _map.get(_unit)
                        if _jobs is not None:
                            _jobs.discard(_job)
                            if not _jobs:
                                del _map[_unit]
                    else:
                        # Resume discards just that job; the unit
                        # key goes only when its set empties, so
                        # a still-suspended link is never lost
                        # with a resumed one. A legacy int value
                        # (pre-normalization) clears on a match.
                        _jobs = self._eat_suspended.get(_unit)
                        if _jobs is not None:
                            if isinstance(_jobs, set):
                                _jobs.discard(_job)
                                if not _jobs:
                                    del self._eat_suspended[_unit]
                            elif _jobs == _job:
                                del self._eat_suspended[_unit]
        # Threat seal bookkeeping (military-invasion-response):
        # a lock the seal issued that landed records the door,
        # an unlock the stand-down issued that landed clears it.
        # The goal-key prefix is the ownership check: a lock the
        # model issued (its own goal key) is not the seal's, so
        # stand-down never claims — or re-opens — it. A failed
        # lock/unlock leaves the set untouched, so the rule
        # re-fires next tick (after backoff).
        if effective_ok and d.action in ("lock_door", "unlock_door"):
            _bid = d.kwargs.get("building_id")
            if isinstance(_bid, int) and not isinstance(_bid, bool):
                if (d.action == "lock_door"
                        and d.goal_key.startswith("threat:seal:")):
                    self._threat_sealed_doors.add(_bid)
                elif (d.action == "unlock_door"
                        and d.goal_key.startswith(
                            "threat:unseal:")):
                    self._threat_sealed_doors.discard(_bid)
        # Manager-office chain: any ensure_manager_office that
        # landed clears the arm — no goal-key ownership check
        # here, unlike the seal above: the office is the one
        # manager's, singular, so a model-posted ensure that
        # landed means the office exists in the game whichever
        # row asked for it. A failed ensure leaves the arm set,
        # so the loop retries next tick (after backoff).
        if effective_ok and d.action == "ensure_manager_office":
            self._manager_office_pending = False
        if effective_ok:
            self.actions_ok += 1
        else:
            self.actions_failed += 1
            # A failed attempt waits out the backoff; a
            # transport failure (unknown outcome) does not count
            # as a goal failure — the next tick re-reads. (The
            # old code listed the three non-transport kinds and
            # then re-checked != "transport" inside — dead, since
            # the outer tuple already excluded it. 2026-11-27,
            # external review Table 4 row 9.) VG-47: verification
            # runs only on ok actions now, so postcondition_failed
            # is False whenever the action itself failed — the
            # backoff is decided by the error kind alone, and
            # the old "a postcondition fail backs off even a
            # transport error" no longer applies. A transport
            # failure retries next tick; the loop detector (3
            # consecutive failures) is the backstop for one
            # that keeps failing. When the action reported ok
            # but its postcondition failed, the backoff still
            # fires — that is the case this branch exists for.
            if (not _stale_race
                    and (result.error_kind != "transport"
                         or postcondition_failed)):
                # M5: the blocked entry carries the cause. A
                # postcondition failure renders the verdict's
                # reason alone (it names the limiting factor,
                # M6 — the action's own reason + the "[post-
                # condition failed: ...]" suffix would restate
                # the action the entry already names); a plain
                # action failure renders its own reason + fix.
                _fail_reason = (
                    verdict.reason if postcondition_failed
                    else recorded)
                self._record_failure(d.goal_key, now, d.action,
                                     d.kwargs,
                                     fail_reason=_fail_reason)
        return record, effective_ok

    def _collect_batch_state(self) -> Optional[dict[str, Any]]:
        """One paused full collect for batch verification
        (throughput step A). Returns the state, or None when
        verification cannot run (no RPC lock, read refused) — the
        caller treats None as unverifiable, never as a failure.
        """
        if self._lock is None:
            return None
        _started = time.monotonic()
        self._verify_collects = \
            getattr(self, "_verify_collects", 0) + 1
        try:
            from . import observe
            from .read_safety import paused_read
            with self._lock:
                return paused_read(
                    self.client,
                    lambda: observe.collect(self.client))
        except Exception:  # noqa: BLE001 - a failed check must
            # not turn a good action bad, and a refused read means
            # the effect is simply unverifiable.
            return None
        finally:
            self._verify_collect_ms = \
                getattr(self, "_verify_collect_ms", 0) + round(
                    (time.monotonic() - _started) * 1000)

    def _verify_against(self, d: Decision,
                        state_before: dict[str, Any],
                        state_after: dict[str, Any]
                        ) -> Optional[Any]:
        """Verify one action against a pre-fetched after-state
        (throughput step A). Returns the Verdict, or None when the
        check could not run (malformed input) — the caller treats
        None as unverifiable, never as a failure.
        """
        try:
            from .postcondition import verify as verify_postcondition
            return verify_postcondition(d.action, d.kwargs,
                                        state_before, state_after)
        except Exception:  # noqa: BLE001 - verification is
            # advisory; a failed check must not turn a good action
            # bad.
            return None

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
        state_after = self._collect_batch_state()
        if state_after is None:
            return None
        return self._verify_against(d, state_before, state_after)

    def _feed_loop_detector(self, d: Decision, ok: bool,
                            tick: Optional[int], now: float,
                            fail_reason: Optional[str] = None,
                            citizens: Optional[list[dict[str, Any]]] = None
                            ) -> None:
        """Feed one executed action to the loop detector (R2-1)
        and act on any verdict it returns. A FAILED action keys
        on its failure cause (``fail_reason`` — the action
        result's reason), not on the decision's rationale: the
        model's prose varies run to run (live decisions 767 vs
        772: same build_workshop at the same site, same no-stone
        failure, different rationale — keyed apart, so the
        detector never fired), while the cause is stable. A
        succeeding action has no failure cause, so it keeps
        keying on the rationale (the repeat shape is a success
        whose complaint never changes). When a failure carries
        no cause, the rationale is the fallback — an empty cause
        must never become the key, or every unknown-cause
        failure would collapse into one loop. ``citizens`` is
        the tick's citizen list, threaded to _block so a failure
        can be attributed to its actor's stress (LP-stress)."""
        reason = d.reason
        if ok is False and fail_reason and fail_reason.strip():
            reason = fail_reason
        self._handle_loop_verdict(
            self._loop_detector.observe(
                d.action, d.kwargs, reason,
                ok=ok, tick=tick, goal_key=d.goal_key),
            tick, now, ok=ok, kwargs=d.kwargs,
            fail_reason=fail_reason, citizens=citizens)
        # Persist the detector's failure memory (history,
        # episodes, open loops, _loop_logged) so a restart
        # resumes it instead of re-establishing the loop.
        self._save_loop_state()
        # Audit #12 craft futility (below): a needs:craft queue
        # that executed while the neediest dwarf's focus kept
        # falling counts toward the backoff. Advisory, so a
        # failure here must never kill the tick — the loop
        # detector above already fed.
        try:
            self._craft_futility_observe(
                d, ok, tick, now, citizens=citizens)
        except Exception:  # noqa: BLE001 - advisory only
            pass

    def _craft_futility_observe(self, d: Decision, ok: bool,
                                tick: Optional[int], now: float,
                                citizens: Optional[list[dict[str, Any]]]
                                = None) -> None:
        """Count futile needs:craft queues, and back off at N
        (audit #12).

        The audit's "vanishing job" was a misreading: live on S2
        the MakeCrafts jobs mostly COMPLETED (236 of 244 queued,
        job_accounting) while the needy dwarf's CraftObject focus
        fell -69585 -> -130735 — the crafts were made by another
        dwarf (Cog, focus ~+350), not the needy one (Udib), so
        the need never lifted and the rule re-queued one craft
        per completion forever. The futility signal is the NEED,
        not the job: each executed-ok needs:craft queue is
        compared against the worst focus at the previous executed
        queue for the same neediest dwarf. A queue whose focus
        did not improve counts one futile; an improvement, or a
        change of neediest dwarf, restarts the count. "Neediest"
        is the neediest dwarf who can hold labors (skip_insane):
        an insane dwarf's focus falling is not evidence the
        crafts go to the wrong dwarf — he cannot craft at all —
        so his falling focus never counts futile and the block
        never engages on him (live S2 2026-12-05, Udib
        Melancholy). At
        CRAFT_FUTILE_MAX the queue is blocked in the failure
        memory (_block, cause-gated — not a timer) and the goal
        is recorded as failed (_record_failure, so the snapshot's
        Blocked section names it for the model). The toggle step
        is never blocked (different goal key): enabling the
        matched craft labor on the needy dwarf is the fix path,
        and the block clears when he gains it. Only an
        executed-ok queue
        counts — a failed or deferred queue queued no craft.
        Malformed citizens (no needs, non-int focus) reset the
        count, never raise: a corrupt collect must not kill the
        tick or wedge the counter.
        """
        if d.action != "queue_job" or d.goal_key != "needs:craft":
            return
        if not ok or not isinstance(d.kwargs, dict):
            return
        if d.kwargs.get("job") != "make_craft":
            return
        from .stress_relief import (
            CRAFT_FUTILE_MAX,
            CRAFT_LABOR_BY_MATERIAL,
            CRAFT_NEED,
            NEED_FOCUS_DEEP,
            worst_need_focus,
        )
        # 2026-12-05 (live S2 decisions 1713-1726): the neediest
        # dwarf can be insane — Udib, Melancholy, held the
        # deepest CraftObject focus while no labor toggle could
        # ever land on him (act_labor.lua is sane-only) — so the
        # futility signal keys on the neediest dwarf who CAN be
        # relieved, the same dwarf the toggle targets. His focus
        # falling is not evidence the crafts go to the wrong
        # dwarf; it is evidence he cannot craft at all. Keying
        # on him would re-engage the block after every fix and
        # wedge the queue until he dies.
        focus, worst = worst_need_focus(citizens, CRAFT_NEED,
                                        skip_insane=True)
        if (focus is None
                or not isinstance(focus, int)
                or isinstance(focus, bool)
                or focus > NEED_FOCUS_DEEP):
            # Need no longer deep (or unreadable): the relief
            # worked or the needy dwarf is gone — reset.
            self._craft_futile = {"count": 0, "focus": None,
                                  "needy": None, "tick": None}
            return
        needy = (worst.get("id") if isinstance(worst, dict)
                 else None)
        prev = self._craft_futile
        prev_focus = prev.get("focus")
        prev_tick = prev.get("tick")
        # A same-tick (or rewound-tick, after a reload) re-queue
        # carries no new evidence: the focus has not had a chance
        # to move. Hold the count instead of incrementing on it.
        stalled = (isinstance(tick, int)
                   and not isinstance(tick, bool)
                   and isinstance(prev_tick, int)
                   and not isinstance(prev_tick, bool)
                   and tick <= prev_tick)
        # A rebuilt record has needy None (the journal event
        # names the dwarf, never his id): an unknown needy must
        # not reset the count, or the first post-clear re-test
        # would silently restart it after the block held it at
        # CRAFT_FUTILE_MAX. The focus-improvement leg below still
        # resets, and a changed needy whose focus is still at or
        # below the engagement level is still futility evidence
        # against the same unmet need — the re-engaged reason
        # names the current neediest dwarf, never the stale one.
        if (prev_focus is not None
                and isinstance(prev_focus, int)
                and not isinstance(prev_focus, bool)
                and (prev.get("needy") is None
                     or prev.get("needy") == needy)
                and focus <= prev_focus):
            count = (int(prev.get("count") or 0)
                     if stalled
                     else int(prev.get("count") or 0) + 1)
        else:
            # Focus improved since the last queue, or the neediest
            # dwarf changed: the relief landed (or the target
            # moved) — restart the count.
            count = 0
        self._craft_futile = {"count": count, "focus": focus,
                              "needy": needy, "tick": tick}
        if count < CRAFT_FUTILE_MAX:
            return
        name = (worst.get("name")
                if isinstance(worst, dict)
                and isinstance(worst.get("name"), str)
                and worst.get("name") else f"#{needy}")
        # Scratch run 1 (2026-12-05): the labor that would let
        # the needy dwarf claim the next craft is the one for the
        # material the queue names ("wood 273u on hand" ->
        # WOOD_CRAFT). The first version always named STONE_CRAFT
        # while the queue was wood, so the block cleared the
        # instant it engaged — the needy dwarf already held
        # STONE_CRAFT. Name the matched labor only when the
        # neediest lacks it: the "Enable <LABOR>" phrase is what
        # _cause_still_holds clears on. When he already holds it
        # (or the queue names no material, e.g. a model-proposed
        # queue), say so explicitly — then no labor change can
        # clear the block, and only the need lifting can.
        _mat = re.search(r"\b(stone|wood) \d+u on hand",
                         d.reason or "")
        _labor = (CRAFT_LABOR_BY_MATERIAL.get(_mat.group(1))
                  if _mat is not None else None)
        _holds = (isinstance(worst, dict)
                  and isinstance(worst.get("labors"), list)
                  and _labor is not None
                  and _labor in worst["labors"])
        if _labor is not None and not _holds:
            _fix = (f"Enable {_labor} on {name} and let him make "
                    f"the next craft instead of re-queueing.")
        elif _labor is not None:
            _fix = (f"{name} already holds {_labor}, the labor "
                    f"for the next craft, yet still does not claim "
                    f"it — no labor change can clear this; only "
                    f"the need lifting can.")
        else:
            _fix = ("The queued craft names no material, so no "
                    "relief labor can be named — only the need "
                    "lifting can clear this.")
        reason = (
            f"{CRAFT_FUTILE_REASON}: {CRAFT_FUTILE_MAX} crafts "
            f"queued while {name}'s CraftObject focus fell from "
            f"{prev_focus} to {focus} — the crafts are made by "
            f"another dwarf, not the needy one, so the need never "
            f"lifts. {_fix}")
        self._block("queue_job", "needs:craft",
                    {"job": "make_craft"}, reason, tick,
                    citizens=citizens)
        self._record_failure("needs:craft", now, "queue_job",
                             {"job": "make_craft"},
                             fail_reason=reason)

    # -- loop-detector state persistence (outcome-bans-restart) ----
    def _loop_state_path(self) -> Optional[Path]:
        journal_path = getattr(self.journal, "path", None)
        if not isinstance(journal_path, Path):
            return None
        return journal_path.parent / "loop-detector-state.json"

    def _load_loop_state(self) -> None:
        """Restore the detector snapshot, if one is readable.

        Any failure — missing file, torn JSON, malformed state,
        a journal double with no path — starts fresh, exactly
        the pre-persistence behaviour; startup never dies on
        it. The rewind check runs on the first live clock.
        """
        try:
            path = self._loop_state_path()
            if path is None or not path.exists():
                return
            data = json.loads(path.read_text())
            if not isinstance(data, dict):
                return
            logged = data.get("loop_logged")
            if not isinstance(logged, list):
                return
            parsed: dict[tuple[str, str], int] = {}
            for entry in logged:
                if not (isinstance(entry, list)
                        and len(entry) == 3
                        and isinstance(entry[0], str)
                        and isinstance(entry[1], str)
                        and type(entry[2]) is int
                        and entry[2] >= 1):
                    return
                parsed[(entry[0], entry[1])] = entry[2]
            abs_tick = data.get("abs_tick")
            if abs_tick is not None and type(abs_tick) is not int:
                return
            if not self._loop_detector.import_state(
                    data.get("detector")):
                return
            self._loop_logged = parsed
            self._loop_state_abs = abs_tick
        except Exception:  # noqa: BLE001 - never kill startup
            self._loop_detector = LoopDetector()
            self._loop_logged = {}
            self._loop_state_abs = None

    def _save_loop_state(self) -> None:
        """Snapshot the detector + _loop_logged atomically.

        Called after every detector observation (and after an
        intervention changes the state). A write failure is
        advisory: the in-memory state is still correct for
        this run, and the next observation retries.
        """
        try:
            path = self._loop_state_path()
            if path is None:
                return
            outcome_tick = getattr(self, "_outcome_tick", None)
            if outcome_tick is not None:
                self._loop_state_abs = outcome_tick
            payload = {
                "abs_tick": self._loop_state_abs,
                "detector": self._loop_detector.export_state(),
                "loop_logged": [[k, g, v] for (k, g), v
                                in self._loop_logged.items()],
            }
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload))
            tmp.replace(path)
        except Exception:  # noqa: BLE001 - advisory only
            pass

    def _loop_state_rewind_check(self, now_tick: int,
                                 tick: Optional[int]) -> None:
        """Settle restored detector state against the live clock.

        A clock at or past the snapshot's last observation
        confirms it. A clock behind it — a restart onto a
        rewound save, or a mid-run reload — means the memory
        describes a timeline that no longer happened: reset
        the detector and _loop_logged, journal the drop, and
        snapshot the fresh state so the next restart does not
        resurrect it. Runs until confirmed; after that, a
        later clock behind the last observation is a mid-run
        rewind and resets the same way.
        """
        if self._loop_state_abs is None:
            return
        if now_tick >= self._loop_state_abs:
            return
        was = self._loop_state_abs
        self._loop_detector = LoopDetector()
        self._loop_logged = {}
        self._loop_state_abs = now_tick
        self.journal.log_event(
            "loop_detector_reset",
            f"loop detector memory dropped — the fort rewound "
            f"past its last observation (tick {now_tick} < "
            f"{was}); the void timeline's loops do not apply "
            f"to the restored one",
            tick=tick)
        self._save_loop_state()

    def _handle_loop_verdict(self, verdict: Optional[dict[str, Any]],
                             tick: Optional[int], now: float,
                             ok: Optional[bool] = None,
                             kwargs: Optional[dict[str, Any]] = None,
                             fail_reason: Optional[str] = None,
                             citizens: Optional[list[dict[str, Any]]] = None
                             ) -> None:
        """Act on a loop-detector verdict (R2-1).

        Severity 1 logs once per episode; severity >= 2 also puts
        the goal into backoff and tells the detector an intervention
        happened, so a later recurrence escalates instead of
        re-warning. A verdict is never allowed to end the tick or
        the run — a loop is a planning failure, not a game failure.

        The failure-memory block (the redirect) is recorded ONLY
        when the action FAILED (``ok is False``): a succeeding
        action that repeats (the "repeat" kind — e.g. brewing three
        ticks running while drink is low) is legitimate production
        that the backoff pauses briefly, and blocking it until a
        cause clears would stop the fort working. A failing
        action+site is what stays off the table until its cause
        clears.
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
            self._record_failure(
                goal_key, now, verdict.get("action", ""),
                kwargs if isinstance(kwargs, dict) else {},
                fail_reason=fail_reason)
            self._loop_detector.note_intervention(goal_key)
            # The dedup above ("logs once per episode") is keyed
            # (kind, goal_key) with a >= comparison, which only
            # works while severity rises monotonically across
            # episodes. Within-episode escalation breaks that: an
            # episode blocked at severity 2 restarts the next
            # episode at severity 2, which the old entry would
            # suppress for three more verdicts. The intervention
            # ends this episode, so clear the entry — the next
            # episode logs and blocks again on its own first
            # severity-2 verdict. The backoff gates the re-fire
            # rate live (the goal cannot re-execute for 180s), so
            # this cannot spam the journal.
            self._loop_logged.pop(key, None)
            if ok is False:
                self._block(str(verdict.get("action", "")),
                            goal_key, kwargs or {}, fail_reason, tick,
                            citizens=citizens)

    # -- R2-1 intervention: the failure memory --------------------------
    @staticmethod
    def _site_key(kwargs: dict[str, Any]) -> tuple:
        """The site an action targeted, as a hashable key: the pos
        (builds) or the box (digs), else () for a non-spatial
        action. The block is keyed on this, so a different derived
        site is never blocked — only the exact failing site stays
        off the table."""
        pos = kwargs.get("pos")
        if (isinstance(pos, (list, tuple)) and len(pos) == 3
                and all(isinstance(v, int) and not isinstance(v, bool)
                        for v in pos)):
            return tuple(pos)
        box = kwargs.get("box")
        if (isinstance(box, (list, tuple)) and len(box) == 6
                and all(isinstance(v, int) and not isinstance(v, bool)
                        for v in box)):
            return tuple(box)
        return ()

    # One overlap rule for the module (see _site_occupied above);
    # the staticmethod is the Planner's spelling of it.
    _site_occupied = staticmethod(_site_occupied)

    def _block(self, action: str, goal_key: str,
               kwargs: dict[str, Any], fail_reason: Optional[str],
               tick: Optional[int],
               citizens: Optional[list[dict[str, Any]]] = None) -> None:
        """Record a failing action+site in the failure memory
        (R2-1 intervention). The craft-futility backoff (audit
        #12) also records here: its action SUCCEEDED, but its
        effect never lands — the same cause-gated record is the
        right shape, and the block clears when the cause does.
        The record is keyed on
        (action, goal_key, site) and carries the failure reason —
        the cause. It is NOT a timer: it clears only when
        _cause_still_holds says the cause is gone (see
        _prune_failures, called each tick). A second block for the
        same key refreshes the reason, never duplicates the record.

        LP-stress: when the failure reason is empty/unknown and
        the actor was category 0/1, the recorded reason is the
        stress cause ("cancelled by <name> at breaking point
        (stress category 0)") instead of "unknown cause" — the
        live dig case (9 empty cancellations by a breaking dwarf,
        pick ruled out). The actor is the Decision's unit for a
        labor_toggle, the worst-stressed MINE holder for a dig
        (a dig_to_completion carries no unit id — the game picks
        the worker); other actions get no stress attribution.
        A malformed actor (no readable stress dict) falls back
        to the old reason — a corrupt citizen must not kill the
        tick, and the module's strictness is proven at its own
        level in tests/test_stress.py.
        """
        if not action:
            return
        site = self._site_key(kwargs)
        key = (action, goal_key, site)
        reason = (fail_reason or "").strip() or "unknown cause"
        actor: Optional[dict[str, Any]] = None
        if citizens:
            if action == "labor_toggle":
                _unit = kwargs.get("unit")
                if isinstance(_unit, int) and not isinstance(_unit, bool):
                    actor = next((c for c in citizens
                                  if isinstance(c, dict)
                                  and c.get("id") == _unit), None)
            elif action == "dig_to_completion":
                _miners = [c for c in citizens
                           if isinstance(c, dict)
                           and isinstance(c.get("labors"), list)
                           and "MINE" in c["labors"]]
                if _miners:
                    from .stress import classify
                    try:
                        actor = min(
                            _miners,
                            key=lambda m: (classify(m)[1],
                                           m.get("id") or 0))
                    except TypeError:
                        actor = None
        if actor is not None:
            try:
                from .stress import stress_cause
                _stress_reason = stress_cause(actor, fail_reason)
            except TypeError:
                _stress_reason = None
            if _stress_reason is not None:
                reason = _stress_reason
        self._failed[key] = {"reason": reason, "tick": tick,
                             "site": site}
        site_txt = (f" at {list(site)}" if site else "")
        self.journal.log_event(
            "loop_blocked",
            f"{action} goal={goal_key}{site_txt} is blocked until "
            f"its cause clears :: {reason}",
            tick=tick)

    def _cause_still_holds(self, record: dict[str, Any],
                           state: dict[str, Any],
                           dig_site: Optional[dict[str, Any]],
                           action: Optional[str] = None
                           ) -> bool:
        """Whether a blocked action+site's failure cause still
        holds against the current state (R2-1 intervention). The
        check is on the CAUSE — the failure reason — never on a
        named action, so any action failing the same way is
        treated the same way:
        - site occupied ("site not free", "overlaps", "occupied"):
          a building still overlaps the site in the state's
          buildings list — EXCEPT a plant ("shrub at" / "tree at" /
          "sapling at", or the legacy "plant at" from old probe
          output) and a non-floor tile shape ("tile x,y is
          WALL/RAMP/..."): the state summary carries no shrub
          positions and no tile class, so the check cannot verify
          the plant is gone or the tile became floor, and terrain
          only changes by digging — a wall never goes away on its
          own. Both fail closed: the site stays blocked for the
          daemon run (the failure message's own hint says to gather
          the blocking plant(s) first, but the gather rule does not
          specifically clear bed sites, so the block must not
          clear on its own; there are many bedroom tiles).
        - no entrance ("new entrance", "no planned entrance"):
          the daemon has still derived no dig site — the stairs
          ARE the planned entrance, so a derived site means an
          entrance is known.
        - stress-caused ("cancelled by <name> ... (stress category
          0/1)"): the block holds while nobody who could take the
          action recovered to category >= 2 (LP-stress) — for a
          dig, MINE holders plus adults who could be given MINE;
          other actions fall back to all citizens.
        - game-cancelled dig ("cancelled by the game"): the block
          holds while a building still overlaps the site (G3 — the
          embark wagon on the derived stair tile) and clears when
          the building is gone; a missing / malformed / empty
          buildings section fails closed.
        - no pick ("no miner holds a pick"): the block holds while
          no citizen holds a pick (2026-12-02, Udibendok — the dig
          job sat unclaimed for 90k+ ticks with a pick on the
          ground 194 steps away). A pick on the ground does NOT
          clear it; only a pick in a citizen's inventory does. A
          missing/malformed picks section fails closed.
        - slow claim ("a citizen holds a pick but no miner claimed
          the job"): the block NEVER holds — the claim is slow,
          not impossible (2026-12-02, Udibendok: a pick-holding
          miner took ~15-25k ticks to claim a posted down-stair
          while busy farming, and the 30 s claim watch fired
          first). The dig is retried next tick, whatever the
          picks section says — the reason itself is the census.
        - anything else: fail closed — the cause is assumed to
          still hold. The block is keyed on the site, so a
          different derived site is never blocked; only the exact
          failing site stays off. (A non-spatial failure with an
          unrecognised reason therefore stays blocked until the
          daemon restarts — conservative, and named in the gap
          register, not silent.)
        """
        reason = str(record.get("reason") or "").lower()
        site = record.get("site") or ()
        s = _summary(state)
        buildings = s.get("buildings") or []
        if ("site not free" in reason or "overlaps" in reason
                or "occupied" in reason
                or "stale building" in reason):
            if not site:
                return True
            if ("plant at" in reason or "shrub at" in reason
                    or "tree at" in reason or "sapling at" in reason):
                # Fail closed: the check has no plant data (the
                # state summary carries no shrub positions), so it
                # cannot verify the plant is gone. Assuming it
                # cleared is the bug — 2026-11-29, the 95,100 plant
                # case cycled loop_blocked <-> loop_unblocked six
                # times because the buildings-only check below
                # returned False for a plant-blocked site.
                # probe_site names the kind since 2026-12-04
                # ("shrub at" / "tree at" / "sapling at"); the
                # legacy "plant at" stays for old journal records.
                return True
            if re.search(r"tile \d+,\d+ is [a-z_]+", reason):
                # Fail closed, same class as a plant: probe_site
                # reports a non-floor tile shape as "tile x,y is
                # WALL" (or RAMP, STAIR, ...), and the check has no
                # tile-class data, so it cannot verify the shape
                # changed. Terrain only changes by digging — a wall
                # never goes away on its own. 2026-11-29: the
                # 98,100 WALL case (decision 938, tick 345028)
                # would have cycled the same way, because the
                # buildings-only check below returns False for a
                # wall-blocked site with no building on it.
                return True
            return self._site_occupied(buildings, site)
        if ("new entrance" in reason or "no planned entrance" in reason):
            return dig_site is None
        # LP-stress: a stress-caused block holds while nobody who
        # could take the action recovered to category >= 2 — a
        # state check, not a timer. For the dig the candidate set
        # is adults who could hold MINE (holders + adults who
        # could be given it); a calm child must not clear a dig
        # block no child can work. Other actions fall back to all
        # citizens (the conservative fallback: it can only clear
        # the block, never hold it wrongly).
        from .stress import is_stress_cause, stress_block_holds
        if is_stress_cause(record.get("reason")):
            if action == "dig_to_completion":
                _cands = [c for c in s["citizen_list"]
                          if isinstance(c, dict)
                          and isinstance(c.get("id"), int)
                          and not isinstance(c.get("id"), bool)
                          and isinstance(c.get("labors"), list)
                          and c.get("profession")
                          not in _NONWORKING_PROFESSIONS]
                return stress_block_holds(
                    str(record.get("reason")), s["citizen_list"],
                    candidates=_cands)
            return stress_block_holds(
                str(record.get("reason")), s["citizen_list"])
        # Game-cancelled dig (G3, S1 2026-12-02 — digging's
        # DIG_CANCELLED_REASON, keep the phrase in sync): the game
        # cancelled the claimed dig job, so the site itself is
        # wrong (the S1 case is the embark wagon on the derived
        # stair tile). The block holds while a building still
        # overlaps the site and clears the tick the building is
        # gone (wagon deconstructed) — the derivation then returns
        # the tile, or a new site beside it. A missing / malformed
        # / empty buildings section fails closed: an empty list
        # would read as "no buildings" and clear a block whose
        # cause is still standing (a fort always has at least the
        # wagon, so an empty list is bad data, never a
        # building-free fort). A non-spatial record (no site)
        # fails closed the same way. This branch must come before
        # the slow-claim branch below: the cancel reason must never
        # read as a slow claim.
        if "cancelled by the game" in reason:
            if not site:
                return True
            buildings = s.get("buildings") or []
            if not isinstance(buildings, list) or not buildings:
                return True
            return self._site_occupied(buildings, site)
        # No-pick (2026-12-02, Udibendok): a dig that failed because
        # no miner claimed the job (digging.NO_PICK_CLAIM_REASON)
        # stays blocked while no citizen holds a pick. The hold
        # clears the tick a pick is in a citizen's inventory — the
        # state the game demonstrably needs before it assigns a
        # mining job. A pick lying on the ground does NOT clear it:
        # the live fort had one 194 steps from the miner for 90k+
        # ticks and the job was never claimed. A missing/malformed
        # picks section fails closed (the block holds).
        if "no miner holds a pick" in reason:
            picks = s.get("picks") or {}
            if not isinstance(picks, dict):
                return True
            held = picks.get("held_by_citizen")
            if not isinstance(held, int) or isinstance(held, bool):
                return True
            return held == 0
        # Slow claim (2026-12-02, Udibendok — digging's
        # PICK_HELD_UNCLAIMED_REASON): a dig that failed because
        # no miner claimed the job ALTHOUGH a citizen holds a pick
        # is never blocked — the claim is slow, not impossible
        # (live: ~15-25k ticks for a busy farmer-miner). The dig
        # is retried next tick. This branch must come before the
        # fail-closed fallthrough, and the phrase must stay in
        # sync with digging.PICK_HELD_UNCLAIMED_REASON — the two
        # phrases are distinct by design (the no-pick phrase
        # blocks; this one does not), so a new reason phrase
        # needs its own branch here or the dig blocks forever.
        if "a citizen holds a pick but no miner claimed the job" in reason:
            return False
        # No accessible material (prerequisite chain): a workshop
        # build blocked because no material was accessible holds
        # while no alternative material is covered — and clears
        # the tick the dig delivers the material (or wood
        # arrives). The kind comes from the failure reason itself
        # ("no accessible material for a mason workshop ...");
        # an unparseable reason, an unknown kind, or unknown
        # stocks fail closed. Without this branch the block
        # would hold until the daemon restarts (the fail-closed
        # fallthrough below) even after the chain dug the stone
        # — the build the chain exists to unblock would stay off
        # the table.
        if "no accessible material" in reason:
            _m = re.search(
                r"no accessible material for a (\w+) workshop",
                reason)
            if _m is None:
                return True
            from . import materials as _materials
            _alts = _materials.WORKSHOP_MATERIALS.get(
                _m.group(1).lower())
            if not _alts:
                return True
            _stocks = (state.get("stocks")
                       if isinstance(state, dict) else None)
            if not isinstance(_stocks, dict):
                return True
            # Each WORKSHOP_MATERIALS entry is one alternative
            # requirement row (a still's list is [stone-row,
            # wood-row]): any single row covered clears the block.
            for _row in _alts:
                if not isinstance(_row, dict):
                    continue
                _have = _materials.stock_count(
                    _stocks, _row.get("stock"))
                _per = _row.get("per_job")
                if (_have is not None
                        and isinstance(_per, int)
                        and not isinstance(_per, bool)
                        and _have >= _per):
                    return False
            return True
        # Craft relief futility (audit #12): a needs:craft queue
        # blocked because N crafts completed while the needy
        # dwarf's focus kept falling — the maker is not the needy
        # dwarf (live S2: Cog made every craft, Udib's focus
        # -69585 -> -130735). The block clears when the need
        # lifts (no citizen's CraftObject focus is deeply unmet),
        # when the neediest dwarf has gained the labor the reason
        # names in "Enable <LABOR>" (the toggle fix changed his
        # eligibility for the material actually queued — the queue
        # is worth re-testing), or when the worst focus rose above
        # the focus the block engaged at (a craft by another route
        # relieved the need, or the fort was reloaded to an earlier
        # save and the need is genuinely less deep there — parsed
        # from the reason, which
        # carries "fell from <a> to <b>"; keep both phrases in
        # sync with _craft_futility_observe). "The neediest
        # dwarf" throughout is the neediest dwarf who can hold
        # labors (skip_insane): an insane dwarf can never gain
        # one, so keying the clear on him would wedge the block
        # until he dies (live S2 2026-12-05 — Udib Melancholy
        # was the neediest while the toggle on him failed every
        # time). Scratch run 1: the
        # first version cleared on STONE_CRAFT while the queue was
        # wood, so the block cleared the instant it engaged — the
        # needy dwarf already held STONE_CRAFT. Holding the OTHER
        # craft labor does not clear it, and a reason with no
        # "Enable" phrase (he already held the matched labor, or
        # the queue named no material) clears on the need lifting
        # only. A missing/malformed citizens section fails closed,
        # like the other branches.
        if CRAFT_FUTILE_REASON in reason:
            from .stress_relief import (
                CRAFT_NEED,
                NEED_FOCUS_DEEP,
                worst_need_focus,
            )
            _citizens = s.get("citizen_list")
            if not isinstance(_citizens, list) or not _citizens:
                return True
            # Skip-insane, like _craft_futility_observe: the
            # block clears when the neediest dwarf who can hold
            # labors gains the named one — an insane dwarf can
            # never gain it, so keying the clear on him would
            # wedge the block until he dies.
            _focus, _worst = worst_need_focus(
                _citizens, CRAFT_NEED, skip_insane=True)
            if (_focus is None or not isinstance(_focus, int)
                    or isinstance(_focus, bool)):
                return True
            if _focus > NEED_FOCUS_DEEP:
                return False
            # NB: reason was lowercased on entry above, so
            # match the phrase lowercase and upper-case the labor
            # back — the citizen labors are uppercase tokens.
            _m = re.search(
                r"enable (stone_craft|wood_craft) on ", reason)
            if _m is not None:
                _labor = _m.group(1).upper()
                if (isinstance(_worst, dict)
                        and isinstance(_worst.get("labors"), list)
                        and _labor in _worst["labors"]):
                    return False
            _m = re.search(r"fell from (-?\d+) to (-?\d+)", reason)
            if _m is not None:
                try:
                    _engaged = int(_m.group(2))
                except ValueError:
                    return True
                if _focus > _engaged:
                    return False
            return True
        return True

    def _prune_suspended_map(self, suspended: dict[int, Any],
                             label: str, event: str,
                             insane_verb: str,
                             state: dict[str, Any]) -> None:
        """Shared body of the eat / construction prunes (VG-23 /
        VG-34): drop suspension records whose job or citizen is
        gone — or whose job is present but no longer suspended.
        A record survives only while its job is still in the
        world jobs list WITH its suspend flag set and its citizen
        is still among the living citizens and sane — an insane
        citizen will never eat or construct, so his suspended job
        is never resumed by the owning rule (rule 1d2 owns that
        state instead). Rebuild+restore (live decision 221, tick
        181185): after a save restore rewinds the game, the
        rebuilt map can hold a job id that EXISTS in the rewound
        game but was never suspended there — the flag is the game
        state, so a present-but-unsuspended job is not ours in
        this game state, exactly like a gone job. Dropping it
        here means no phantom resume ever fires (no failure, no
        backoff); the flag-set precondition in resume_job is the
        last line for a direct call with a stale id. Each drop
        is journalled (never silent), like the failure-memory
        unblocks. A state missing the jobs or units section prunes
        nothing: a failed collect must not read as "gone" — the
        section gates (see _summary) are the same rule the rest of
        decide() follows. VG-35: a value is a set of job ids
        (both maps, one entry per re-suspension; a legacy int
        reads as a one-element set) — vanished jobs are dropped
        one at a time and the unit key goes only when its set
        empties, so a surviving job is never dropped with a
        vanished one. A
        malformed value (not an int, not an iterable of ints)
        drops the whole unit record: an unparseable record can
        never resume, so keeping it would leak a stale entry."""
        s = _summary(state)
        if not s["has_jobs"] or not s["has_units"]:
            return
        job_by_id = {j.get("id"): j for j in s["jobs"]
                     if isinstance(j, dict)}
        job_ids = set(job_by_id)
        citizens = {c.get("id"): c for c in s["citizen_list"]
                    if isinstance(c, dict)
                    and isinstance(c.get("id"), int)
                    and not isinstance(c.get("id"), bool)}
        for unit_id, value in list(suspended.items()):
            if isinstance(value, int) \
                    and not isinstance(value, bool):
                unit_jobs = [value]
            elif isinstance(value, (set, list, tuple, frozenset)):
                unit_jobs = [j for j in value
                             if isinstance(j, int)
                             and not isinstance(j, bool)]
            else:
                unit_jobs = []
            if not unit_jobs:
                del suspended[unit_id]
                self.journal.log_event(
                    event,
                    f"{label} unit #{unit_id} has a malformed "
                    f"resume-map value — dropped from the resume "
                    f"map",
                    tick=s["tick"])
                continue
            citizen = citizens.get(unit_id)
            # Normalize once: both maps store sets (the eat map
            # since the chain-gap fix); a list/tuple value is
            # normalized to a set so the per-job drop below is one
            # code path, not three.
            if isinstance(value, (list, tuple, frozenset)):
                value = set(unit_jobs)
                suspended[unit_id] = value
            for job_id in list(unit_jobs):
                if job_id not in job_ids:
                    reason = (f"{label} job #{job_id} for unit "
                              f"#{unit_id} is gone from the jobs "
                              f"list")
                elif citizen is None:
                    reason = (f"{label} unit #{unit_id} (job "
                              f"#{job_id}) is gone from the citizens")
                elif _is_mood_insane(citizen):
                    reason = (f"{label} unit #{unit_id} (job "
                              f"#{job_id}) is insane and "
                              f"{insane_verb}")
                elif not (job_by_id[job_id].get("suspend") is True
                          or job_by_id[job_id].get("suspended")
                          is True):
                    # The job exists but its flag is clear: it
                    # was never suspended in this game state
                    # (the rebuild+restore shape — a stale id
                    # from the pre-restore journal) or it was
                    # already resumed. Either way there is
                    # nothing to resume, so the record drops
                    # instead of firing a phantom resume.
                    reason = (f"{label} job #{job_id} for unit "
                              f"#{unit_id} is not suspended in "
                              f"the game state")
                else:
                    continue
                if isinstance(value, set):
                    value.discard(job_id)
                    if not value:
                        del suspended[unit_id]
                else:
                    del suspended[unit_id]
                self.journal.log_event(
                    event,
                    f"{reason} — dropped from the resume map",
                    tick=s["tick"])

    def _prune_eat_suspended(self, state: dict[str, Any]) -> None:
        """Drop eat-suspension records whose job or citizen is gone,
        or whose job is present but not suspended (VG-23). See
        :meth:`_prune_suspended_map` for the shared body."""
        self._prune_suspended_map(
            self._eat_suspended, "eat-suspended",
            "eat_suspended_pruned", "will not eat", state)

    def _prune_drink_suspended(self, state: dict[str, Any]) -> None:
        """Drop drink-suspension records whose job or citizen is
        gone, or whose job is present but not suspended
        (hunger-preemption). See :meth:`_prune_suspended_map`."""
        self._prune_suspended_map(
            self._drink_suspended, "drink-suspended",
            "drink_suspended_pruned", "will not drink", state)

    def _prune_construction_suspended(self, state: dict[str, Any]
                                      ) -> None:
        """Drop construction-suspension records whose job or
        citizen is gone, or whose job is present but not
        suspended (VG-34). See :meth:`_prune_suspended_map`
        for the shared body."""
        self._prune_suspended_map(
            self._construction_suspended, "construction-suspended",
            "construction_suspended_pruned", "will not construct",
            state)

    def _prune_rebuilt_craft_futility(self, tick: Any) -> None:
        """Confirm or clear a journal-rebuilt craft-futility
        block against the live clock (audit #12 follow-up).

        The rebuild at construction cannot tell a restart on the
        same timeline from a restart onto a rewound save — it has
        no live state yet — so it restores the block either way,
        and this check, on the first ticks with a live clock,
        settles it: a tick at or past the engagement tick confirms
        the block (the engagement happened in this timeline, and
        the check never runs again); a tick before it means the
        fort rewound past the engagement, so exactly that
        engagement is undone — the _failed entry, the count, and
        the backoff record all go — and the clear is journalled
        as loop_unblocked, so a later restart does not resurrect
        the block from the original loop_blocked row. Nothing
        else is touched: other _failed entries, and any live
        (non-rebuilt) craft state, are out of scope here. A
        malformed or missing tick skips the check (fail closed:
        the block stands until the cause check clears it). Live
        observations supersede the rebuild: if _craft_futile no
        longer carries the engagement tick, queues have executed
        since the restart and their count is the truth — the
        marker just drops, nothing is cleared. The comparison is
        on the year-local tick the engagement event carries: a
        restart across a year boundary can read as a rewind and
        clear a block engaged late last year. That costs at most
        one fresh run of futile queues — the same as a restart
        before this change — never a wedge. A mid-run rewind
        (same Planner, no restart) is NOT covered here: the
        in-memory block then stands under the existing cause
        check, as before.
        """
        engaged = self._craft_futile_rebuilt_tick
        if engaged is None:
            return
        if (not isinstance(tick, int)
                or isinstance(tick, bool)):
            return
        if tick >= engaged:
            self._craft_futile_rebuilt_tick = None
            return
        if self._craft_futile.get("tick") != engaged:
            # Live queues executed since the restart: their
            # count supersedes the rebuild — drop the marker,
            # clear nothing.
            self._craft_futile_rebuilt_tick = None
            return
        key = ("queue_job", "needs:craft", ())
        record = self._failed.pop(key, None)
        reason = (record.get("reason")
                  if isinstance(record, dict)
                  and isinstance(record.get("reason"), str)
                  and record["reason"].strip()
                  else CRAFT_FUTILE_REASON)
        self._craft_futile = {"count": 0, "focus": None,
                              "needy": None, "tick": None}
        self._last_failure.pop("needs:craft", None)
        self._craft_futile_rebuilt_tick = None
        self.journal.log_event(
            "loop_unblocked",
            "queue_job goal=needs:craft is back on the table — "
            "the fort rewound past its engagement "
            f"(tick {tick} < {engaged}) :: {reason}",
            tick=tick)

    def _prune_rebuilt_loop_blocks(self, tick: Any) -> None:
        """Confirm or clear journal-rebuilt loop blocks (LP-6).

        The general twin of ``_prune_rebuilt_craft_futility``:
        a tick at or past a block's engagement tick confirms it
        (marker drops, block stands under the cause check); a
        tick before it means the fort rewound past the
        engagement, so exactly that block is undone and the
        clear is journalled as ``loop_unblocked`` — a later
        restart must not resurrect it. A record whose tick no
        longer matches the engagement was re-blocked live since
        the restart: live state supersedes, marker drops only.
        A malformed tick skips the check (fail closed). The
        year-local-tick caveat is the craft guard's: a restart
        across a year boundary can read as a rewind and clear a
        late-year block, costing one re-discovery, never a wedge.
        """
        if not self._loop_rebuilt_ticks:
            return
        if (not isinstance(tick, int)
                or isinstance(tick, bool)):
            return
        for key, engaged in list(
                self._loop_rebuilt_ticks.items()):
            record = self._failed.get(key)
            if record is None or record.get("tick") != engaged:
                self._loop_rebuilt_ticks.pop(key, None)
                continue
            if tick >= engaged:
                self._loop_rebuilt_ticks.pop(key, None)
                continue
            del self._failed[key]
            self._loop_rebuilt_ticks.pop(key, None)
            action, goal_key, site = key
            site_txt = (f" at {list(site)}" if site else "")
            reason = (record.get("reason")
                      if isinstance(record.get("reason"), str)
                      and record["reason"].strip()
                      else "unknown cause")
            self.journal.log_event(
                "loop_unblocked",
                f"{action} goal={goal_key}{site_txt} is back on "
                f"the table — the fort rewound past its "
                f"engagement (tick {tick} < {engaged}) :: "
                f"{reason}",
                tick=tick)

    def _prune_rebuilt_deferred(self, now_tick: Any,
                                tick: Any, year: Any) -> None:
        """Confirm or clear journal-rebuilt deferred ages (RR4-1).

        The deferred twin of ``_prune_rebuilt_loop_blocks``, on
        the absolute clock (the ages themselves are absolute, so
        no year-local caveat): a live tick at or past an
        episode's last deferral confirms it (marker drops, age
        stands); a tick before it means the fort rewound past
        that deferral, so exactly that age is undone — the
        first-seen entry and the republished queue record go —
        and the clear is journalled as ``deferred_age_cleared``
        naming the deferred row id, so a later restart does not
        resurrect the void timeline's age once the game
        re-advances past it. A first-seen entry that no longer
        matches the rebuild was re-based live since the restart
        (a deferral on a degraded clock): live state supersedes,
        marker drops only. A malformed clock skips the check
        (fail closed: the age stands until tick()'s end-of-tick
        prune drops a goal that stops deferring).
        """
        if not self._deferred_rebuilt:
            return
        if not isinstance(now_tick, int) \
                or isinstance(now_tick, bool):
            return
        for goal, marker in list(self._deferred_rebuilt.items()):
            if self._deferred_first_seen.get(goal) \
                    != marker.get("first_seen"):
                self._deferred_rebuilt.pop(goal, None)
                continue
            if now_tick >= marker["last_abs"]:
                self._deferred_rebuilt.pop(goal, None)
                continue
            del self._deferred_first_seen[goal]
            self._deferred = [
                r for r in self._deferred
                if r.get("goal_key") != goal]
            self._deferred_rebuilt.pop(goal, None)
            self.journal.log_event(
                "deferred_age_cleared",
                json.dumps(
                    {"goal_key": goal,
                     "deferred_id": marker.get("row_id"),
                     "reason": "fort rewound past the last "
                               f"deferral (abs tick {now_tick} "
                               f"< {marker['last_abs']})"},
                    sort_keys=True),
                tick=tick if isinstance(tick, int)
                and not isinstance(tick, bool) else None,
                year=year if isinstance(year, int)
                and not isinstance(year, bool) else None)

    def _prune_failures(self, state: dict[str, Any],
                        dig_site: Optional[dict[str, Any]]) -> None:
        """Drop failure records whose cause no longer holds
        (R2-1 intervention). Called at the start of every tick,
        before decide() — so a site that became free, or an
        entrance that is now known, is back on the table the same
        tick. Each unblock is journalled (never silent)."""
        for key, record in list(self._failed.items()):
            if not self._cause_still_holds(record, state, dig_site,
                                           action=key[0]):
                del self._failed[key]
                action, goal_key, site = key
                site_txt = (f" at {list(site)}" if site else "")
                self.journal.log_event(
                    "loop_unblocked",
                    f"{action} goal={goal_key}{site_txt} is back on "
                    f"the table — its cause cleared :: "
                    f"{record.get('reason', '')}")

    def _is_blocked(self, d: Decision) -> Optional[dict[str, Any]]:
        """The failure record blocking this decision, or None.
        A decision is blocked when its (action, goal_key, site)
        matches a record — the exact failing combination, not the
        goal as a whole, so the same action at a different site
        (or a different action for the same goal) still runs."""
        key = (d.action, d.goal_key, self._site_key(d.kwargs))
        return self._failed.get(key)

    def loop_warnings(self) -> list[dict[str, Any]]:
        """Active loop blocks, for the snapshot (R2-1): the model
        must see what is blocked and why, so it does not repeat
        it. One entry per record: action, goal_key, site, reason,
        and what to do instead."""
        out = []
        for (action, goal_key, site), rec in self._failed.items():
            _reason = rec.get("reason", "")
            from .stress import is_stress_cause
            if is_stress_cause(_reason):
                # LP-stress: the block lifts on recovery or a
                # calmer dwarf, not on a retry — say so, or the
                # model keeps proposing the dig.
                _suggestion = (
                    "Blocked until a miner recovers to stress "
                    "category >= 2 or a calmer dwarf arrives. Do "
                    "not retry the dig; brew and gather meanwhile.")
            else:
                _suggestion = (
                    "Do not retry this action at this site until "
                    "its cause clears. Work on the next goal "
                    "instead — brew and gather while drink and "
                    "food are low.")
            out.append({
                "action": action,
                "goal_key": goal_key,
                "site": list(site) if site else None,
                "reason": _reason,
                "suggestion": _suggestion,
            })
        return out

    def deferred_queue(self) -> list[dict[str, Any]]:
        """The last tick's deferred decisions, for the snapshot
        (throughput step E): the pending work the action cap held
        back, in decide() order. One entry per decision:
        priority, domain, decision, reason, action, kwargs,
        goal_key, and ``age_ticks`` (game ticks since the goal key
        was first seen deferred). Copies, so a caller cannot
        mutate the Planner's queue. Before the first tick after a
        restart it holds the journal-rebuilt queue (RR4-1), ages
        as of each goal's last journalled deferral; empty when
        the last tick deferred nothing — the snapshot then
        renders "nothing pending", which is the truth for a tick
        that deferred nothing (and the live fort's 1-citizen
        state, where decide() returns at most 1 executable per
        tick, has no deferred rows at all)."""
        return [dict(d) for d in self._deferred]

    @staticmethod
    def _failure_time(record: Any) -> float:
        """The wall-clock failure time of a backoff record: the
        record's "t", a bare float for a hand-built record (a
        test may seed one), 0.0 for anything else — a malformed
        record reads as long-ago-failed, never a crash."""
        if isinstance(record, dict):
            t = record.get("t")
            if isinstance(t, (int, float)) \
                    and not isinstance(t, bool):
                return float(t)
            return 0.0
        if isinstance(record, (int, float)) \
                and not isinstance(record, bool):
            return float(record)
        return 0.0

    def _record_failure(self, goal_key: str, now: float,
                        action: Any,
                        kwargs: Any,
                        fail_reason: Optional[str] = None) -> None:
        """Note a goal failure for the backoff (decider-queued-
        backoff, 2026-12-02): the record carries the action +
        kwargs that failed, so blocked_goals() can name what the
        model must not repeat — the goal_key alone is opaque for
        model decisions (``queue_job:<digest>``). ``fail_reason``
        is the cause when the caller knows it (M5: the
        postcondition verdict's reason, else the action's own
        reason) — stored only when a non-empty string, so an
        older caller that passes none leaves the record exactly
        as before. A non-string action or non-dict kwargs
        degrades to "" / {}, never a raise; a non-string reason
        degrades to absent, never a raise."""
        record: dict[str, Any] = {
            "t": now,
            "action": action if isinstance(action, str) else "",
            "kwargs": dict(kwargs) if isinstance(kwargs, dict)
                      else {},
        }
        if isinstance(fail_reason, str) and fail_reason.strip():
            record["reason"] = fail_reason.strip()
        self._last_failure[goal_key] = record


    # -- outcome verification + route escalation -------------------
    def _outcome_observe(self, s: dict[str, Any], now_tick: int,
                         tick: Optional[int],
                         year: Optional[int]) -> None:
        """Judge pending survival expectations on this collect
        and stash the baseline metrics _finish_action records
        against. Verdicts are journaled as outcome_* events —
        the durable evidence a route yielded or did not."""
        from .outcome import metric_values
        metrics = metric_values(s)
        self._outcome_baseline = metrics
        # LP-25: a ban engaged in a timeline the fort rewound
        # past (restart onto an older save, or a mid-run reload)
        # is dropped and journaled cleared, so the restored
        # timeline is not poisoned and the next restart's replay
        # does not resurrect it.
        for dropped in self._outcome.prune_rewound(now_tick):
            self.journal.log_event(
                "outcome_cleared",
                f"{dropped['need']}:{dropped['route']} cleared: "
                f"the fort rewound past the failure verdict "
                f"(tick {now_tick} < {dropped['failed_tick']}) "
                f"— the route has not failed in this timeline",
                tick=tick, year=year)
        for verdict in self._outcome.observe(metrics, now_tick):
            exp = verdict.expectation
            self.journal.log_event(
                f"outcome_{verdict.outcome}",
                f"{exp.need}:{exp.route} via {exp.action}: "
                f"{verdict.reason}",
                tick=tick, year=year)
        # A recovered need clears its bans/expectations: the
        # next shortage starts the ladder fresh instead of
        # inheriting a stale ban from the last crisis.
        citizens = s.get("citizens") or 0
        eat_now = s.get("eat_now")
        if isinstance(eat_now, int) and eat_now > max(
                FOOD_WARN, citizens):
            self._outcome_clear_need(
                "food", f"eat_now {eat_now} recovered", tick, year)
            self._outcome_diagnosed = {
                sig for sig in self._outcome_diagnosed
                if sig[0] != "food"}
        drink = s.get("drink")
        if isinstance(drink, int) and drink > max(
                DRINK_WARN, citizens):
            self._outcome_clear_need(
                "drink", f"drink {drink} recovered", tick, year)
            self._outcome_diagnosed = {
                sig for sig in self._outcome_diagnosed
                if sig[0] != "drink"}

    def _outcome_clear_need(self, need: str, why: str,
                            tick: Optional[int],
                            year: Optional[int]) -> None:
        """Clear a recovered need's bans/expectations, journaling
        one outcome_cleared row per pair actually cleared — the
        durable record the restart replay needs to not resurrect
        a ban the recovery already lifted."""
        for cleared_need, route in self._outcome.clear_need(need):
            self.journal.log_event(
                "outcome_cleared",
                f"{cleared_need}:{route} cleared: need "
                f"recovered ({why})",
                tick=tick, year=year)

    def _outcome_route_decision(
            self, need: str, route: str, s: dict[str, Any],
            sites: Optional[dict[str, Any]],
            gather_box: Optional[tuple[int, ...]],
            manager: Optional[bool],
            decisions: list[Decision],
            why: str,
            fishing: Optional[dict[str, Any]] = None
            ) -> tuple[Optional[Decision], str]:
        """Build the escalation decision for one route, or
        (None, reason it is unavailable). Availability is read
        from the same summary/sites the survival rules use —
        never a guessed site, building or stock."""
        goal = f"outcome:{need}:{route}"
        if route == "gather":
            if gather_box is None:
                return None, ("gather: no gather box (shrub "
                              "probe found no useful shrubs)")
            return Decision(
                1, "needs",
                f"escalate {need} route to gather",
                f"{why} — gathering instead of repeating the "
                f"failed route", "designate_gather",
                {"box": list(gather_box)}, goal_key=goal,
                decider="rule",
                fallback_reason=SAFETY_NET_REASON), ""
        if route == "cook":
            kitchen = _workshop(s, "Kitchen")
            if kitchen is None:
                return None, "cook: no kitchen built"
            if manager is False:
                return None, "cook: no manager appointed"
            if _meal_in_flight(s):
                return None, "cook: a meal is already in flight"
            cookable = _cook_affordable(s)
            if cookable <= 0:
                return None, ("cook: nothing cookable in stock "
                              f"(cookable stacks "
                              f"{s.get('cookable_stacks')})")
            d = _cook_decision(
                1, "escalate food route to cook",
                f"{why} — cooking what is in stock instead of "
                f"repeating the failed route",
                min(2, cookable), goal)
            d.decider = "rule"
            d.fallback_reason = SAFETY_NET_REASON
            return d, ""
        if route == "brew":
            stills = _workshops(s, "Still")
            if not stills:
                return None, "brew: no still built"
            if _brewable_plants(s) <= 0:
                return None, "brew: no brewable plants in stock"
            if not s.get("barrels"):
                return None, "brew: no empty barrels"
            affordable = _brew_affordable(s)
            if affordable <= 0:
                return None, ("brew: no brew can land "
                              f"({_brew_short_why(s)})")
            idle = [b for b in stills
                    if _queued_at(s, b, "CustomReaction") == 0]
            if not idle:
                return None, "brew: every still already brewing"
            return Decision(
                1, "needs", "escalate drink route to brew",
                f"{why} — brewing instead of repeating the "
                f"failed route", "queue_job",
                {"building_id": idle[0]["id"], "job": "brew",
                 "count": min(5, affordable)}, goal_key=goal,
                decider="rule",
                fallback_reason=SAFETY_NET_REASON), ""
        if route == "barrels":
            # The brew's binding container (brew-warn-priority):
            # same shared step as rule 2, at escalation P1.
            workshop_sites = (sites.get("workshop_sites")
                              if isinstance(sites, dict) else None)
            step = _barrel_step(
                s, decisions, workshop_sites, 1, why,
                goal_key=goal)
            if step is None:
                return None, (
                    "barrels: empty-barrel floor already met "
                    f"({s.get('barrels')} available) or no "
                    "carpenter and no verified workshop site")
            step.decider = "rule"
            step.fallback_reason = SAFETY_NET_REASON
            return step, ""
        if route == "butcher":
            livestock = s.get("livestock")
            if livestock is None:
                return None, ("butcher: livestock count unknown "
                              "(units collect missing)")
            if livestock <= 0:
                return None, "butcher: no livestock to slaughter"
            if _workshop(s, "Butchers") is not None:
                return None, (
                    "butcher: shop built and "
                    f"{livestock} livestock present, but the "
                    "harness has no slaughter action — missing "
                    "route")
            workshop_sites = (sites.get("workshop_sites")
                              if isinstance(sites, dict) else None)
            site = _first_free_site(workshop_sites, decisions)
            if site is None:
                return None, ("butcher: no shop and no verified "
                              "workshop site to build one")
            return Decision(
                1, "needs",
                "escalate food route to butcher (build shop)",
                f"{why} — {livestock} livestock present and no "
                f"butcher shop; building one instead of "
                f"repeating the failed route",
                "build_workshop",
                {"kind": "butcher", "pos": list(site)},
                goal_key=goal, decider="rule",
                fallback_reason=SAFETY_NET_REASON), ""
        if route == "fish":
            # The fishing chain's next missing link, from the
            # same pure rule decide() runs (fishing.py): clean
            # raw fish, build the fishery, enable FISH /
            # CLEAN_FISH. Viability is the probe's verdict, never
            # assumed — fishless water returns its named reason.
            from .fishing import fish_decisions, viability
            workshop_sites = (sites.get("workshop_sites")
                              if isinstance(sites, dict) else None)
            claimed = {tuple(d.kwargs["pos"])
                       for d in decisions
                       if d.action in ("build_workshop",
                                       "create_zone")
                       and isinstance(d.kwargs.get("pos"),
                                      (list, tuple))
                       and len(d.kwargs["pos"]) == 3
                       and all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in d.kwargs["pos"])}
            eat_now = s.get("eat_now")
            eat_txt = (f"{eat_now}u"
                       if isinstance(eat_now, int) else "unknown")
            rows = fish_decisions(
                s, fishing, workshop_sites, claimed,
                True, True, eat_txt)
            for row in rows:
                if row["action"] == "log":
                    return None, row["reason"]
                d = Decision(
                    1, "needs",
                    f"escalate {need} route to fish: "
                    f"{row['decision']}",
                    f"{why} — {row['reason']}",
                    row["action"], row["kwargs"], goal_key=goal,
                    decider="rule",
                    fallback_reason=SAFETY_NET_REASON)
                return d, ""
            viable, why_not = viability(fishing)
            if viable:
                return None, ("fish: chain complete (fishery "
                              "built, FISH and CLEAN_FISH held) "
                              "— awaiting yield, no step to "
                              "inject")
            return None, why_not
        if route == "farm":
            seeds = s.get("seeds")
            if seeds == 0:
                return None, "farm: no seeds in stock"
            underground = (sites.get("underground_farm_site")
                           if isinstance(sites, dict) else None)
            farm_site = (sites.get("farm_site")
                         if isinstance(sites, dict) else None)
            site = underground or farm_site
            if site is None:
                plots = s.get("building_summary", {}).get(
                    "FarmPlot", 0)
                if plots:
                    return None, (
                        f"farm: {plots} plot(s) exist but no "
                        "verified site for another; crop choice "
                        "is the farm rule's, yield is weeks out")
                return None, ("farm: no verified underground/"
                              "surface farm site")
            kind = "underground " if underground else ""
            if underground and _site_needs_irrigation(sites):
                return Decision(
                    1, "needs",
                    f"escalate {need} route to {kind}farm",
                    f"{why} — the {kind}rect is dry stone, so "
                    f"irrigating it by bucket brigade (the slow "
                    f"staple's first step) instead of repeating "
                    f"the failed route",
                    "irrigate",
                    {"x": site[0], "y": site[1], "z": site[2],
                     "width": 3, "height": 3},
                    goal_key=goal, decider="rule",
                    fallback_reason=SAFETY_NET_REASON), ""
            return Decision(
                1, "needs",
                f"escalate {need} route to {kind}farm",
                f"{why} — building a {kind}farm plot (the slow "
                f"staple) instead of repeating the failed route",
                "build_farm_plot",
                {"x": site[0], "y": site[1], "z": site[2],
                 "width": 3, "height": 3},
                goal_key=goal, decider="rule",
                fallback_reason=SAFETY_NET_REASON), ""
        return None, f"{route}: unknown route"

    def _outcome_escalate(
            self, decisions: list[Decision], s: dict[str, Any],
            sites: Optional[dict[str, Any]] = None,
            gather_box: Optional[tuple[int, ...]] = None,
            manager: Optional[bool] = None,
            now_tick: int = 0,
            fishing: Optional[dict[str, Any]] = None
            ) -> list[Decision]:
        """Drop repeats of outcome-failed routes; inject the
        next available route per need, or one blocked diagnosis
        naming every missing route. Deterministic: runs on rule
        and model ticks alike."""
        from .outcome import (ROUTE_LADDERS, classify,
                              records_expectation)
        citizens = s.get("citizens") or 0
        levels = {"food": (s.get("eat_now"),
                           max(FOOD_WARN, citizens)),
                  "drink": (s.get("drink"),
                            max(DRINK_WARN, citizens))}
        for need, ladder in ROUTE_LADDERS.items():
            failed = self._outcome.failed_routes(need, now_tick)
            if not failed:
                continue
            level, warn = levels[need]
            if not isinstance(level, int) or level > warn:
                continue  # unknown or recovered: no escalation
            # Never repeat a route that just proved it does not
            # yield — whichever decider proposed the repeat.
            # Enabling steps (planting, labor enables) are never
            # dropped: they record no expectation and are the
            # remedy that changes the route's preconditions, so
            # banning them perpetuates the failure
            # (outcome.records_expectation, audit 2026-12-13).
            kept: list[Decision] = []
            dropped: list[str] = []
            for d in decisions:
                route_id = classify(d.action, d.kwargs, d.goal_key)
                if route_id is not None \
                        and route_id[0] == need \
                        and route_id[1] in failed \
                        and records_expectation(
                            d.action, d.kwargs, d.goal_key) \
                        and not d.goal_key.startswith("outcome:"):
                    dropped.append(
                        f"{d.action} ({d.goal_key or 'no goal'})")
                    continue
                kept.append(d)
            decisions = kept
            why = (f"outcome failed for {need}: "
                   + "; ".join(f"{r} ({failed[r]})"
                               for r in ladder if r in failed)
                   + f"; {need} still at {level}u (warn {warn})"
                   + (f"; dropped repeat(s): {', '.join(dropped)}"
                      if dropped else ""))
            unavailable: list[str] = []
            injected = False
            for route in ladder:
                if route in failed:
                    continue
                # The tick already carries this route: let it
                # run; its outcome is already (or will be)
                # recorded. Injecting a twin would double-spend.
                if any(classify(d.action, d.kwargs, d.goal_key)
                       == (need, route) for d in decisions):
                    injected = True
                    break
                decision, reason = self._outcome_route_decision(
                    need, route, s, sites, gather_box, manager,
                    decisions, why, fishing=fishing)
                if decision is None:
                    unavailable.append(reason)
                    continue
                decisions.insert(0, decision)
                injected = True
                self.journal.log_event(
                    "outcome_escalated",
                    f"{need}: {'/'.join(sorted(failed))} failed "
                    f"-> {route}; {why}",
                    tick=s.get("tick"))
                break
            if injected:
                self._outcome_diagnosed = {
                    sig for sig in self._outcome_diagnosed
                    if sig[0] != need}
                continue
            # No route available: honest blocked diagnosis,
            # once per failed-set episode — not a journal row
            # every tick while the fort starves.
            signature = (need, frozenset(failed))
            if signature in self._outcome_diagnosed:
                continue
            self._outcome_diagnosed.add(signature)
            diagnosis = (
                f"{why} — no escalation route available: "
                + "; ".join(unavailable)
                + ". The fort cannot fix this need with the "
                  "routes the harness has; naming the missing "
                  "routes instead of repeating the failed one.")
            decisions.insert(0, Decision(
                1, "needs",
                f"{need} route blocked: no working route",
                diagnosis, "log", {"message": diagnosis},
                goal_key=f"outcome:{need}:blocked",
                decider="rule",
                fallback_reason=SAFETY_NET_REASON))
            self.journal.log_event(
                "outcome_blocked", diagnosis, tick=s.get("tick"))
        return decisions

    def blocked_goals(self, now: Optional[float] = None
                      ) -> list[dict[str, Any]]:
        """Goal keys currently in backoff, for the snapshot
        (decider-queued-backoff, 2026-12-02): the goals the
        execute loop will refuse with status "backoff" until
        their 180s backoff expires — the model kept proposing
        them because it could not see them (S1 decision 544).
        One entry per goal still inside its backoff: goal_key,
        the action + kwargs that failed, the reason it failed
        when known (M5 — the postcondition verdict's reason or
        the action's own reason), and ``retry_in_s``
        (seconds until retry, soonest first). Copies, so a
        caller cannot mutate the Planner's memory. Expired
        entries are skipped, not pruned — the dict is read-only
        here; tick() re-derives the live set each tick."""
        now = time.time() if now is None else now
        out = []
        for goal_key, rec in self._last_failure.items():
            remaining = self.backoff_s - (
                now - self._failure_time(rec))
            if remaining <= 0:
                continue
            entry: dict[str, Any] = {
                "goal_key": goal_key,
                "retry_in_s": max(1, round(remaining)),
            }
            if isinstance(rec, dict):
                action = rec.get("action")
                if isinstance(action, str) and action:
                    entry["action"] = action
                kwargs = rec.get("kwargs")
                if isinstance(kwargs, dict):
                    entry["kwargs"] = dict(kwargs)
                # M5: the cause, when the failure recorded one.
                # (A str is immutable, so no copy is needed —
                # unlike the kwargs dict above.)
                reason = rec.get("reason")
                if isinstance(reason, str) and reason.strip():
                    entry["reason"] = reason.strip()
            out.append(entry)
        out.sort(key=lambda e: e["retry_in_s"])
        return out

    def _record(self, d: Decision, tick: Optional[int],
                year: Optional[int], ok: bool, result: str, now: float,
                records: list[dict[str, Any]],
                took_ms: Optional[int] = None,
                detail: Optional[dict[str, Any]] = None) -> None:
        _dec, _fb = self._row_credit(d)
        self.journal.log_decision(d, tick, year, ok=ok, result=result,
                                  took_ms=took_ms,
                                  status="executed" if ok else "failed",
                                  decider=_dec,
                                  fallback_reason=_fb,
                                  detail=detail)
        records.append({**d.to_dict(),
                        "status": "executed" if ok else "failed",
                        "ok": ok, "result": result})

    def _run_ui(self, d: Decision) -> tuple[bool, str]:
        """Run a ui: action (keystroke menu). Returns (ok, reason)."""
        name = d.action[3:]
        if self.display is None:
            # Fail loud, outside the try below: a UI action with no
            # display configured must never fall back to :99. The
            # daemon refuses to start without a display, so this
            # fires only for a standalone Planner built without one.
            raise ValueError(
                "planner: no display configured for ui action "
                f"{d.action!r} — pass display= explicitly "
                "(live :99, scratch :98/:97); refusing to default")
        try:
            if name == "appoint_noble" and self._ui_appoint is not None:
                out = self._ui_appoint(
                    self.client, d.kwargs["position"],
                    d.kwargs["unit_id"], display=self.display)
                return bool(out.get("ok")), str(out.get("reason"))
            if name == "activate_justice" and self._ui_justice is not None:
                out = self._ui_justice(
                    self.client, display=self.display)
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

    def _run_task_action(self, d: Decision) -> ActionResult:
        """One composed-task decision as an ActionResult.

        ``drain_flood`` (the rule/model flood action) and
        ``task:<name>`` (G6: a catalog composed task the model
        proposed) both run the daemon's task through the task
        runner (daemon.run_task) and adapt its dict to the
        ActionResult the execute loop works with — same shape
        as an act() result, so the shared tail (batching,
        verification, journal, backoff, loop detector) needs no
        special case. The result carries the proposed action
        name, so the journal row names what was proposed; the
        reason is the runner's own (a shortage names have/need).
        A task that raises, or returns a non-dict, is a failed
        action with the cause named — never a dead tick and
        never a silent pass. Malformed Decision kwargs (the
        validator normalises model kwargs, but a Decision can
        also be built internally) fail loud here instead of
        reaching run_task: a non-dict kwargs, or a count that
        is not an int in 1..20, never runs. Reserved runner
        keys (wait/_depth) in kwargs are dropped, never
        forwarded — the tick does not let a proposal widen its
        own wait or nesting depth.
        """
        label = d.action
        task = (label[len("task:"):]
                if label.startswith("task:") else label)
        if self._task_runner is None:
            return ActionResult(
                ok=False, action=label,
                reason=(f"{label} has no task runner — the "
                        f"daemon must pass one (Planner "
                        f"task_runner)"),
                fix=(f"run {label} from the daemon, not from a "
                     f"standalone Planner"),
                took_ms=0)
        kwargs = d.kwargs if isinstance(d.kwargs, dict) else None
        if kwargs is None:
            return ActionResult(
                ok=False, action=label,
                reason=(f"{label} kwargs is not an object: "
                        f"{d.kwargs!r:.120}"),
                took_ms=0)
        try:
            if label == "drain_flood":
                # The drain takes no model kwargs (validator
                # drops them; an internal Decision's are
                # ignored the same way) — it runs on the
                # daemon's detected flood.
                out = self._task_runner(task)
            else:
                rest = {k: v for k, v in kwargs.items()
                        if k not in ("count", "wait", "_depth")}
                count = kwargs.get("count", 1)
                if (not isinstance(count, int)
                        or isinstance(count, bool)
                        or not 1 <= count <= 20):
                    return ActionResult(
                        ok=False, action=label,
                        reason=(f"{label} count {count!r} invalid "
                                f"(want int 1-20)"),
                        took_ms=0)
                out = self._task_runner(task, count=count, **rest)
        except Exception as exc:  # noqa: BLE001 - named failure
            return ActionResult(
                ok=False, action=label,
                reason=f"{label} task raised: {exc}",
                took_ms=0)
        if not isinstance(out, dict):
            return ActionResult(
                ok=False, action=label,
                reason=(f"{label} task returned a non-dict "
                        f"result: {type(out).__name__}"),
                took_ms=0)
        detail = out.get("evidence")
        fix = out.get("fix")
        took = out.get("took_ms")
        return ActionResult(
            ok=bool(out.get("ok")),
            action=label,
            reason=str(out.get("reason") or out.get("detail") or ""),
            detail=detail if isinstance(detail, dict) else {},
            fix=fix if isinstance(fix, str) else None,
            took_ms=took if isinstance(took, int)
            and not isinstance(took, bool) else 0)

    def suspended_owned_job_ids(self) -> set[int]:
        """Job ids a planner suspend map owns (eat/drink/
        construction, VG-35): the boundary rules resume these
        when their dwarf is fed/watered/the construction
        clears, so the daemon's ancient-suspended janitor must
        never resume or cancel one out from under its owner.
        Legacy int map values count as one job. Never raises."""
        owned: set[int] = set()
        for suspended in (self._eat_suspended,
                          self._drink_suspended,
                          self._construction_suspended):
            for value in suspended.values():
                if isinstance(value, (set, list, tuple, frozenset)):
                    owned.update(
                        j for j in value
                        if isinstance(j, int)
                        and not isinstance(j, bool))
                elif isinstance(value, int) \
                        and not isinstance(value, bool):
                    owned.add(value)
        return owned

    # -- status ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {"ticks": self.ticks,
                "decisions_made": self.decisions_made,
                "actions_ok": self.actions_ok,
                "actions_failed": self.actions_failed,
                "goals_in_backoff": len(self._last_failure),
                # VG-23: jobs suspended for a meal and awaiting
                # resume (unit -> set of jobs, chain-gap fix);
                # a stuck count here names a dwarf who ate but
                # whose job never resumed. A legacy int value
                # counts as one job.
                "eat_suspended_jobs": sum(
                    len(v) if isinstance(v, (set, list, tuple,
                                             frozenset)) else 1
                    for v in self._eat_suspended.values()),
                "drink_suspended_jobs": sum(
                    len(v) if isinstance(v, (set, list, tuple,
                                             frozenset)) else 1
                    for v in self._drink_suspended.values()),
                # VG-34: jobs suspended for a workshop construction
                # and awaiting resume (unit -> set of jobs, VG-35);
                # a stuck count here names a dwarf whose
                # construction cleared but whose job never resumed.
                # A legacy int value counts as one job.
                "construction_suspended_jobs": sum(
                    len(v) if isinstance(v, (set, list, tuple,
                                             frozenset)) else 1
                    for v in self._construction_suspended.values()),
                # VG-35b: game-suspended constructions whose
                # blocked decision rule 1e3 already journaled
                # (pruned each tick to jobs still suspended) — a
                # stuck count here names a construction the game
                # suspended and the loop has not resumed.
                "game_suspended_constructions":
                    len(self._suspended_construction_logged),
                # Survival escalation (2026-12-04): needs the
                # model is ignoring (goal_key -> consecutive
                # ignored ticks) and the goal keys the ladder
                # injected this tick.
                "survival_ignored_needs": dict(
                    self._survival_ignored),
                "survival_escalated_this_tick": sorted(
                    self._survival_escalated),
                "survival_pending_families": sorted(
                    self._survival_pending_families),
                "survival_landed_last_tick": sorted(
                    self._survival_landed_last_tick),
                # Outcome verification: expectations awaiting
                # their window and routes currently banned for
                # not yielding.
                "outcome_pending": [
                    f"{e.need}:{e.route}" for e in
                    self._outcome.pending()],
                "outcome_failed_routes": sorted(
                    f"{need}:{route}"
                    for need in ("food", "drink",
                                 "production")
                    for route in self._outcome.failed_routes(
                        need, self._outcome_tick or 0))}
