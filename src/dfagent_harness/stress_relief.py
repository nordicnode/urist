"""LP-26 stress relief: craft orders + cooked meals from unmet needs.

Pure functions only — no harness imports, no RPC, no live game.
The planner calls :func:`craft_step` / :func:`cook_step` from
decide() (rules 1f/1g) and lifts the returned decision dict
verbatim, the same shape as ``slab.next_slab_step``.

Live grounding (coordinator-verified, 2026-11-30, tick 158427):
Logem Uzolònul, sole citizen, stress level 100000, category 0
("at breaking point"). His unmet needs, by focus (focus below
zero reads as unmet — dwarves.NEED_UNMET_FOCUS):

* PrayOrMeditate -140660 x2 + -28132 — no temple; no DFHack
  route (see INTEGRATION.md §(d)).
* CraftObject -70330 — no crafting has ever happened.
* EatGoodMeal -28132 — no cooked meals have ever happened.
* BeWithFamily -12584, Socialize -6292 — UNFIXABLE (family dead,
  sole citizen). MakeMerry/BeCreative/AcquireObject/BeExtravagant
  -13622..-14066 — no tavern/performances; no route.

The goal is NOT to cure the stress outright — the DF wiki Stress
page says recovery takes in-game YEARS even under ideal
conditions (long-term stress decreases <= 43,564/year), and its
own testing lists "being unable to craft an item" and "not
having decent meals" under "Things that didn't matter" for
long-term memory. The goal is to prevent the BREAKDOWN: keep
short-term stress from spiking by satisfying needs regularly.
Live evidence that small reliefs help: drinking / sleeping /
eating each shaved a few points (100000 -> 99989 -> 99983 ->
99980) when they happened.

Relief-labor exception (read this before touching the toggle
steps): stress.py / STRESS.md §2.1 EXCLUDES category-0 citizens
from labor candidacy entirely — a breaking dwarf reads as idle
and would otherwise sort first for every new labor. These rules
are the deliberate, narrow exception: STONE_CRAFT and COOK are
RELIEF labors, not production labors, and (VG-33) the
CONSTRUCTION labor for the workshop's build material
(CARPENTER for a wood build, MASON for a stone build) is a
second, separate toggle, scoped to the workshop-build step
only. A craft / cooked meal can only satisfy its need when a
dwarf works the job, and the job can only be worked by a dwarf
holding the labor — with a sole citizen at category 0, the
exclusion would make both rules dead code. The construction
toggle is retained as a sequencing step under VG-55 (it is NOT
required to build — no labor gates ConstructBuilding uptake),
so the relief flow is not rewired. The exception is
scoped to exactly these labors, only when the matching need is
deeply unmet, one toggle per tick per rule, and it does NOT
re-enable general labor candidacy: rank_candidates is
unchanged, the dig gate is unchanged, and rules 1b/1c still
never toggle a production labor onto a category-0 dwarf.
STRESS.md §2.5 records the amendment; the §4 live-proof bar
("no labor_toggle on Logem") is amended the same way. The risk
is real and named: a breaking dwarf given a relief labor may
spend lucid time crafting instead of eating or drinking —
mitigations are the priority (4, below survival rules), one job
at a time, and rule 1e, which still suspends his job when
hunger crosses 30,000.

Guards (no spam): each step fires at most one decision per
tick, one job at a time (a MakeCrafts / PrepareMeal already
queued suppresses the queue step), and the queue steps gate on
material (stone for a stone craft; 1 cookable food stack for
a meal — the live rule, 2026-12-04). VG-34: the
craft queue step also gates on the workshop being built
(construction_stage 0 waits, it does not queue), and the build
step gates on the buildings section being present
(has_buildings False waits, it does not order a second
placement on unknown state). A failed
step backs off under its goal key like every other rule.
"""

from __future__ import annotations

from typing import Any, Optional

from .moods import is_insane as _is_insane
from .stone_supply import STONE_FLOOR
from .wood_supply import WOOD_FLOOR

__all__ = [
    "CRAFT_NEED",
    "MEAL_NEED",
    "NEED_FOCUS_DEEP",
    "CRAFT_LABOR",
    "CRAFT_LABOR_BY_MATERIAL",
    "COOK_LABOR",
    "CONSTRUCTION_LABOR_BY_MATERIAL",
    "CRAFT_WORKSHOP_SUBTYPE",
    "KITCHEN_WORKSHOP_SUBTYPE",
    "KITCHEN_BUILD_GOAL_KEY",
    "CRAFT_JOB",
    "GOOD_MEAL_UNIT_VALUE",
    "worst_need_focus",
    "meal_value_gate",
    "craft_step",
    "cook_step",
]

#: df.need_type names, as units.lua emits them (tostring of the
#: enum). CraftObject is satisfied by making a craft; EatGoodMeal
#: by eating a cooked meal.
CRAFT_NEED = "CraftObject"
MEAL_NEED = "EatGoodMeal"

#: "Deeply unmet": focus at or below this fires a relief step.
#: Focus below zero is unmet (dwarves.NEED_UNMET_FOCUS); -20000
#: is twice the stress big move (dwarves.STRESS_BIG_MOVE is
#: 10000), well past noise, and both live LP-26 values clear it
#: (CraftObject -70330, EatGoodMeal -28132).
NEED_FOCUS_DEEP = -20000

