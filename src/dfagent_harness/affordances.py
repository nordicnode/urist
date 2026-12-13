"""Per-tick affordance layer: what the fort can do right now.

Mikey, 2026-12-05: "a smarter, more intuitive way to surface
things like availability to the AI so it already knows what it
can and can't do." The model learned what it could do by failing:
it proposed brew with no plants in stock, smelt with no smelter,
dig on tree trunks, and only found out from ok=0. The one-off
fixes so far (brewable-stock-truth, probe-site-kind,
ghost-mason-prereq, clothing chain line) are all versions of this
same missing thing.

This module is the one mechanism: a per-tick computation over
live state that emits, per action family, AVAILABLE
(prerequisites met) or BLOCKED (the specific blocker + the
concrete step that would unblock it). Like a game UI greying out
a button and saying why. It reuses the existing ground-truth
sources — it never re-derives a fact another module already
owns:

* :mod:`dfagent_harness.materials` ``check_job`` /
  ``check_workshop`` — the SAME checks the queue_job /
  build_workshop fail-fast runs, so AVAILABLE means the action
  would actually execute (the fail-fast would pass it) and
  BLOCKED names the shortage the execution path would refuse
  on. The shortage's own ``fix`` is the unblock step.
* :mod:`dfagent_harness.industries` ``ore_on_hand`` — the
  smelt ore read (by_material BOULDER rows, token-specific).
* :mod:`dfagent_harness.prerequisite` ``dig_hold_reason`` —
  the §5 dig gates (derived site, able miner, pick in play).
* the daemon's derived inputs the snapshot already carries:
  probe-verified workshop sites (``sites``), the derived
  gather box + unmarked brewable count, the derived dig site,
  the season farm plan, the nobles probe's manager verdict,
  the trading cache's depot plan.

Evidence the families are grounded in (live S2 journal,
``df-agent-harness-scratch-s2/journal.db``, 1870 decisions,
269 ok=0, read 2026-12-05):

* brew (queue_job): 306 proposed, 59 ok=0 — every one a
  material shortage (brewable plant stacks, or empty
  barrels). Unblock: gather plants / make barrels.
* cook (queue_job): 257 proposed, 26 ok=0 — raw food stacks
  short. Unblock: gather / fish / hunt.
* make_craft: 330 proposed, 0 ok=0 — the most-proposed job;
  its availability (stone OR wood at the craftsdwarf's) is
  still worth stating, so the model stops spending calls
  checking it.
* make_barrel (34) / make_bed (13) / make_chair (2): 1 wood
  at the carpenter's — one ``carpenter`` family.
* weave_cloth (4) / make_slab (3): thread at the loom /
  stone at the mason's.
* build_workshop: 34 proposed, 18 ok=0 — no accessible
  material (mason needs 1 stone boulder, stone 0) or site
  not free. Unblock: dig stone / pick a verified site.
  (build-workshop-timeout, live 2026-12-06: the clothier's
  shop took ~13.7k game ticks to build because its sole
  CLOTHESMAKER holder had to claim the job — and with no
  holder the action now fails fast. The build line names
  that gate up front: a mapped kind with no sane holder is
  blocked until the labor is toggled on.)
* dig_to_completion: 56 proposed, 7 ok=0 — site refused
  (building overlap), no Dig job appeared (unreachable), job
  never claimed (no miner / no pick).
* designate_gather: 185 proposed, 49 ok=0 — no GatherPlants
  job appeared (picked out) or the pause flag raced.
* set_farm_crop: 74 proposed, 39 ok=0 — crop needs more days
  than the season has left, or an underground crop on a
  sunlit plot.
* manager_order_create: 168 proposed, 1 ok=0 (transport) —
  the manager gate (no manager appointed) holds the route.
* build_depot: 1 proposed, 0 ok=0 — the depot plan's
  buildable verdict is the availability.

A family whose availability cannot be decided from live state
stays OUT of the layer (``None`` — omitted, never guessed):

* labor_toggle ("no such citizen", 36 ok=0) — stale dwarf
  names; no live-state fact decides it.
* set_kitchen_exclusion (4 ok=0) — per-plant: it needs a
  live PLANT item of that plant in stock, which no
  family-level line can state.
* suspend/resume_job, create_burrow, build_trap,
  build_furniture, build_farm_plot, create_stockpile,
  create_zone, designate_chop, deconstruct_building,
  ui:appoint_noble — transient races, stale ids, or a
  site/timing fact the snapshot does not carry (no live tree
  count for chop; furniture completion is a wait, not a
  prerequisite). The ok=0 backstop stays the backstop for
  all of these.
* ensure_manager_office — the office itself (rooms probe)
  is not in snapshot state, so its availability cannot be
  decided here; the cook task ensures the office itself.
* glass / ceramics / soap / bone / leather / gems / milling
  chains — their inputs have no stocks headline
  (:func:`industries.chain_status` says unknown, not zero).
* weave thread reachability — thread in the caverns passes
  the stock check and still cancels ("Needs 1 unused
  thread": materials.py); the layer can only state the stock
  fact, and the ok=0 backstop covers the rest.

Unknown is never zero: a family whose deciding stock key is
missing from the collect is omitted, never rendered as
BLOCKED on an invented shortage (the same rule as
:func:`materials.stock_count`). A workshop whose buildings
section is missing is unknown, never "no workshop".
"""

from __future__ import annotations

from typing import Any, Optional

