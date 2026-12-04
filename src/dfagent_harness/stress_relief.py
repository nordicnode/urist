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
material (stone for a stone craft; 1 raw food stack for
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

__all__ = [
    "CRAFT_NEED",
    "MEAL_NEED",
    "NEED_FOCUS_DEEP",
    "CRAFT_LABOR",
    "COOK_LABOR",
    "CONSTRUCTION_LABOR_BY_MATERIAL",
    "CRAFT_WORKSHOP_SUBTYPE",
    "KITCHEN_WORKSHOP_SUBTYPE",
    "KITCHEN_BUILD_GOAL_KEY",
    "CRAFT_JOB",
    "worst_need_focus",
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

#: Relief labors (the STRESS.md §2.5 exception — see the module
#: docstring). Fixture unit_labors carries both tokens.
CRAFT_LABOR = "STONE_CRAFT"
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


def worst_need_focus(citizens: Any, need: Any
                     ) -> tuple[Optional[int], Optional[dict[str, Any]]]:
    """Deepest focus for one need across citizens, + its citizen.

    Returns (focus, citizen) for the lowest focus found, or
    (None, None) when no citizen carries the need. Malformed
    input never raises: a non-list citizens, a non-dict citizen,
    a missing/non-list needs list, a non-str need name, or a
    non-int focus is skipped, never counted. A non-str ``need``
    matches nothing.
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


def _neediest_without_labor(citizens: Any, need: str, labor: str
                            ) -> Optional[dict[str, Any]]:
    """The citizen with the deepest focus for ``need`` among
    those lacking ``labor`` (deepest focus first, lowest id
    breaks ties). Citizens without a labors list are skipped
    (fail closed: unknown labors are never read as "lacks it").
    Returns None when nobody qualifies.
    """
    if not isinstance(citizens, (list, tuple)):
        return None
    best: Optional[dict[str, Any]] = None
    best_focus: Optional[int] = None
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        labors = citizen.get("labors")
        if not isinstance(labors, list) or labor in labors:
            continue
        focus, _ = worst_need_focus([citizen], need)
        if focus is None:
            continue
        cid = citizen.get("id")
        if best is None or focus < best_focus or (
                focus == best_focus and _is_int(cid)
                and _is_int(best.get("id"))
                and cid < best["id"]):
            best = citizen
            best_focus = focus
    return best


def _has_labor(citizens: Any, labor: str) -> bool:
    if not isinstance(citizens, (list, tuple)):
        return False
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        labors = citizen.get("labors")
        if isinstance(labors, list) and labor in labors:
            return True
    return False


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
    itself would fire (material + site present) and no citizen
    holds the labor for the material the build will use (stone
    first, like the catalog). VG-55: the toggle is NOT required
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
    """
    if not isinstance(summary, dict):
        return None
    citizens = summary.get("citizen_list")
    focus, _ = worst_need_focus(citizens, CRAFT_NEED)
    if focus is None or focus > NEED_FOCUS_DEEP:
        return None
    stone = _count(summary.get("stone"))
    wood = _count(summary.get("wood"))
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
        if stone < 1 and wood < 1:
            return None
        if not sites:
            return None
        material, amount = ("stone", stone) if stone >= 1 \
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
            if neediest is None:
                return None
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
    if not _has_labor(citizens, CRAFT_LABOR):
        neediest = _neediest_without_labor(
            citizens, CRAFT_NEED, CRAFT_LABOR)
        if neediest is None:
            return None
        name = neediest.get("name") or f"#{neediest.get('id')}"
        return {
            "priority": 4, "domain": "needs",
            "decision": f"enable {CRAFT_LABOR} on {name} "
                        "(craft relief)",
            "reason": (f"{name}'s CraftObject need is deeply "
                       f"unmet (focus {focus}) and nobody holds "
                       f"{CRAFT_LABOR} — relief labor (STRESS.md "
                       f"§2.5 exception: the labor IS the relief)"),
            "action": "labor_toggle",
            "kwargs": {"unit": neediest.get("id"),
                       "labor": CRAFT_LABOR, "on": True},
            "goal_key": f"labor:{CRAFT_LABOR}:{neediest.get('id')}"}
    if _queued_jobs(summary, "MakeCrafts") > 0:
        return None
    # LP-26 stress fix: a craft is stone OR wood (materials
    # .JOB_MATERIAL_ALTERNATIVES) — the queue fires on either,
    # so the bare-job claimability check can run on wood while
    # stone is 0. The fail-fast agrees (same table). The reason
    # names the material on hand: the bare job carries none,
    # so which one the dwarf takes is the live question.
    if stone < 1 and wood < 1:
        return None
    _craft_material, _craft_amount = ("stone", stone) \
        if stone >= 1 else ("wood", wood)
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
    on raw food stacks >= 1 (live 2026-12-04: a manager-order
    meal consumes one raw food stack — food_stacks counts
    prepared meals too, so it would over-order on a fort sitting
    on meals) and on no PrepareMeal already queued or ordered.
    ``manager`` is the noble read
    (True/False/None, as in planner.decide): the order is held
    when it is False — with no manager appointed the order
    would sit unvalidated, and the planner appoints one on the
    same tick. Goal key "food:cook" is shared with the survival
    cook rules — a failed relief cook backs off the survival
    cook too, correctly: same action, same building, same cause.
    """
    if not isinstance(summary, dict):
        return None
    citizens = summary.get("citizen_list")
    focus, _ = worst_need_focus(citizens, MEAL_NEED)
    if focus is None or focus > NEED_FOCUS_DEEP:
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
            if neediest is None:
                return None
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
        if neediest is None:
            return None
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
    # Cookable is raw food stacks, not food_stacks (meals count
    # in food_stacks — see _cook_affordable). A summary predating
    # the key falls back to food_stacks, the old number.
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
    return {
        "priority": 4, "domain": "needs",
        "decision": "cook a meal (meal relief)",
        "reason": (f"a citizen's EatGoodMeal need is deeply "
                   f"unmet (focus {focus}); kitchen "
                   f"#{kitchen.get('id')} idle, no meal queued, "
                   f"{stacks} raw food stacks — a cooked meal "
                   f"satisfies the need when eaten"),
        "action": "manager_order_create",
        "kwargs": {"job_type": "PrepareMeal",
                   "amount": min(2, stacks)},
        "goal_key": "food:cook"}