#: EatGoodMeal satisfaction is value-gated: a meal worth OVER
#: this many ☼ per unit (or a preferred food) resets the need;
#: a cheaper meal does not (wiki Personality need; live
#: proof/mood-meal-siege 2026-12-14: 12☼/unit biscuits eaten,
#: focus unmoved; a >20☼/unit meal reset focus -60000 -> +394).
#: stocks.lua mirrors the 20 in its good-meal / valuable-stack
#: reads; the two must agree.
GOOD_MEAL_UNIT_VALUE = 20

#: Crafts queued for the neediest dwarf that complete (or vanish)
#: while his CraftObject focus keeps falling, before the planner
#: backs the needs:craft queue off (audit #12). Live on S2 the
#: rule re-queued one craft per completion for 236 completions
#: while the needy dwarf's focus fell -69585 -> -130735 — the
#: crafts were made by another dwarf, not the needy one, so the
#: need never lifted and the loop detector fired.
CRAFT_FUTILE_MAX = 3

#: Relief labors (the STRESS.md §2.5 exception — see the module
#: docstring). Fixture unit_labors carries both tokens.
CRAFT_LABOR = "STONE_CRAFT"

#: Craft labor by the material the queued craft will use (audit
#: #12, scratch run 1, 2026-12-05): the relief toggle must enable
#: the labor for the material the queue step picks — stone ->
#: STONE_CRAFT, wood -> WOOD_CRAFT. The first version always
#: toggled STONE_CRAFT while the queue picked wood whenever stone
#: was 0 (live S2: stone 0, wood ~277u), so the neediest dwarf
#: gained a labor for crafts that were never queued, Cog kept
#: claiming the wood crafts, and the futility block cleared the
#: instant it engaged (its cause check looked for STONE_CRAFT,
#: which the needy dwarf already held). A MakeCrafts job with a
#: stone item needs the stonecrafting labor, with wood the
#: woodcrafting labor (DF job assignment); bone is not a queue
#: material here — the queue step only picks stone/wood, same
#: order as materials.JOB_MATERIAL_ALTERNATIVES["make_craft"].
CRAFT_LABOR_BY_MATERIAL: dict[str, str] = {
    "stone": "STONE_CRAFT",
    "wood": "WOOD_CRAFT",
}
COOK_LABOR = "COOK"

#: Build material (the "stone" / "wood" name craft_step picks,
#: stone first like the workshop catalog) -> the construction
#: labor the workshop's ConstructBuilding job needs. The twin of
#: actions.CONSTRUCTION_LABOR_BY_ITEM_TYPE (keyed there by
#: df.item_type: BOULDER -> MASON, WOOD -> CARPENTER); the
#: agreement test in tests/test_lp26_stress_relief.py pins the
#: two maps together so they cannot drift apart silently.
#: Grounding: DF wiki Building designer (mason for stone,
#: carpenter for wood) + Workshop ("a dwarf with the appropriate
#: labor enabled to build the workshop") + in-repo
#: docs/CERAMICS.md §6.1 + live VG-33 (wood craftsdwarf's #22
#: unworked 120 s, sole citizen holding neither labor). See
#: INTEGRATION.md (VG-33) for the full grounding and the honest
#: caveat (the live evidence is confounded by the dwarf's
#: berserk state; the live-proof bar settles it).
CONSTRUCTION_LABOR_BY_MATERIAL: dict[str, str] = {
    "stone": "MASON",
    "wood": "CARPENTER",
}

#: Workshop subtype for the craftsdwarf's workshop, as
#: buildings.lua emits it (tostring(df.workshop_type[...]);
#: runtime-enums-0.47.05-r8.json workshop_types).
CRAFT_WORKSHOP_SUBTYPE = "Craftsdwarfs"

#: JOB_SPECS key for a stone craft (plain job MakeCrafts,
#: fixture job_types[83] == live 83 — the fixture is indexed by
#: live value since its 2026-12-04 re-derivation; before that it
#: drifted (PrepareMeal fixture 114 vs live 115, PullLever
#: fixture 147 vs live 149), so live-proof must read the queued
#: job's TYPE NAME back from the jobs list; postcondition matches
#: plain jobs by name for exactly this reason).
CRAFT_JOB = "make_craft"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _count(value: Any) -> int:
    return value if _is_int(value) else 0


def _workshop(summary: dict[str, Any], subtype: str
              ) -> Optional[dict[str, Any]]:
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return None
    for b in buildings:
        if isinstance(b, dict) and b.get("type") == "Workshop" \
                and b.get("subtype") == subtype:
            return b
    return None


def _queued_jobs(summary: dict[str, Any], job_type: str) -> int:
    jobs = summary.get("jobs")
    if not isinstance(jobs, list):
        return 0
    return sum(1 for j in jobs
               if isinstance(j, dict) and j.get("type") == job_type)


def _pending_manager_order_amount(summary: dict[str, Any],
                                  job_type_name: str) -> int:
    """Total amount_left on pending manager orders of one job
    type (0 when the summary carries none). A pending PrepareMeal
    order is a meal already in flight — the relief step must not
    order a second one."""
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