from . import industries as _industries
from . import materials as _materials
from . import prerequisite as _prerequisite
from .moods import INSANE_MOOD_IDS

__all__ = [
    "FAMILIES",
    "affordance_items",
    "render_affordances",
    "render_affordances_compact",
]

#: The families the layer decides, in render order. The names
#: are the catalog's own words (job names, workshop kinds,
#: action names shortened): brew / cook / craft / carpenter /
#: weave / garments / slab / smelt / forge / charcoal are
#: queue_job jobs (or the manager-order route for cook);
#: build is build_workshop (composite: one line for all kinds,
#: its detail also naming the own-construction-labor gate for
#: mapped kinds — clothier, forge — when no sane citizen holds
#: the labor, so the model learns it before proposing);
#: dig is dig_to_completion / designate_dig via the derived
#: site; gather is designate_gather; farm is set_farm_crop;
#: manager-order is manager_order_create; depot is
#: build_depot.
FAMILIES: tuple[str, ...] = (
    "brew", "cook", "craft", "carpenter", "weave", "garments",
    "slab", "smelt", "forge", "charcoal", "build", "dig",
    "gather", "farm", "manager-order", "depot",
)

#: build_workshop kind -> workshop subtype (actions.
#: WORKSHOP_CATALOG). The mason subtype is "Masons", not
#: "Mason".
_KIND_SUBTYPE: dict[str, str] = {
    "still": "Still",
    "kitchen": "Kitchen",
    "carpenter": "Carpenters",
    "mason": "Masons",
    "craftsdwarf": "Craftsdwarfs",
    "loom": "Loom",
    "clothier": "Clothiers",
    "smelter": "Smelter",
    "forge": "MetalsmithsForge",
    "woodfurnace": "WoodFurnace",
}

#: build_workshop kinds the composite build line covers: the
#: kinds the live model actually proposes (journal evidence
#: above), in the order the line lists them.
_BUILD_KINDS: tuple[str, ...] = (
    "still", "kitchen", "carpenter", "mason", "craftsdwarf",
    "loom", "clothier", "smelter", "forge",
)

#: How the unblock step names a build, per kind.
_KIND_DISPLAY: dict[str, str] = {
    "still": "a still",
    "kitchen": "a kitchen",
    "carpenter": "a carpenter's workshop",
    "mason": "a mason's workshop",
    "craftsdwarf": "a craftsdwarf's workshop",
    "loom": "a loom",
    "clothier": "a clothier's shop",
    "smelter": "a smelter",
    "forge": "a metalsmith's forge",
    "woodfurnace": "a wood furnace",
}


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------

def _stocks(state: Any) -> Optional[dict[str, Any]]:
    """The stocks section, or None when it is not a dict."""
    if not isinstance(state, dict):
        return None
    stocks = state.get("stocks")
    return stocks if isinstance(stocks, dict) else None


def _buildings(state: Any) -> Optional[dict[str, Any]]:
    """The buildings section, or None when it is not a dict."""
    if not isinstance(state, dict):
        return None
    buildings = state.get("buildings")
    return buildings if isinstance(buildings, dict) else None


def _building_list(state: Any) -> Optional[list[Any]]:
    """The buildings list, or None when it is not a list.

    A missing list is unknown, never "no buildings" — every
    workshop-gated family omits on it instead of claiming a
    workshop is absent.
    """
    buildings = _buildings(state)
    if buildings is None:
        return None
    lst = buildings.get("list")
    return lst if isinstance(lst, list) else None


def _built_id(state: Any, subtype: str) -> Optional[int]:
    """The id of a BUILT workshop of the given subtype, or None.

    Built means construction_stage >= 2 — the same bar
    assembler._building_state uses (a brew cannot run on a
    still still under construction, and a workshop whose stage
    the collect does not carry reads as not built, never as a
    guess). Matches on subtype alone across Workshop and
    Furnace (assembler._workshop_or_furnace: subtypes are
    unique across the two types, and furnaces read back as
    type Furnace).
    """
    lst = _building_list(state)
    if lst is None:
        return None
    for b in lst:
        if not isinstance(b, dict):
            continue
        if b.get("subtype") != subtype:
            continue
        if b.get("type") not in ("Workshop", "Furnace"):
            continue
        stage = b.get("construction_stage")
        if (isinstance(stage, int) and not isinstance(stage, bool)
                and stage >= 2):
            bid = b.get("id")
            if isinstance(bid, int) and not isinstance(bid, bool):
                return bid
    return None


def _has_built(state: Any, subtype: str) -> bool:
    """True when a built workshop of the subtype exists."""
    return _built_id(state, subtype) is not None


def _known(stocks: dict[str, Any], key: str) -> bool:
    """True when a stock key's count is known (not None).

    ``brewable_plants`` never returns None (materials computes
    it as 0 without by_material), so it is not a known-check:
    callers that need it require ``by_material`` to be a list
    instead.
    """
    return _materials.stock_count(stocks, key) is not None


def _shortage_parts(shortage: dict[str, Any]
                    ) -> tuple[str, str]:
    """One materials shortage as (blocker, unblock).

    The blocker is the need/have ("need 3 in total (1 empty
    barrel each), have 2"); the unblock is the shortage's own
    fix — the exact action that gets the material, from the
    materials table (the same text the execution path's Fix
    carries).
    """
    need = shortage["need"]
    if need == shortage.get("per_job", need):
        need_txt = f"need {shortage['label']}"
    else:
        need_txt = (f"need {need} in total "
                    f"({shortage['label']} each)")
    return f"{need_txt}, have {shortage['have']}", shortage["fix"]