def worst_need_focus(citizens: Any, need: Any,
                     skip_insane: bool = False
                     ) -> tuple[Optional[int], Optional[dict[str, Any]]]:
    """Deepest focus for one need across citizens, + its citizen.

    Returns (focus, citizen) for the lowest focus found, or
    (None, None) when no citizen carries the need. Malformed
    input never raises: a non-list citizens, a non-dict citizen,
    a missing/non-list needs list, a non-str need name, or a
    non-int focus is skipped, never counted. A non-str ``need``
    matches nothing. ``skip_insane``: when True, citizens
    carrying an insane mood (Melancholy/Raving/Berserk) are
    skipped — they take no orders and can never hold the labor
    a relief toggle would enable, so for any relief purpose
    they are not the "neediest" (live S2 2026-12-05: Udib
    Kinrigòth, Melancholy, held the deepest CraftObject focus
    while the toggle on him failed "no such citizen" every
    time — act_labor.lua resolves against sane-only
    isCitizen, the citizen list against isCitizen(u, true)).
    Default False: the plain deepest-focus query, unchanged
    for callers that only read the need (the production-kitchen
    ownership check, the idle socialize check).
    """
    if not isinstance(need, str) or not need:
        return None, None
    if not isinstance(citizens, (list, tuple)):
        return None, None
    worst: Optional[int] = None
    worst_citizen: Optional[dict[str, Any]] = None
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if skip_insane and _is_insane(citizen):
            continue
        needs = citizen.get("needs")
        if not isinstance(needs, list):
            continue
        for entry in needs:
            if not isinstance(entry, dict):
                continue
            if entry.get("need") != need:
                continue
            focus = entry.get("focus")
            if not _is_int(focus):
                continue
            if worst is None or focus < worst:
                worst = focus
                worst_citizen = citizen
    return worst, worst_citizen


def _stress_category(citizen: dict[str, Any]) -> int:
    """Stress category, 0 (breaking) when unreadable — the
    idle._stress_category fail-closed rule, restated locally
    so this module keeps its import surface. A missing or
    malformed stress record must never read as calm hands."""
    stress = citizen.get("stress")
    if not isinstance(stress, dict):
        return 0
    category = stress.get("category")
    if not _is_int(category) or category not in range(7):
        return 0
    return category


def _neediest_without_labor(citizens: Any, need: str, labor: str
                            ) -> Optional[dict[str, Any]]:
    """The citizen with the deepest focus for ``need`` among
    those lacking ``labor`` (deepest focus first, lowest id
    breaks ties). Citizens without a labors list are skipped
    (fail closed: unknown labors are never read as "lacks it").
    Insane citizens are skipped too: a labor_toggle on one
    fails "no such citizen" at execution (act_labor.lua is
    sane-only), so a toggle aimed at him can never land —
    live S2 2026-12-05, Udib Kinrigòth, Melancholy.
    Returns None when nobody qualifies.
    """
    if not isinstance(citizens, (list, tuple)):
        return None
    # VG-49: a category-0 dwarf takes no work jobs, so a
    # relief toggle aimed at him while an able dwarf exists
    # is wasted — the able candidate wins even at a shallower
    # focus. Category 0 is only the fallback when nobody able
    # qualifies (the sole-citizen LP-26 relief exception: his
    # labor is still the only route there is).
    best: Optional[dict[str, Any]] = None
    best_key: Optional[tuple[int, int, int]] = None
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if _is_insane(citizen):
            continue
        labors = citizen.get("labors")
        if not isinstance(labors, list) or labor in labors:
            continue
        focus, _ = worst_need_focus([citizen], need)
        if focus is None:
            # No entry for this need: focus reads 0, so an
            # able dwarf with no need entry still beats a
            # breaking candidate (band sorts first) while a
            # deep-need able dwarf beats him on focus.
            focus = 0
        cid = citizen.get("id")
        key = (0 if _stress_category(citizen) >= 1 else 1,
               focus, cid if _is_int(cid) else 1 << 62)
        if best_key is None or key < best_key:
            best = citizen
            best_key = key
    return best


def _has_labor(citizens: Any, labor: str) -> bool:
    """True when an ABLE citizen holds ``labor``. An insane
    citizen (LP-21: mood 5/6/7 Melancholy/Raving/Berserk)
    takes no orders, so his holding the labor must not read
    as "held": the craft / kitchen build steps would
    otherwise never toggle the construction labor onto a
    sane dwarf (the workshop never gets built), and the meal
    step would never toggle COOK (the needy dwarf starves
    while the rule thinks a cook exists). Same module-local
    ``_is_insane`` as the rest of this module — the VG-49
    drift test pins the mood sets to planner's, and the
    shared-helper refactor stays flagged-not-done. A missing
    or malformed mood reads as sane (fail-open, like
    ``_is_insane``): an unreadable record must never
    silently drop a dwarf from relief. A sane category-0
    holder does not count either (VG-49: he takes no work
    jobs at all — Logem held COOK-class labors for 68k+
    ticks and claimed nothing, so counting him reads the
    meal/construction route as staffed while the queued
    work sits handless and the toggle onto an able dwarf
    never fires; idle._holders and planner._able_holder
    already exclude him, this was the relief-side copy that
    missed it). Category 1 counts: a highly stressed dwarf
    works. Unreadable stress reads category 0 (fail-closed,
    _stress_category) and does not count."""
    if not isinstance(citizens, (list, tuple)):
        return False
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if _is_insane(citizen):
            continue
        if _stress_category(citizen) == 0:
            continue
        labors = citizen.get("labors")
        if isinstance(labors, list) and labor in labors:
            return True
    return False


def _breaking_holder(citizens: Any, labor: str) -> bool:
    """True when a sane category-0 citizen holds ``labor``.
    The sole-citizen fallthrough: with nobody lacking the
    labor to toggle, his holding it is the only route there
    is, so the build/order step fires instead of silence.
    An insane holder is not this — LP-21 silence stands."""
    if not isinstance(citizens, (list, tuple)):
        return False
    return any(
        isinstance(c, dict) and not _is_insane(c)
        and _stress_category(c) == 0
        and isinstance(c.get("labors"), list)
        and labor in c["labors"]
        for c in citizens)


def craft_step(summary: Any, workshop_sites: Any
               ) -> Optional[dict[str, Any]]:
    """The single next craft-relief step, or None.

    One step at a time: enable the construction labor for the
    build material (VG-33) -> build the craftsdwarf's workshop
    -> enable STONE_CRAFT on the neediest dwarf lacking it ->
    queue one stone craft. ``summary`` is the planner _summary
    shape (stone/wood levels, buildings, jobs, citizen_list);
    ``workshop_sites`` is the area-derived site list — the
    build step carries sites[0] as a placeholder and the
    planner re-pins it to the first site no earlier rule
    claimed this tick (same convention as slab.next_slab_step).
    The construction-labor toggle fires only when the build
    itself would fire (material + site present) and no sane
    citizen holds the labor for the material the build will
    use (stone first, like the catalog) — an insane holder
    does not count (_has_labor skips mood 5/6/7, LP-21).
    VG-55: the toggle is NOT required
    to build — no labor gates ConstructBuilding uptake — it is
    retained as a sequencing step so the live-proved relief
    flow is not rewired; the build would proceed without it.
    The queue
    step gates on stone >= 1 OR wood >= 1 (LP-26 stress fix:
    a craft is stone or wood — materials
    .JOB_MATERIAL_ALTERNATIVES). The spec carries explicit
    material job_items, chosen at queue time from what is on
    hand, stone first (2026-12-04, bare-plain-jobs: a bare
    MakeCrafts job IS claimed and "worked" but vanishes
    producing nothing, and the manager-created job is ALSO
    bare — so the queue is NOT a live test of the bare job;
    the live-proof bar is a craft in stock: 1 BOULDER -> 3
    stone crafts, 1 WOOD -> 2 oak crafts per job). VG-34: the build
    step does not fire when the buildings section failed
    (``has_buildings`` False — a failed collect reads as "no
    workshop" and would order a second placement while one is
    pending; a missing key reads as True, the old behaviour),
    and the queue step does not fire on a workshop still under
    construction (``construction_stage`` exactly 0 — a craft
    queued on an unbuilt workshop sits unworked and its queued
    presence then silences the rule; a missing / non-int stage
    reads as built, the old behaviour). The workshop stands
    before either step fires — the rule waits on the
    construction instead of re-ordering or queueing past it.
    Audit #12: the craft-labor toggle fires for the neediest dwarf
    whenever he lacks the labor for the material the queue step
    will pick (stone -> STONE_CRAFT, wood -> WOOD_CRAFT) — the old
    nobody-holds gate left him permanently ineligible while an
    incumbent crafter held it, so the incumbent made every craft
    and the need never lifted; the first fix still toggled only
    STONE_CRAFT while the queue picked wood (stone 0 on S2), so
    the needy dwarf stayed ineligible for the crafts actually
    queued. The planner backs the queue off after
    CRAFT_FUTILE_MAX crafts complete while the neediest focus
    keeps falling (see planner._craft_futility_observe).
    """
    if not isinstance(summary, dict):
        return None
    citizens = summary.get("citizen_list")
    focus, worst = worst_need_focus(citizens, CRAFT_NEED)
    if focus is None or focus > NEED_FOCUS_DEEP:
        return None
    stone = _count(summary.get("stone"))
    wood = _count(summary.get("wood"))
    # The craft the queue step below will pick: stone when any is
    # on hand, else wood (same order as the queue step and as
    # materials.JOB_MATERIAL_ALTERNATIVES["make_craft"]). The
    # relief labor must match it (see CRAFT_LABOR_BY_MATERIAL):
    # the toggle and the queue below read the same values, so
    # they cannot disagree about which labor the next craft needs.
    # No material on hand: no craft can be queued, and the labor
    # falls back to CRAFT_LABOR (the old behaviour) — the toggle
    # is harmless either way there.
    # Wood reserve (wood-supply): wood at or below WOOD_FLOOR
    # is survival stock (barrels/beds/door/shelter wall) and
    # craft relief must not burn it — live scratch 2026-12-13
    # the old rule queued a wood craft against the fort's last
    # log (wood 1, stone 0, empty barrels 0). Only surplus wood
    # above the floor is a craft material; with stone 0 and
    # wood reserved there is no craft material and the rule
    # waits for the felling rule to refill past the floor.
    # Stone reserve (stone-supply): the same shape — stone at
    # or below STONE_FLOOR is mason/smelter/forge/slab stock
    # (live decisions 900/901 stone 0 blocking those builds),
    # so only surplus stone above the floor is a craft
    # material; the dig rule refills the reserve first.
    craft_material = ("stone" if stone > STONE_FLOOR else "wood"
                      if wood > WOOD_FLOOR else None)
    # The bare make_craft job carries no material: the dwarf
    # takes what is nearest, so queueing on surplus wood while
    # reserve stone sits in stock burns the reserve (live
    # scratch 2026-12-13: stone 1u -> 0u across two craft
    # queues while wood was surplus). The craft waits until
    # the other material is surplus too, or gone.
    if craft_material == "wood" and 0 < stone <= STONE_FLOOR:
        craft_material = None
    elif craft_material == "stone" and 0 < wood <= WOOD_FLOOR:
        craft_material = None
    craft_labor = (CRAFT_LABOR_BY_MATERIAL.get(craft_material)
                   if craft_material is not None else CRAFT_LABOR)
    workshop = _workshop(summary, CRAFT_WORKSHOP_SUBTYPE)
    sites = workshop_sites if isinstance(workshop_sites, list) \
        else []
    if workshop is None:
        # VG-34: a failed buildings collect reads as "no
        # workshop" — ordering a build on unknown state would
        # place a second workshop while one is pending. The
        # planner's other build rules already gate on
        # has_buildings; this rule does now too. A summary
        # without the key (older callers, tests) keeps the old
        # behaviour.
        if summary.get("has_buildings") is False:
            return None
        if stone <= STONE_FLOOR and wood <= WOOD_FLOOR:
            return None
        if not sites:
            return None
        material, amount = ("stone", stone) \
            if stone > STONE_FLOOR \
            else ("wood", wood)
        construction_labor = CONSTRUCTION_LABOR_BY_MATERIAL.get(
            material)
        if construction_labor is not None and not _has_labor(
                citizens, construction_labor):
            # VG-33, retained under VG-55: the labor toggle is
            # the build step for this tick, on the neediest
            # dwarf lacking it (same selection as the
            # STONE_CRAFT toggle below). It is NOT required to
            # build — no labor gates ConstructBuilding uptake
            # (VG-55) — it is kept as a sequencing step so the
            # live-proved relief flow is not rewired. A second,
            # separate toggle, scoped to the workshop build
            # (STRESS.md §2.5): it enables only this labor,
            # never general candidacy.
            neediest = _neediest_without_labor(
                citizens, CRAFT_NEED, construction_labor)
            if neediest is None and not _breaking_holder(
                    citizens, construction_labor):
                return None
            if neediest is not None:
                name = neediest.get("name") or f"#{neediest.get('id')}"
                return {
                    "priority": 4, "domain": "needs",
                    "decision": f"enable {construction_labor} on "
                                f"{name} (craft relief — workshop "
                                f"build)",
                    "reason": (f"{name}'s CraftObject need is deeply "
                               f"unmet (focus {focus}) and nobody "
                               f"holds {construction_labor} — enable "
                               f"it first (STRESS.md §2.5 "
                               f"exception: the construction labor "
                               f"is part of the relief build; VG-55: "
                               f"the labor is not required to build, "
                               f"the toggle is retained so the relief "
                               f"flow is unchanged)"),
                    "action": "labor_toggle",
                    "kwargs": {"unit": neediest.get("id"),
                               "labor": construction_labor, "on": True},
                    "goal_key": (f"labor:{construction_labor}:"
                                 f"{neediest.get('id')}")}
        return {
            "priority": 4, "domain": "needs",
            "decision": "build a craftsdwarf's workshop "
                        "(craft relief)",
            "reason": (f"a citizen's CraftObject need is deeply "
                       f"unmet (focus {focus}) and no craftsdwarf's "
                       f"workshop exists — {material} {amount}u "
                       f"on hand"),
            "action": "build_workshop",
            "kwargs": {"kind": "craftsdwarf", "pos": list(sites[0])},
            "goal_key": "needs:craft:workshop"}
    if craft_material is None:
        # No craft material that may be burned (stone and wood
        # at/below their reserve floors): no toggle, no queue —
        # the dig/felling rules refill past the floors first.
        return None
    # Audit #12: the relief labor belongs to the NEEDIEST dwarf,
    # not to whoever already holds it — and it must be the labor
    # for the material the queue step will pick (craft_labor
    # above). The need is per-dwarf and only the maker is
    # relieved: live on S2, Cog made every craft (his focus
    # ~+350) while Udib's fell -69585 -> -130735, because the old
    # gate only toggled when NOBODY held STONE_CRAFT — with an
    # incumbent holder the neediest dwarf stayed permanently
    # ineligible, the rule re-queued a craft per completion
    # forever, and the loop detector fired; the first fix still
    # toggled only STONE_CRAFT while the queue picked wood, so
    # the needy dwarf stayed ineligible for the crafts actually
    # queued. If the neediest dwarf himself lacks the matched
    # labor, enable it on him first — even when an incumbent
    # holds it — so he is eligible to claim the queued craft.
    # When the neediest already holds it the queue step below
    # fires instead. A citizen without a labors list fails closed
    # (unknown labors are never read as "lacks it", like
    # _neediest_without_labor), and one without a usable id never
    # gets a toggle — a labor_toggle with unit=None would fail at
    # execution and spam the failure memory, so the rule falls
    # through to the queue step instead.
    if isinstance(worst, dict):
        worst_labors = worst.get("labors")
        worst_id = worst.get("id")
        if (_is_int(worst_id) and isinstance(worst_labors, list)
                and craft_labor not in worst_labors):
            # 2026-12-05 (live S2 decisions 1713-1726): the
            # neediest dwarf can be insane — Udib Kinrigòth,
            # Melancholy, id 13521 — and act_labor.lua resolves
            # a toggle against dfhack.units.isCitizen(u), which
            # is sane-only, so the toggle failed "no such
            # citizen" while the citizen list (isCitizen(u,
            # true)) still names him. An insane dwarf takes no
            # orders and can never claim the craft, so the
            # toggle goes to the neediest sane dwarf lacking
            # the labor instead — the toggle still lands, on a
            # dwarf who can make the next craft. When nobody
            # sane qualifies, fall through to the queue step
            # below (the incumbent makes the craft); never emit
            # a toggle the game will refuse.
            target = worst
            target_focus = focus
            # VG-49: the neediest dwarf at breaking point
            # takes no work jobs; while an able dwarf lacking
            # the labor exists, the toggle goes to him (he can
            # claim the craft and satisfy his own need)
            # instead of the breaking dwarf. Sole-citizen: no
            # able candidate, the toggle stays on him (the
            # LP-26 relief exception).
            candidate = _neediest_without_labor(
                citizens, CRAFT_NEED, craft_labor)
            if _is_insane(worst) or (
                    _stress_category(worst) == 0
                    and candidate is not None
                    and _stress_category(candidate) >= 1):
                target = candidate
                if (target is None
                        or not _is_int(target.get("id"))):
                    target = None
                else:
                    target_focus, _ = worst_need_focus(
                        [target], CRAFT_NEED)
            if target is not None:
                target_id = target.get("id")
                name = target.get("name") or f"#{target_id}"
                redirect = ""
                if target is not worst:
                    worst_name = (worst.get("name")
                                  or f"#{worst_id}")
                    if _is_insane(worst):
                        worst_state = (worst.get("mood_name")
                                       or "insane")
                        worst_why = "takes no orders"
                    else:
                        worst_state = "at breaking point"
                        worst_why = "takes no work jobs (VG-49)"
                    redirect = (f" (the neediest dwarf, "
                                f"{worst_name}, is {worst_state} "
                                f"and {worst_why}, so the "
                                f"labor goes to the neediest "
                                f"dwarf who can work)")
                return {
                    "priority": 4, "domain": "needs",
                    "decision": f"enable {craft_labor} on {name} "
                                "(craft relief)",
                    "reason": (f"{name}'s CraftObject need is "
                               f"deeply unmet (focus "
                               f"{target_focus}) and {name} lacks "
                               f"{craft_labor} — relief labor "
                               f"(STRESS.md §2.5 exception: the "
                               f"labor IS the relief){redirect}"),
                    "action": "labor_toggle",
                    "kwargs": {"unit": target_id,
                               "labor": craft_labor, "on": True},
                    "goal_key": f"labor:{craft_labor}:{target_id}"}
    # VG-49 holder case: the neediest dwarf holds the craft
    # labor but is at breaking point (or insane) and will not
    # claim, and no able holder exists — queueing now sits
    # handless while an able deep-need dwarf lacks the labor.
    # Toggle him first; the queue fires next tick.
    if not _has_labor(citizens, craft_labor):
        candidate = _neediest_without_labor(
            citizens, CRAFT_NEED, craft_labor)
        if (candidate is not None
                and _stress_category(candidate) >= 1
                and _is_int(candidate.get("id"))):
            cand_focus, _ = worst_need_focus(
                [candidate], CRAFT_NEED)
            name = candidate.get("name") or f"#{candidate['id']}"
            return {
                "priority": 4, "domain": "needs",
                "decision": f"enable {craft_labor} on {name} "
                            "(craft relief)",
                "reason": (f"{name}'s CraftObject need is "
                           f"deeply unmet (focus {cand_focus}) "
                           f"and no able dwarf holds "
                           f"{craft_labor} — the only holder "
                           f"takes no work jobs (VG-49), so "
                           f"enabling it on {name} puts the "
                           f"queued craft in able hands"),
                "action": "labor_toggle",
                "kwargs": {"unit": candidate.get("id"),
                           "labor": craft_labor, "on": True},
                "goal_key": f"labor:{craft_labor}:"
                            f"{candidate.get('id')}"}
    if _queued_jobs(summary, "MakeCrafts") > 0:
        return None
    # LP-26 stress fix: a craft is stone OR wood (materials
    # .JOB_MATERIAL_ALTERNATIVES) — the queue fires on either,
    # so the bare-job claimability check can run on wood while
    # stone is 0. The fail-fast agrees (same table). The reason
    # names the material on hand: the bare job carries none,
    # so which one the dwarf takes is the live question.
    if craft_material is None:
        return None
    _craft_material = craft_material
    _craft_amount = (stone if _craft_material == "stone"
                     else wood)
    # VG-34: do not queue a craft on a workshop still under
    # construction (construction_stage exactly 0 — the
    # ConstructBuilding job is still pending). The job would sit
    # unworked, and its queued presence would then silence this
    # rule while the workshop is still unbuilt. A missing or
    # non-int stage reads as built (the old behaviour): the
    # stage read is best-effort in buildings.lua.
    stage = workshop.get("construction_stage")
    if _is_int(stage) and stage == 0:
        return None
    return {
        "priority": 4, "domain": "needs",
        "decision": f"make a {_craft_material} craft "
                    "(craft relief)",
        "reason": (f"a citizen's CraftObject need is deeply "
                   f"unmet (focus {focus}); craftsdwarf's "
                   f"#{workshop.get('id')} idle, no craft queued — "
                   f"{_craft_material} {_craft_amount}u on hand"),
        "action": "queue_job",
        "kwargs": {"building_id": workshop.get("id"),
                   "job": CRAFT_JOB, "count": 1},
        "goal_key": "needs:craft"}