def _available(family: str, detail: Optional[str] = None
               ) -> dict[str, Any]:
    """An available family item."""
    return {"family": family, "status": "available",
            "blocker": None, "unblock": None, "detail": detail}


def _blocked(family: str, blocker: str,
             unblock: Optional[str] = None,
             detail: Optional[str] = None) -> dict[str, Any]:
    """A blocked family item: blocker + unblock step."""
    return {"family": family, "status": "blocked",
            "blocker": blocker, "unblock": unblock,
            "detail": detail}


def _free_site(sites: Any) -> Optional[tuple[int, int, int]]:
    """First probe-verified free workshop site, or None.

    The assembler's own helper (same function the suggestion
    uses to name a build coordinate) — lazy import, so this
    module stays importable without the assembler.
    """
    try:
        from .assembler import _free_workshop_site as _site_fn
    except Exception:  # noqa: BLE001 - no site helper, no site
        return None
    try:
        return _site_fn(sites)
    except Exception:  # noqa: BLE001 - no site, never a raise
        return None


def _build_text(kind: str, site: Any) -> str:
    """The build step for one workshop kind, with a site.

    ``kind`` is the catalog-legal lowercase kind; the site is
    the probe-verified free 3x3 origin when one is on hand.
    """
    display = _KIND_DISPLAY.get(kind, f"a {kind} workshop")
    at = ""
    if site is not None:
        try:
            at = f" at {site[0]}, {site[1]}, {site[2]}"
        except Exception:  # noqa: BLE001 - no site, no "at"
            at = ""
    return (f"build {display} first "
            f"(build_workshop kind={kind}{at})")


def _workshop_unblock(kind: str, sites: Any, stocks: dict[str, Any],
                      buildings: dict[str, Any]) -> str:
    """The unblock step when a workshop of ``kind`` is missing.

    The material comes first when it is short (the ghost-mason
    shape: a mason's workshop needs stone, and stone 0 means
    the build step is dig, not build); otherwise the build
    itself. A missing verified site is named, never papered
    over — the Placement section holds the verified sites.
    """
    shortages = _materials.check_workshop(kind, stocks, buildings)
    site = _free_site(sites)
    if shortages:
        blocker, fix = _shortage_parts(shortages[0])
        return (f"{blocker} — {fix}; only then "
                f"{_build_text(kind, site)}")
    text = _build_text(kind, site)
    if site is None:
        text += (" — no verified free site on hand; use a "
                 "verified site from Placement")
    return text


def _charcoal_unblock(state: Any, sites: Any) -> str:
    """The unblock step for "no fuel": make charcoal, building
    the wood furnace first when there is none."""
    stocks = _stocks(state) or {}
    buildings = _buildings(state) or {}
    if not _has_built(state, "WoodFurnace"):
        return (_workshop_unblock("woodfurnace", sites, stocks,
                                  buildings)
                + ", then make charcoal "
                "(queue_job job=make_charcoal — 1 wood each)")
    return ("make charcoal at the wood furnace first "
            "(queue_job job=make_charcoal — 1 wood each)")


# ----------------------------------------------------------------------
# queue_job families (workshop + materials.check_job, the same
# gate the fail-fast runs, so AVAILABLE means it executes)
# ----------------------------------------------------------------------