#: Workshop subtype for the kitchen, as buildings.lua emits it.
KITCHEN_WORKSHOP_SUBTYPE = "Kitchen"

#: Goal key for the relief kitchen build (distinct from the
#: production rule's "production:kitchen" — separate backoff
#: identities for the same building; the production rule skips
#: while the meal need is deeply unmet, so the two never order
#: two kitchens on one tick). The construction-labor toggle
#: that precedes it uses the "labor:<LABOR>:<id>" goal key,
#: same as the craft rule's build toggle.
KITCHEN_BUILD_GOAL_KEY = "needs:meal:kitchen"


def _known_count(summary: dict[str, Any], key: str) -> Optional[int]:
    """A non-negative int summary count, or None when the key
    is absent / malformed (an old collect, a corrupt value).
    Unknown is never read as zero: the value gate below only
    acts on what the collect actually measured."""
    value = summary.get(key)
    if _is_int(value) and value >= 0:
        return value
    return None


def meal_value_gate(summary: Any) -> Optional[dict[str, Any]]:
    """The EatGoodMeal value verdict for one summary, or None
    when the collect carries no value read (old snapshot: the
    relief route keeps its pre-gate behaviour rather than
    guessing cheap or valuable).

    Returns ``{"state": ..., "good_meal_units": int,
    "valuable_stacks": int, "best_predicted": int|None,
    "unknown_stacks": int}`` where state is:

    * ``"good_meal_in_stock"`` — a >20☼/unit meal already
      exists; eating it satisfies the need, ordering another
      relief meal on top is the re-order loop this gate ends.
    * ``"valuable"`` — no good meal yet, but at least one
      cookable stack's superior-quality predicted meal value
      (stocks.lua) crosses 20☼/unit: relief cooking can
      plausibly satisfy, capped to those stacks.
    * ``"unsatisfiable"`` — measured stock, and nothing can
      plausibly cross: every cookable stack's prediction is
      <= 20 (crossing would need an exceptional-or-better
      quality roll, or a preferred ingredient the collect does
      not read), or every value read failed. The relief route
      stays silent instead of re-ordering cheap meals that
      cannot satisfy; survival cooking for food is a different
      route and is not gated here.

    Malformed input never raises: a non-dict summary, or any
    of the three gate counts absent/malformed, reads as no
    value read (None). ``best_predicted`` is advisory (the
    honest reason line) and may be None on its own.
    """
    if not isinstance(summary, dict):
        return None
    good = _known_count(summary, "good_meal_units")
    valuable = _known_count(summary, "valuable_cookable_stacks")
    unknown = _known_count(
        summary, "cookable_value_unknown_stacks")
    if good is None or valuable is None or unknown is None:
        return None
    if good > 0:
        state = "good_meal_in_stock"
    elif valuable > 0:
        state = "valuable"
    else:
        state = "unsatisfiable"
    return {"state": state, "good_meal_units": good,
            "valuable_stacks": valuable,
            "best_predicted": _known_count(
                summary, "best_cookable_meal_value"),
            "unknown_stacks": unknown}


def cook_step(summary: Any, workshop_sites: Any = None,
              manager: Any = None) -> Optional[dict[str, Any]]:
    """The single next cooked-meal relief step, or None.

    One step at a time: build the kitchen (LP-26 stress fix —
    the relief route owns the build while the EatGoodMeal need
    is deeply unmet, either material, with the construction
    labor toggled first; the production rule owns it otherwise
    and skips while the need is deep, so the fort never orders
    two kitchens) -> enable COOK on the neediest dwarf lacking
    it -> order meals through a manager order. ``workshop_sites``
    is the area-derived site list — the build step carries
    sites[0] as a placeholder and the planner re-pins it like
    craft_step's build. A kitchen builds from stone OR wood (DF
    wiki 23a Kitchen: Block/Stone/Wood; the still precedent) —
    with stone 0 and wood on hand the wood build is the route;
    the wood build itself is UNVERIFIED live for the kitchen
    specifically. The build step gates on the buildings section
    being present (``has_buildings`` False waits, the VG-34 rule
    — a failed collect reads as "no kitchen" and would order a
    second placement while one is pending). The order step gates
    on cookable food stacks >= 1 (live 2026-12-04: a manager-order
    meal consumes one cookable food stack — food_stacks counts
    prepared meals too, so it would over-order on a fort sitting
    on meals) and on no PrepareMeal already queued or ordered.
    ``manager`` is the noble read
    (True/False/None, as in planner.decide): the order is held
    when it is False — with no manager appointed the order
    would sit unvalidated, and the planner appoints one on the
    same tick. Goal key "food:cook" is shared with the survival
    cook rules — a failed relief cook backs off the survival
    cook too, correctly: same action, same building, same cause.

    Value gate (2026-12-14, proof/mood-meal-siege): the whole
    route — build, toggle, order — is silent when the collect's
    value read (meal_value_gate) says a good meal already
    exists to eat, or no cookable stack can plausibly become
    one. Before the gate, relief cooking on cheap ingredients
    re-ordered indefinitely: each order was real food, none of
    it satisfied EatGoodMeal. When valuable stacks exist the
    order amount is capped to them, so the route selects for
    high-value ingredients as far as a manager order can (the
    order itself names no ingredient — the cook picks the
    stack, so a cheap stack may still be consumed first; the
    route then re-orders while valuable stacks remain and
    stops the tick a good meal exists). No value read (old
    collect) keeps the pre-gate behaviour.
    """
    if not isinstance(summary, dict):
        return None
    citizens = summary.get("citizen_list")
    focus, _ = worst_need_focus(citizens, MEAL_NEED)
    if focus is None or focus > NEED_FOCUS_DEEP:
        return None
    gate = meal_value_gate(summary)
    if gate is not None and gate["state"] != "valuable":
        return None
    stone = _count(summary.get("stone"))
    wood = _count(summary.get("wood"))
    kitchen = _workshop(summary, KITCHEN_WORKSHOP_SUBTYPE)
    if kitchen is None:
        # The relief route owns the kitchen build while the
        # need is deeply unmet (the production rule skips this
        # case — see planner rule 4). Stone first, like the
        # catalog; wood when stone is 0.
        if summary.get("has_buildings") is False:
            return None
        if stone < 1 and wood < 1:
            return None
        sites = workshop_sites if isinstance(workshop_sites, list) \
            else []
        if not sites:
            return None
        material, amount = ("stone", stone) if stone >= 1 \
            else ("wood", wood)
        construction_labor = CONSTRUCTION_LABOR_BY_MATERIAL.get(
            material)
        if construction_labor is not None and not _has_labor(
                citizens, construction_labor):
            # VG-33, same shape as craft_step, retained under
            # VG-55: the labor toggle is the build step for
            # this tick (STRESS.md §2.5 exception: the
            # construction labor is part of the relief build).
            # It is NOT required to build — no labor gates
            # ConstructBuilding uptake — it is kept as a
            # sequencing step so the live-proved relief flow
            # is not rewired.
            neediest = _neediest_without_labor(
                citizens, MEAL_NEED, construction_labor)
            if neediest is None and not _breaking_holder(
                    citizens, construction_labor):
                return None
            if neediest is not None:
                name = neediest.get("name") or f"#{neediest.get('id')}"
                return {
                    "priority": 4, "domain": "needs",
                    "decision": f"enable {construction_labor} on "
                                f"{name} (meal relief — kitchen build)",
                    "reason": (f"{name}'s EatGoodMeal need is deeply "
                               f"unmet (focus {focus}) and nobody "
                               f"holds {construction_labor} — enable "
                               f"it first (STRESS.md §2.5 "
                               f"exception: the construction labor "
                               f"is part of the relief build; VG-55: "
                               f"the labor is not required to build, "
                               f"the toggle is retained so the relief "
                               f"flow is unchanged)"),
                    "action": "labor_toggle",
                    "kwargs": {"unit": neediest.get("id"),
                               "labor": construction_labor, "on": True},
                    "goal_key": (f"labor:{construction_labor}:"
                                 f"{neediest.get('id')}")}
        return {
            "priority": 4, "domain": "needs",
            "decision": "build a kitchen (meal relief)",
            "reason": (f"a citizen's EatGoodMeal need is deeply "
                       f"unmet (focus {focus}) and no kitchen "
                       f"exists — {material} {amount}u on hand"),
            "action": "build_workshop",
            "kwargs": {"kind": "kitchen", "pos": list(sites[0])},
            "goal_key": KITCHEN_BUILD_GOAL_KEY}
    if not _has_labor(citizens, COOK_LABOR):
        neediest = _neediest_without_labor(
            citizens, MEAL_NEED, COOK_LABOR)
        if neediest is None and not _breaking_holder(
                citizens, COOK_LABOR):
            return None
        if neediest is not None:
            name = neediest.get("name") or f"#{neediest.get('id')}"
            return {
                "priority": 4, "domain": "needs",
                "decision": f"enable {COOK_LABOR} on {name} "
                            "(meal relief)",
                "reason": (f"{name}'s EatGoodMeal need is deeply "
                           f"unmet (focus {focus}) and nobody holds "
                           f"{COOK_LABOR} — relief labor (STRESS.md "
                           f"§2.5 exception: the labor IS the relief)"),
                "action": "labor_toggle",
                "kwargs": {"unit": neediest.get("id"),
                           "labor": COOK_LABOR, "on": True},
                "goal_key": f"labor:{COOK_LABOR}:{neediest.get('id')}"}
    if _queued_jobs(summary, "PrepareMeal") > 0 \
            or _pending_manager_order_amount(summary, "PrepareMeal") \
            > 0:
        return None
    # Cookable is cookable food stacks, not food_stacks (meals count
    # in food_stacks — see _cook_affordable). A summary predating
    # the key falls back to food_stacks, the old number.
    raw = summary.get("cookable_stacks")
    if not isinstance(raw, int) or isinstance(raw, bool):
        raw = summary.get("raw_food_stacks")
    stacks = (_count(raw) if isinstance(raw, int)
              and not isinstance(raw, bool)
              else _count(summary.get("food_stacks")))
    if stacks < 1:
        return None
    if manager is False:
        # Held: with no manager appointed the order would sit
        # unvalidated. The planner appoints one (rule 3) on the
        # same tick; the relief step fires once it exists.
        return None
    # Value-gated amount: with a value read, order no more
    # meals than valuable stacks on hand — ordering past them
    # can only cook cheap meals that cannot satisfy the need.
    # Without a value read, the pre-gate cap (2, stacks) stands.
    if gate is not None:
        amount = min(2, stacks, gate["valuable_stacks"])
        best = gate["best_predicted"]
        best_txt = (f", best predicted meal value {best}☼/unit"
                    if best is not None else "")
        value_txt = (f"; {gate['valuable_stacks']} valuable "
                     f"cookable stack(s) can cross the "
                     f">{GOOD_MEAL_UNIT_VALUE}☼/unit good-meal "
                     f"gate{best_txt} — a meal over the gate "
                     f"satisfies the need when eaten")
    else:
        amount = min(2, stacks)
        value_txt = (" — a cooked meal satisfies the need "
                     "when eaten")
    if amount < 1:
        return None
    return {
        "priority": 4, "domain": "needs",
        "decision": "cook a meal (meal relief)",
        "reason": (f"a citizen's EatGoodMeal need is deeply "
                   f"unmet (focus {focus}); kitchen "
                   f"#{kitchen.get('id')} idle, no meal queued, "
                   f"{stacks} cookable food stacks{value_txt}"),
        "action": "manager_order_create",
        "kwargs": {"job_type": "PrepareMeal",
                   "amount": amount},
        "goal_key": "food:cook"}