def _brew(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Brew: a built Still, a brewable plant stack, an empty
    barrel — minus the brews already held (queued or in
    progress hold one stack + one barrel each, materials.
    brews_held)."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    # The stacks count is the binding number (one brew consumes
    # one whole stack) and must be known; the barrels must be
    # known; by_material must be present or the plant count
    # (which never returns None) would read 0 on a broken
    # collect and invent a plant shortage.
    if (not isinstance(stocks.get("by_material"), list)
            or _materials.brewable_plant_stacks(stocks) is None
            or not _known(stocks, "empty_barrels")):
        return None
    if not _has_built(state, "Still"):
        return _blocked(
            "brew", "no Still built",
            _workshop_unblock("still", sites, stocks, buildings))
    held = _materials.brews_held(state)
    shortages = _materials.check_job(
        "brew", stocks, count=1, buildings=buildings,
        already_queued=held)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("brew", blocker, unblock)
    return _available("brew")


def _cook(state: Any, sites: Any,
          manager_present: Any) -> Optional[dict[str, Any]]:
    """Cook (the manager-order PrepareMeal route): a built
    Kitchen, a raw food stack, a manager appointed. The
    material gate is check_job("cook") — the same raw-food
    floor the fail-fast enforces (one raw food stack per
    meal, live 2026-12-04). A manager IS required: live
    2026-12-05, task:cook failed "no manager appointed —
    manager orders are never worked without one" while the
    layer said cook ready because the HTTP snapshot route
    passed no manager verdict. A material shortage still
    renders (it is a blocker regardless of the manager); with
    material fine and the manager unknown the family is
    omitted, never claimed ready."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not (_known(stocks, "cookable_stacks")
            or _known(stocks, "raw_food_stacks")):
        return None
    if not _has_built(state, "Kitchen"):
        return _blocked(
            "cook", "no Kitchen built",
            _workshop_unblock("kitchen", sites, stocks, buildings))
    shortages = _materials.check_job(
        "cook", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("cook", blocker, unblock)
    if manager_present is None:
        # Unknown is never a verdict: no probes yet, or the
        # route could only read a failed one. Omit the family.
        return None
    if manager_present is False:
        return _blocked(
            "cook",
            "no manager appointed — manager orders are never "
            "worked without one",
            "appoint a manager "
            "(ui:appoint_noble position=manager)")
    return _available("cook")


def _craft(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Make a craft: a built craftsdwarf's workshop, 1 stone
    OR 1 wood (JOB_MATERIAL_ALTERNATIVES — check_job consults
    it first). Both stocks must be known: with one unknown the
    alternatives check would name the known one's shortage
    while the unknown one might cover the job."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "stone_units") \
            or not _known(stocks, "wood_units"):
        return None
    if not _has_built(state, "Craftsdwarfs"):
        return _blocked(
            "craft", "no craftsdwarf's workshop built",
            _workshop_unblock("craftsdwarf", sites, stocks,
                              buildings))
    shortages = _materials.check_job(
        "make_craft", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("craft", blocker, unblock)
    return _available("craft")


def _carpenter(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Carpenter jobs (barrel / bed / chair / table / door /
    bucket / bin / chest / cabinet): a built carpenter's
    workshop, 1 wood each. make_barrel is the representative
    job — the material is the same for all of them."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "wood_units"):
        return None
    if not _has_built(state, "Carpenters"):
        return _blocked(
            "carpenter", "no carpenter's workshop built",
            _workshop_unblock("carpenter", sites, stocks,
                              buildings))
    shortages = _materials.check_job(
        "make_barrel", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("carpenter", blocker, unblock)
    return _available("carpenter")


def _weave(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Weave cloth: a built loom, 1 thread. The stock check
    reads REACHABLE thread when the probe has run (RR3-1,
    materials.stock_count), so cavern webs block the family
    with the shortage named instead of cancelling live."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "thread_units"):
        return None
    if not _has_built(state, "Loom"):
        return _blocked(
            "weave", "no loom built",
            _workshop_unblock("loom", sites, stocks, buildings))
    shortages = _materials.check_job(
        "weave_cloth", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("weave", blocker, unblock)
    return _available("weave")


def _garments(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Garments (shoes / shirt / trousers / gloves / helm): a
    built clothier's shop, 1 cloth (reachable cloth when
    known, RR3-1). make_shoes is the representative job —
    the material is the same for all."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "cloth_units"):
        return None
    if not _has_built(state, "Clothiers"):
        return _blocked(
            "garments", "no clothier's shop built",
            _workshop_unblock("clothier", sites, stocks,
                              buildings))
    shortages = _materials.check_job(
        "make_shoes", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("garments", blocker, unblock)
    return _available("garments")


def _slab(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Make a memorial slab: a built mason's workshop, 1
    stone. The workshop-missing unblock carries the
    ghost-mason prereq (the build itself needs stone — stone
    0 means dig first, not build)."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "stone_units"):
        return None
    if not _has_built(state, "Masons"):
        return _blocked(
            "slab", "no mason's workshop built",
            _workshop_unblock("mason", sites, stocks, buildings))
    shortages = _materials.check_job(
        "make_slab", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("slab", blocker, unblock)
    return _available("slab")


def _charcoal(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Make charcoal / ash: a built wood furnace, 1 wood.
    make_charcoal is the representative job."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "wood_units"):
        return None
    if not _has_built(state, "WoodFurnace"):
        return _blocked(
            "charcoal", "no wood furnace built",
            _workshop_unblock("woodfurnace", sites, stocks,
                              buildings))
    shortages = _materials.check_job(
        "make_charcoal", stocks, count=1, buildings=buildings)
    if shortages:
        blocker, unblock = _shortage_parts(shortages[0])
        return _blocked("charcoal", blocker, unblock)
    return _available("charcoal")


# ----------------------------------------------------------------------
# Industry families (smelt / forge: workshop + fuel + input)
# ----------------------------------------------------------------------

def _ore_complete(stocks: dict[str, Any]) -> bool:
    """True when the ore read is complete enough that "no ore
    rows" means no ore.

    industries.ore_on_hand's contract: a token with no row is
    absent (unknown, not zero). The read is complete when the
    ore_by_kind headline exists, or when by_material carries
    BOULDER rows at all (then a missing ore token is a real
    absence, not a missing read).
    """
    if isinstance(stocks.get("ore_by_kind"), dict):
        return True
    by_material = stocks.get("by_material")
    if isinstance(by_material, dict):
        # Dict form: the BOULDER rows are keyed "BOULDER|<token>".
        return any(isinstance(key, str)
                   and key.startswith("BOULDER|")
                   for key in by_material)
    if not isinstance(by_material, list):
        return False
    # List form: the BOULDER rows carry type "BOULDER" (the
    # material is the bare token — see _by_material_prefix_units).
    return any(isinstance(entry, dict)
               and entry.get("type") == "BOULDER"
               for entry in by_material)


def _smelt(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Smelt ore: a built smelter, fuel, an ore boulder. The
    ore row is token-specific, so the check is the ore total
    from industries.ore_on_hand — and only when the read is
    complete (see _ore_complete); otherwise the family stays
    out."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "fuel_units"):
        return None
    if not _has_built(state, "Smelter"):
        return _blocked(
            "smelt", "no smelter built",
            _workshop_unblock("smelter", sites, stocks, buildings))
    fuel = _materials.stock_count(stocks, "fuel_units")
    if fuel is not None and fuel < 1:
        return _blocked("smelt", "no fuel (charcoal/coke) in stock",
                        _charcoal_unblock(state, sites))
    ore = _industries.ore_on_hand(stocks)
    if not ore.get("available"):
        return None
    total = ore.get("total")
    if not isinstance(total, int):
        return None
    if total < 1:
        if _ore_complete(stocks):
            return _blocked(
                "smelt", "no ore boulders in stock",
                "mine ore — dig for a mineral vein (see the "
                "Areas section's nearest vein)")
        return None
    return _available("smelt")


def _forge(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Make a weapon: a built metalsmith's forge, a metal bar,
    fuel. The forge build consumes the anvil, so a built forge
    has one — but the BUILD unblock names the anvil when the
    fort holds none (trade for one at the depot)."""
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    if not _known(stocks, "metal_bar_units") \
            or not _known(stocks, "fuel_units"):
        return None
    if not _has_built(state, "MetalsmithsForge"):
        unblock = _workshop_unblock("forge", sites, stocks,
                                    buildings)
        anvil = _materials.stock_count(stocks, "anvil_units")
        if anvil == 0:
            unblock += (" — and no anvil in stock (the build "
                        "consumes it): trade for one at the depot")
        return _blocked("forge", "no metalsmith's forge built",
                        unblock)
    bars = _materials.stock_count(stocks, "metal_bar_units")
    if bars is not None and bars < 1:
        return _blocked("forge", "no metal bars in stock",
                        "smelt ore first (smelt needs a smelter, "
                        "fuel, and ore)")
    fuel = _materials.stock_count(stocks, "fuel_units")
    if fuel is not None and fuel < 1:
        return _blocked("forge", "no fuel (charcoal/coke) in stock",
                        _charcoal_unblock(state, sites))
    return _available("forge")


# ----------------------------------------------------------------------
# Build / dig / gather / farm / manager-order / depot
# ----------------------------------------------------------------------

#: df.mood_type values for the insane moods (planner LP-21):
#: 5 Melancholy, 6 Raving, 7 Berserk. An insane dwarf will not
#: construct (VG-14), so a sole labor holder in one of these
#: moods is no holder at all — the same bar the build_workshop
#: fail-fast uses (actions._INSANE_MOODS). The tuple is the
#: canonical moods.INSANE_MOOD_IDS (lp21-shared-helper). The
#: check below reads the mood INT only, deliberately: it
#: mirrors the fail-fast's int read, so it stays int-only
#: rather than widening to moods.is_insane (which also reads
#: mood_name) — behaviour unchanged.
_INSANE_MOODS = tuple(INSANE_MOOD_IDS)


def _own_labor_block(state: Any, kind: str
                     ) -> Optional[tuple[str, str]]:
    """(blocker, unblock) when no sane citizen holds ``kind``'s
    own construction labor, else None.

    The same verdict the build_workshop fail-fast reaches
    (actions._construction_labor_holders), read off this
    tick's snapshot state instead of a fresh units read: the
    map is actions.WORKSHOP_CONSTRUCTION_LABORS (the single
    source of truth — clothier -> CLOTHESMAKER, forge -> the
    four forge labors), the pool is state["units"]["citizens"]
    with their per-tick ``labors`` lists (the same read the
    gather family makes for HERBALIST). Fail open exactly
    like the gate: an unmapped kind reads as no gate, an
    unknown pool (no units section, no citizens list) reads
    as no verdict, and a holder whose mood field is missing
    reads as sane. An insane-only pool counts as no holder —
    the gate refuses that build, so the line says so too.
    The import is lazy, like _free_site's assembler import,
    so this module stays importable without actions.
    """
    try:
        from .actions import WORKSHOP_CONSTRUCTION_LABORS as _map
    except Exception:  # noqa: BLE001 - no map, no verdict
        return None
    labors = _map.get(kind)
    if not labors:
        return None
    units = state.get("units") if isinstance(state, dict) else None
    citizens = units.get("citizens") if isinstance(units, dict) else None
    if not isinstance(citizens, list):
        return None
    for c in citizens:
        if not isinstance(c, dict):
            continue
        if not any(lab in (c.get("labors") or [])
                   for lab in labors):
            continue
        mood = c.get("mood")
        if (isinstance(mood, int) and not isinstance(mood, bool)
                and mood in _INSANE_MOODS):
            continue
        return None
    names = " / ".join(labors)
    return (f"no citizen holds {names}",
            f"enable {labors[0]} on a citizen first "
            "(labor_toggle)")


def _build(state: Any, sites: Any) -> Optional[dict[str, Any]]:
    """Build a workshop, composite over the kinds the model
    proposes: which kinds are buildable right now (material on
    hand) and which are blocked, grouped by their shortage.
    A kind whose material is unknown is in neither list (an
    unknown stock never invents a shortage — and never claims
    a build is ready either); when every kind is unknown the
    family stays out. The verified-site note rides the detail:
    a build with no verified site on hand has nowhere to go.

    A material-ready kind with a live-grounded own
    construction labor (actions.WORKSHOP_CONSTRUCTION_LABORS:
    clothier, forge) is ready only when a sane citizen holds
    that labor — otherwise it leaves the ready list and the
    detail names the gate up front, with the labor_toggle
    unblock step, so the model learns it before proposing
    the build and hitting the fail-fast. The gate is checked
    only for material-ready kinds: a kind already blocked on
    material names the material shortage, not the labor.
    """
    stocks = _stocks(state)
    buildings = _buildings(state)
    if stocks is None or buildings is None:
        return None
    ready: list[str] = []
    groups: dict[tuple[str, int, str], list[str]] = {}
    order: list[tuple[str, int, str]] = []
    for kind in _BUILD_KINDS:
        alts = _materials.WORKSHOP_MATERIALS.get(kind) or []
        covered = False
        for req in alts:
            have = _materials.stock_count(stocks, req["stock"])
            if (have is not None
                    and have >= int(req["per_job"])):
                covered = True
                break
        if covered:
            ready.append(kind)
            continue
        shortages = _materials.check_workshop(kind, stocks,
                                              buildings)
        if not shortages:
            # Every alternative unknown: neither ready nor
            # blocked — leave the kind out of both lists.
            continue
        first = shortages[0]
        key = (first["label"], first["have"], first["fix"])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(kind)
    labor_blocked: list[tuple[str, str, str]] = []
    still_ready: list[str] = []
    for kind in ready:
        block = _own_labor_block(state, kind)
        if block is None:
            still_ready.append(kind)
        else:
            labor_blocked.append((kind, block[0], block[1]))
    ready = still_ready
    if not ready and not groups and not labor_blocked:
        return None
    detail = ""
    if ready:
        detail += "ready: " + ", ".join(ready)
    for key in order:
        label, have, fix = key
        kinds = ", ".join(groups[key])
        part = (f"{kinds} blocked (need {label}, have {have} "
                f"— {fix})")
        detail += ("; " if detail else "") + part
    for kind, blocker, unblock in labor_blocked:
        part = f"{kind} blocked ({blocker} — {unblock})"
        detail += ("; " if detail else "") + part
    site = _free_site(sites)
    if site is None:
        detail += ("; no verified free site on hand — use a "
                   "verified site from Placement")
    if ready:
        return _available("build", detail=detail)
    if groups:
        first_fix = order[0][2]
    else:
        # Nothing material-ready and nothing material-blocked:
        # the only blockers are labor gates (unreachable with
        # the current two-kind map — every mapped kind shares
        # its material with an unmapped kind — but the verdict
        # is the labor unblock when the map grows to cover one).
        first_fix = labor_blocked[0][2]
    return _blocked("build", detail, first_fix, detail=detail)


def _dig(state: Any, dig_site: Any) -> Optional[dict[str, Any]]:
    """Dig: the §5 gates from prerequisite.dig_hold_reason —
    a derived dig site, an able miner (stress.dig_allowed on
    the MINE holders), a pick in play. The hold reasons
    already name the remedy (no site: wait for the daemon's
    derivation; no pick: forge or trade for one), so the
    blocker IS the unblock step and no separate unblock is
    carried. The family answers "can the fort dig right now"
    via the derived site; a dig elsewhere still goes through
    the dig action's own site check, with ok=0 as backstop."""
    try:
        from .planner import state_summary as _summary_fn
    except Exception:  # noqa: BLE001 - no summary, no verdict
        return None
    try:
        summary = _summary_fn(state)
        hold = _prerequisite.dig_hold_reason(summary, dig_site)
    except Exception:  # noqa: BLE001 - no verdict, never a raise
        return None
    if hold is None:
        return _available("dig")
    return _blocked("dig", hold)


def _gather(state: Any, gather_box: Any,
            gather_brewable_unmarked: Any
            ) -> Optional[dict[str, Any]]:
    """Gather plants: the daemon's derived box with unmarked
    brewable shrubs on hand, and a dwarf holding HERBALIST.
    The box + count ARE the ground truth (the derivation
    already excludes picked-out areas); a zero count is the
    picked-out failure the journal shows, and a missing
    herbalist is the other way no GatherPlants job appears.
    Unknown box or count stays out, never a guess."""
    if gather_box is None:
        return None
    if (not isinstance(gather_brewable_unmarked, int)
            or isinstance(gather_brewable_unmarked, bool)):
        return None
    if gather_brewable_unmarked <= 0:
        # A derived box with zero brewable shrubs is an
        # edible-only box (cabbage/leek — the derivation
        # scores edible+brewable since 2026-12-12): gathering
        # it is exactly the food route, not a picked-out area.
        pass
    citizens = None
    units = state.get("units") if isinstance(state, dict) else None
    if isinstance(units, dict):
        citizens = units.get("citizens")
    if isinstance(citizens, list):
        holders = [
            c for c in citizens
            if isinstance(c, dict)
            and isinstance(c.get("labors"), list)
            and "HERBALIST" in c["labors"]
        ]
        if not holders:
            return _blocked(
                "gather",
                "no dwarf with the HERBALIST labor",
                "toggle HERBALIST on a citizen "
                "(labor_toggle labor=HERBALIST)")
    return _available("gather")


def _has_farm_plot(state: Any) -> bool:
    """True when a FarmPlot building exists (built or
    building)."""
    lst = _building_list(state)
    if lst is None:
        return False
    return any(isinstance(b, dict) and b.get("type") == "FarmPlot"
               for b in lst)


def _farm_light(state: Any, surface_z: Any
                ) -> Optional[tuple[int, int]]:
    """(below, above) fallow plot counts, or None when the
    split cannot be read.

    The plot's z against the fort's surface z is the one
    ground-truth light signal the collect already carries
    (buildings.lua gives each FarmPlot's z; spatial.areas
    gives surface_z). A plot at or above the surface is
    sunlit (light "all"); below it is underground (light
    "dark" or a mix). Only FALLOW plots are counted — a plot
    whose crop_index is -1 (planted plots are >= 0; a missing
    crop_index is a failed read, never "fallow"). Any
    unreadable input (no surface_z, no building list, a
    non-int z) returns None: the light claim is never
    guessed. The biome half of the action's check (which
    above-ground crops a tile supports) is NOT derivable
    from the collect, so the farm line names the constraint
    instead of a verdict: an above-ground crop must also
    grow in its plot's biome, plots in one fort can sit in
    different biomes (live-observed on the 337-04-08 fort:
    plot #3 is BIOME_MOUNTAIN while plots #8/#14 take prickle
    berries), and the line points at the farm task rather
    than naming a crop. The verdict itself stays with the
    action's own probe."""
    if not isinstance(surface_z, int) or isinstance(surface_z, bool):
        return None
    lst = _building_list(state)
    if lst is None:
        return None
    below = above = 0
    for b in lst:
        if not isinstance(b, dict) or b.get("type") != "FarmPlot":
            continue
        crop_index = b.get("crop_index")
        if not isinstance(crop_index, int) or isinstance(crop_index, bool):
            return None
        if crop_index >= 0:
            continue
        z = b.get("z")
        if not isinstance(z, int) or isinstance(z, bool):
            return None
        if z < surface_z:
            below += 1
        else:
            above += 1
    return below, above


def _farm(state: Any, farm_plan: Any,
          surface_z: Any = None) -> Optional[dict[str, Any]]:
    """Plant a crop: the daemon's season plan
    (farm_plan.compute_season_plan output, previous tick's —
    the same convention as the dig site). A plot with a crop
    assigned is AVAILABLE with the crop named; all plots
    fallow is BLOCKED with the plan's own why; no plots at
    all is BLOCKED with the build step. A None plan (not
    derived yet) or a plan for plots that need nothing stays
    out — the action is not futile there, it is unnecessary.

    The plan is absent or empty whenever the planner loop is
    paused (the HTTP route's snapshots and the A/B arms) — the
    exact case the fixed-baseline A/B exposed: the model
    proposed an underground crop on sunlit plots twice with no
    farm line at all. With no plan content, the fallow plots'
    z against the surface (``_farm_light``) still decides the
    light rule:
    AVAILABLE with a detail naming which plots can take
    underground crops and which cannot. It is not BLOCKED on
    an all-above-ground fort because an above-ground crop can
    still be valid there (its biome check belongs to the
    action's probe, not the collect); the detail names the
    constraint instead of guessing the biome verdict — the
    crop must also grow in its plot's biome, plots in one
    fort can sit in different biomes, so the line points at
    the farm task rather than naming a crop.
    """
    if not isinstance(farm_plan, dict):
        farm_plan = None
    if not farm_plan:
        # No plan CONTENT — None (the loop is paused, the route
        # assembled it) or {} (the planner found nothing to
        # plant): the readable building list still decides. An
        # unreadable list stays out (never "no plot" on a
        # failed read).
        lst = _building_list(state)
        if lst is None:
            return None
        if not any(isinstance(b, dict)
                   and b.get("type") == "FarmPlot" for b in lst):
            return _blocked(
                "farm", "no farm plot built",
                "build one on soil (build_farm_plot)")
        split = _farm_light(state, surface_z)
        if split is None:
            return None
        below, above = split
        if below == 0 and above == 0:
            return None
        if below == 0:
            return _available(
                "farm",
                detail=(f"all {above} fallow plot(s) are above ground "
                        "(sunlit) — only above-ground crops can be "
                        "planted there; underground crops (plump "
                        "helmets, cave wheat, pig tails, sweet pods, "
                        "quarry bushes, dimple cups) need a plot "
                        "below the surface (build_farm_plot "
                        "underground); an above-ground crop must also "
                        "grow in its plot's biome — plots in one fort "
                        "can sit in different biomes, so do not guess "
                        "a crop: run the farm task (POST "
                        "/v1/tasks/farm), which probes each plot's "
                        "light and biome and plants a crop that grows "
                        "there"))
        if above == 0:
            return _available(
                "farm",
                detail=(f"{below} fallow plot(s) below the surface — "
                        "underground crops can be planted "
                        "(set_farm_crop)"))
        return _available(
            "farm",
            detail=(f"{below} fallow plot(s) below the surface "
                    "(underground crops only there), "
                    f"{above} above ground (above-ground crops "
                    "only); an above-ground crop must also grow in "
                    "its plot's biome — plots in one fort can sit in "
                    "different biomes, so do not guess a crop: run "
                    "the farm task (POST /v1/tasks/farm), which "
                    "probes each plot's light and biome and plants a "
                    "crop that grows there"))
    for pid, entry in farm_plan.items():
        if not isinstance(entry, dict):
            continue
        plant = entry.get("plant")
        if isinstance(plant, str) and plant:
            return _available(
                "farm", detail=f"plant {plant} on plot #{pid}")
    for pid, entry in farm_plan.items():
        if not isinstance(entry, dict):
            continue
        why = entry.get("why")
        if isinstance(why, str) and why:
            return _blocked("farm", f"plot #{pid} fallow: {why}")
    return _blocked("farm", "no plot can be planted this season")


def _manager_order(manager_present: Any
                   ) -> Optional[dict[str, Any]]:
    """Manager orders: a manager must be appointed, or the
    orders sit unvalidated forever (planner §3). None (probe
    failed) stays out."""
    if manager_present is True:
        return _available("manager-order")
    if manager_present is False:
        return _blocked(
            "manager-order", "no manager appointed",
            "appoint a manager "
            "(ui:appoint_noble position=manager)")
    return None


def _depot(state: Any, trading: Any) -> Optional[dict[str, Any]]:
    """Build a depot: the trading cache's depot plan
    (trading.plan_depot — buildable only when exactly one
    depot can be built: none exists yet, a legal site exists,
    material is available). A depot already built makes a
    second one futile; a refused plan names its refusals in
    the summary. No trading cache stays out."""
    if trading is None or not isinstance(trading, dict):
        return None
    lst = _building_list(state)
    if lst is not None and any(
            isinstance(b, dict) and b.get("type") == "TradeDepot"
            for b in lst):
        return _blocked("depot", "a trade depot already exists")
    plan = trading.get("depot_plan")
    if plan is None or not isinstance(plan, dict):
        return None
    if plan.get("buildable") is True:
        site = plan.get("site")
        pos = (site.get("pos") if isinstance(site, dict)
               else None)
        if (isinstance(pos, (list, tuple)) and len(pos) == 3
                and all(isinstance(p, int)
                        and not isinstance(p, bool) for p in pos)):
            detail = f"buildable at ({pos[0]}, {pos[1]}, {pos[2]})"
        else:
            detail = "buildable"
        return _available("depot", detail=detail)
    summary = plan.get("summary")
    if isinstance(summary, str) and summary:
        return _blocked("depot", f"depot plan refused: {summary}")
    return _blocked("depot", "depot plan refused")


# ----------------------------------------------------------------------
# The layer
# ----------------------------------------------------------------------

def affordance_items(state: Any, *,
                     sites: Any = None,
                     gather_box: Any = None,
                     gather_brewable_unmarked: Any = None,
                     dig_site: Any = None,
                     farm_plan: Any = None,
                     manager_present: Any = None,
                     trading: Any = None,
                     surface_z: Any = None) -> list[dict[str, Any]]:
    """The affordance items for this snapshot, in FAMILIES
    order. Each item is {"family", "status", "blocker",
    "unblock", "detail"}: status is "available" or "blocked";
    a blocked item always carries the blocker, and the
    unblock step when one exists (a dig hold reason already
    names its remedy, so dig carries none). Families that
    cannot be decided from live state are absent — never a
    guessed verdict. A non-dict state reads as no items,
    never a raise."""
    if not isinstance(state, dict):
        return []
    items: list[dict[str, Any]] = []
    for item in (
            _brew(state, sites),
            _cook(state, sites, manager_present),
            _craft(state, sites),
            _carpenter(state, sites),
            _weave(state, sites),
            _garments(state, sites),
            _slab(state, sites),
            _smelt(state, sites),
            _forge(state, sites),
            _charcoal(state, sites),
            _build(state, sites),
            _dig(state, dig_site),
            _gather(state, gather_box, gather_brewable_unmarked),
            _farm(state, farm_plan, surface_z),
            _manager_order(manager_present),
            _depot(state, trading)):
        if item is not None:
            items.append(item)
    return items


def render_affordances(items: list[dict[str, Any]]
                       ) -> tuple[str, str]:
    """The Affordances section: header line (the contract:
    BLOCKED will fail, propose the unblock step instead),
    one ready line for the families with nothing to say, one
    line per blocked family, one line per available family
    with a detail (the farm crop, the depot site, the build
    kinds). Returns (text, short) — the short form is the
    diff one-liner."""
    lines = [
        "Affordances — read before proposing: a BLOCKED action "
        "will fail; propose its unblock step instead.",
    ]
    ready = [it["family"] for it in items
             if it["status"] == "available"
             and not it.get("detail")]
    if ready:
        lines.append("  ready: " + ", ".join(ready))
    if not items:
        lines.append("  (nothing decidable from this snapshot)")
    for it in items:
        if it["status"] == "available" and it.get("detail"):
            lines.append(f"  {it['family']}: {it['detail']}")
        elif it["status"] == "blocked":
            line = f"  BLOCKED {it['family']}: {it['blocker']}"
            if it.get("unblock"):
                line += f" — {it['unblock']}"
            lines.append(line)
    n_ready = sum(1 for it in items
                  if it["status"] == "available")
    n_blocked = sum(1 for it in items
                    if it["status"] == "blocked")
    short = (f"{n_ready} ready, {n_blocked} blocked"
             if items else "none decidable")
    return "\n".join(lines), short


def _short_blocker(item: dict[str, Any]) -> str:
    """A blocked item's blocker, shortened for the compact
    form (first clause, capped)."""
    blocker = item.get("blocker") or ""
    head = blocker.split(" — ")[0]
    return head if len(head) <= 60 else head[:57] + "..."


def render_affordances_compact(items: list[dict[str, Any]]) -> str:
    """Affordances reduced to one line (the cut-order
    compaction): ready names, then each blocked family with
    its short blocker — the verdicts survive under pressure.
    """
    if not items:
        return "Affordances: nothing decidable."
    parts: list[str] = []
    ready = [it["family"] for it in items
             if it["status"] == "available"]
    if ready:
        parts.append("ready: " + ", ".join(ready))
    blocked = [it for it in items if it["status"] == "blocked"]
    if blocked:
        parts.append("blocked: " + ", ".join(
            f"{it['family']} ({_short_blocker(it)})"
            for it in blocked))
    return "Affordances: " + "; ".join(parts) + "."
