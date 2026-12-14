"""Idle hands + breaking-dwarf meeting area: pure logic.

Live grounding (coordinator-verified on S2 Mörulethad,
2026-12-03 ~18:36 PT): 22 of 25 dwarves idle on 334-05-24/25,
21 on 05-26, while the fort stays alive (drink 105, food
80s, citizens 25) — the model keeps the fort alive but does
not develop it. And Fikod Mistêmseng raving at breaking point
since the 9th of Hematite, noted daily in the diary, with
nothing done about him. The model does not see these, or sees
them and has no intervention path — and the evidence says
prose alone does not change its behaviour, so this module is
the surfaced, actionable path for both:

* Mass idleness: a first-class attention item (attention.py)
  carrying the idle count plus the specific jobs/tasks waiting,
  and a planner rule (:func:`idle_hands_step`) that assigns
  idle dwarves to the waiting work — enable the labor for the
  largest waiting job type on the best idle adult, one toggle
  per tick, stress-aware. An idle dwarf does not pick up a job
  he holds no labor for; the toggle is the assignment.
* Breaking dwarf: :func:`breaking_interventions` names the
  dwarf's worst unmet needs with the executable route for
  each — craft / meal relief (the LP-26 rules), a meeting
  area for Socialize (create_zone meeting_area: DF wiki Zone,
  idle dwarves congregate in a meeting area, social skills
  rise, "it makes idle dwarves a little less idle"), labor
  stripping for a breaking dwarf (LP-26/VG-49: a category-0
  dwarf takes no work jobs, so the labors he holds only
  starve queued work of hands and invite claim/cancel
  cycles — toggling them off is instant and needs nothing
  from him), and the honest "no route" for PrayOrMeditate
  (a temple location hand-built in Lua was live-tested
  2026-12-13 and induced no prayer in ~110k ticks; see
  proof/lp26-vg49-relief) and the rest. An insane
  (raving) dwarf takes no orders: the interventions say so
  plainly instead of proposing work he will never do.

Pure functions only — no harness imports beyond the pure
stress / stress_relief modules, no RPC, no live game. The
planner calls :func:`idle_hands_step` / :func:`meeting_area_step`
from decide() (rules 1h/1i) and lifts the returned decision
dict verbatim, the same shape as ``stress_relief.craft_step``.
"""

from __future__ import annotations

from typing import Any, Optional

from .moods import is_insane as _is_insane
from .stress import has_meeting_area, rank_candidates
from .stress_relief import (
    GOOD_MEAL_UNIT_VALUE,
    NEED_FOCUS_DEEP,
    meal_value_gate,
    worst_need_focus,
)

__all__ = [
    "JOB_LABORS",
    "PERSONAL_JOB_TYPES",
    "IDLE_MIN_ADULTS",
    "IDLE_MIN_FRACTION",
    "SOCIALIZE_NEED",
    "PRAY_NEED",
    "mass_idleness",
    "waiting_work",
    "describe_mass_idleness",
    "idle_hands_step",
    "meeting_area_step",
    "labor_strip_step",
    "breaking_interventions",
]

#: Queued job type -> the labor that works it. Tokens are the
#: df.unit_labor names, verified against
#: tests/fixtures/runtime-enums-0.47.05-r8.json (and the
#: planner's own uses: HERBALIST/PLANT/BREWER/COOK in rules
#: 1b, MINE in 1c, STONE_CRAFT in stress_relief). Brew jobs
#: are CustomReaction — they map to BREWER only when their pos
#: falls inside a Still rect (see waiting_work); a
#: CustomReaction anywhere else (e.g. a soap reaction at a
#: Soap Maker's) is not a brew and maps to nothing here.
#: ConstructBuilding has no single labor: its labor depends on
#: the building it constructs (clothier -> CLOTHESMAKER, forge
#: -> a forge labor, craftsdwarf's -> none proven — see
#: actions.WORKSHOP_CONSTRUCTION_LABORS), so no one token fits
#: this map and it never appears.
JOB_LABORS: dict[str, str] = {
    "GatherPlants": "HERBALIST",
    "PlantSeeds": "PLANT",
    "Dig": "MINE",
    "PrepareMeal": "COOK",
    "MakeCrafts": "STONE_CRAFT",
    "Fish": "FISH",
    "Hunt": "HUNT",
}

#: Job types that are a dwarf looking after himself, not work
#: waiting for hands: sleeping, eating, drinking, resting.
#: Everything else in the jobs list is work somebody could do.
PERSONAL_JOB_TYPES = frozenset(
    {"Sleep", "Eat", "Drink", "Drink2", "Rest"})

#: Mass idleness fires when this many workable adults are idle
#: AND they are at least this fraction of the workable adults.
#: S2 live: 22 of 25 idle — fires. A 7-dwarf embark with 3
#: idle does not (below the count); a fort where half the
#: adults work does not (below the fraction). Children and
#: babies are never counted (always idle, cannot work) and
#: neither are breaking (category 0) or insane dwarves
#: (cannot be given work) — the count is hands that COULD
#: work, not warm bodies.
IDLE_MIN_ADULTS = 5
IDLE_MIN_FRACTION = 0.5

#: Needs the breaking-dwarf interventions name. CraftObject /
#: EatGoodMeal live in stress_relief (CRAFT_NEED / MEAL_NEED);
#: Socialize relief (meeting area) lives here with its name;
#: PrayOrMeditate has no working route (temple hand-build
#: live-refuted 2026-12-13) — its name lives here for the
#: honest intervention line.
SOCIALIZE_NEED = "Socialize"
PRAY_NEED = "PrayOrMeditate"

#: The HERBALIST want scales with the queued GatherPlants
#: backlog, the LP-26 Run B lesson (planner rule 1b): a
#: box-deep backlog means more hands, not more designations.
#: The other wants match the planner's (MINE 2 like 1c,
#: COOK 1 like 1b, the rest 1).
_HERBALIST_BACKLOG = 15
_HERBALIST_WANT_BACKLOG = 4
_LABOR_WANTS: dict[str, int] = {
    "HERBALIST": 2,
    "PLANT": 2,
    "MINE": 2,
    "BREWER": 1,
    "COOK": 1,
    "STONE_CRAFT": 1,
    "FISH": 1,
    "HUNT": 1,
}

#: Professions that cannot hold labors (planner
#: _NONWORKING_PROFESSIONS, same pair).
_NONWORKING_PROFESSIONS = ("Dwarven Child", "Dwarven Baby")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _count(value: Any) -> int:
    return value if _is_int(value) else 0


def _stress_category(citizen: dict[str, Any]) -> int:
    """The citizen's stress category, or 0 (breaking) when it
    cannot be read — the stress.classify fail-closed rule, in
    the tolerant form: a missing/non-dict stress dict or a
    non-int/out-of-range category reads as breaking, never as
    calm, and never raises (this module degrades, it does not
    fail loud)."""
    stress = citizen.get("stress")
    if not isinstance(stress, dict):
        return 0
    category = stress.get("category")
    if not _is_int(category) or category not in range(7):
        return 0
    return category


def _is_workable(citizen: Any) -> bool:
    """An adult, sane citizen who is not at breaking point —
    a dwarf who could be given work. Children and babies
    cannot hold labors, the insane take no orders, and
    category 0 is excluded from labor candidacy (STRESS.md
    §2.1) — counting any of them as idle hands would propose
    assignments the game will never take."""
    if not isinstance(citizen, dict):
        return False
    if citizen.get("profession") in _NONWORKING_PROFESSIONS:
        return False
    if _is_insane(citizen):
        return False
    return _stress_category(citizen) != 0


def mass_idleness(citizens: Any) -> Optional[dict[str, int]]:
    """{"idle", "adults"} when mass idleness holds, else None.

    ``idle`` is workable adults with the idle flag;
    ``adults`` is all workable adults. Fires at >= 5 idle
    AND idle >= half the workable adults. Malformed input
    never raises: a non-list citizens, a non-dict citizen, or
    a missing idle flag reads as no idle hands, never a
    count."""
    if not isinstance(citizens, (list, tuple)):
        return None
    adults = [c for c in citizens if _is_workable(c)]
    idle = [c for c in adults if c.get("idle")]
    if len(idle) < IDLE_MIN_ADULTS:
        return None
    if len(idle) * 2 < len(adults):
        return None
    return {"idle": len(idle), "adults": len(adults)}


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


def _workshops(summary: dict[str, Any], subtype: str
               ) -> list[dict[str, Any]]:
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return []
    return [b for b in buildings
            if isinstance(b, dict)
            and b.get("type") == "Workshop"
            and b.get("subtype") == subtype]


def _jobs_at(summary: dict[str, Any], building: dict[str, Any],
             job_type: str) -> int:
    """Jobs of ``job_type`` whose pos falls inside the
    building's rect — the planner._queued_at rule (x1..x2,
    y1..y2, z), restated here so this module stays free of
    the planner import. A malformed rect or pos matches
    nothing, never raises."""
    x1 = building.get("x1")
    y1 = building.get("y1")
    x2 = building.get("x2")
    y2 = building.get("y2")
    z = building.get("z")
    if any(not _is_int(v) for v in (x1, y1, x2, y2, z)):
        return 0
    count = 0
    for job in summary.get("jobs") or []:
        if not isinstance(job, dict):
            continue
        if job.get("type") != job_type:
            continue
        pos = job.get("pos")
        if not isinstance(pos, list) or len(pos) != 3:
            continue
        if any(not _is_int(v) for v in pos):
            continue
        if x1 <= pos[0] <= x2 and y1 <= pos[1] <= y2 \
                and pos[2] == z:
            count += 1
    return count


def _is_built(building: dict[str, Any]) -> bool:
    """Built means construction_stage >= 2 (assembler
    ._building_state, same bar). A missing/non-int stage
    reads as not built, never a guess."""
    stage = building.get("construction_stage")
    return _is_int(stage) and stage >= 2


def waiting_work(summary: Any) -> dict[str, Any]:
    """The work actually waiting, from the planner-summary
    shape (jobs, buildings, stocks). Returns {"queued":
    {job_type: count} for non-personal queued jobs,
    "brew_at_still": brews queued at Still rects,
    "barrel_jobs": MAKE WOODEN BARREL jobs queued,
    "idle_workshops": [{id, subtype}] built with nothing
    queued at them, "fallow_plots": fallow FarmPlot count,
    "brewable_stacks": int|None, "food_stacks": int}.
    Malformed input reads as no waiting work, never a raise
    and never an invented job."""
    out: dict[str, Any] = {
        "queued": {}, "brew_at_still": 0, "barrel_jobs": 0,
        "idle_workshops": [],
        "fallow_plots": 0, "brewable_stacks": None,
        "food_stacks": 0,
    }
    if not isinstance(summary, dict):
        return out
    jobs = summary.get("jobs")
    if isinstance(jobs, list):
        for job in jobs:
            if not isinstance(job, dict):
                continue
            jtype = job.get("type")
            if not isinstance(jtype, str) or not jtype:
                continue
            if jtype in PERSONAL_JOB_TYPES:
                continue
            queued = out["queued"]
            queued[jtype] = queued.get(jtype, 0) + 1
            # Barrel refill (RR3-11): a MakeBarrel queue is
            # CustomReaction like a brew, but its reaction
            # names the labor — CARPENTER. Without this the
            # idle-hands rule never staffed the barrel queue
            # (one holder, 5 queued, 9 jobless on scratch).
            if job.get("reaction") == "MAKE WOODEN BARREL" \
                    or jtype == "MakeBarrel":
                out["barrel_jobs"] += 1
    stills = _workshops(summary, "Still")
    for still in stills:
        out["brew_at_still"] += _jobs_at(
            summary, still, "CustomReaction")
    buildings = summary.get("buildings")
    if isinstance(buildings, list):
        for b in buildings:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "Workshop" and _is_built(b):
                queued_here = 0
                for job in (jobs if isinstance(jobs, list)
                            else []):
                    if not isinstance(job, dict):
                        continue
                    pos = job.get("pos")
                    if not isinstance(pos, list) \
                            or len(pos) != 3:
                        continue
                    if any(not _is_int(v) for v in pos):
                        continue
                    x1, y1, x2, y2, z = (b.get("x1"), b.get("y1"),
                                         b.get("x2"), b.get("y2"),
                                         b.get("z"))
                    if any(not _is_int(v)
                           for v in (x1, y1, x2, y2, z)):
                        continue
                    if x1 <= pos[0] <= x2 and y1 <= pos[1] <= y2 \
                            and pos[2] == z:
                        queued_here += 1
                if queued_here == 0:
                    out["idle_workshops"].append({
                        "id": b.get("id"),
                        "subtype": b.get("subtype")})
            elif b.get("type") == "FarmPlot":
                crop = b.get("crop")
                if not (isinstance(crop, str) and crop):
                    out["fallow_plots"] += 1
    stacks = summary.get("brewable_stacks")
    out["brewable_stacks"] = stacks if _is_int(stacks) else None
    out["food_stacks"] = _count(summary.get("food_stacks"))
    return out


def _holders(citizens: Any, labor: str) -> int:
    """Able citizens holding ``labor``: sane and not at
    breaking point. An insane holder does not count (LP-21:
    mood 5/6/7 — he takes no orders, so a want reading met
    on him alone leaves queued work with no hands:
    ``idle_hands_step`` stays silent; and the craft/meal
    gates read a holder exists when none sane does, so they
    send the breaking dwarf to queue work nobody can do
    instead of naming the missing labor). A category-0
    holder does not count either (VG-49: he takes no work
    jobs at all — Logem held BREWER/HERBALIST/PLANT for 68k+
    ticks and claimed nothing, so counting him starves the
    same queued work). Category 1 still counts: a highly
    stressed dwarf works. Unreadable stress reads category
    0 (fail-closed, _stress_category) and does not count.
    Malformed input never raises."""
    if not isinstance(citizens, (list, tuple)):
        return 0
    return sum(1 for c in citizens
               if isinstance(c, dict)
               and not _is_insane(c)
               and _stress_category(c) != 0
               and isinstance(c.get("labors"), list)
               and labor in c["labors"])


def _want(labor: str, queued: int) -> int:
    """Hands wanted for a labor: HERBALIST scales with the
    queued GatherPlants backlog (LP-26 Run B, planner 1b —
    want 4 at 15+ queued, else 2); CARPENTER wants 2 once
    3+ barrel jobs queue (RR3-11: refill parallelizes across
    workshops only with a holder per bench); the rest are
    fixed."""
    if labor == "HERBALIST" and queued >= _HERBALIST_BACKLOG:
        return _HERBALIST_WANT_BACKLOG
    if labor == "CARPENTER" and queued >= 3:
        return 2
    return _LABOR_WANTS.get(labor, 1)


def idle_hands_step(summary: Any) -> Optional[dict[str, Any]]:
    """The single next idle-hands step, or None.

    Fires only under mass idleness (:func:`mass_idleness`):
    the largest waiting job type whose labor is short of its
    want gets one toggle on the best idle workable adult
    (stress-aware ranking — category 0 excluded, band first,
    then idle-first; rank_candidates can empty the list).
    Brews count through the Still rects (CustomReaction at a
    Still is a brew; elsewhere it is not). One toggle per
    tick; the goal key carries the unit id so a failed toggle
    backs off only that dwarf. This rule assigns dwarves to
    work that is ALREADY queued — it never queues new work:
    queueing is the model's job (attention + opportunities
    name what to queue) and the survival rules' job when
    drink/food run low. A tick with no waiting work, no
    shortfall, or no idle candidate stays silent.
    """
    if not isinstance(summary, dict):
        return None
    citizens = summary.get("citizen_list")
    idle_info = mass_idleness(citizens)
    if idle_info is None:
        return None
    if not isinstance(citizens, (list, tuple)):
        return None
    work = waiting_work(summary)
    # (waiting count, labor) pairs, largest first; the labor
    # name breaks ties so the choice is deterministic.
    pairs: list[tuple[int, str]] = []
    for jtype, count in work["queued"].items():
        labor = JOB_LABORS.get(jtype)
        if labor is not None:
            pairs.append((count, labor))
    if work["brew_at_still"] > 0:
        pairs.append((work["brew_at_still"], "BREWER"))
    if work.get("barrel_jobs", 0) > 0:
        pairs.append((work["barrel_jobs"], "CARPENTER"))
    pairs.sort(key=lambda p: (-p[0], p[1]))
    # The candidate pool is the workable idle adults, ranked
    # stress-aware. A malformed citizen (classify() rejects)
    # degrades to no step, never a raise out of decide().
    idle_pool = [c for c in citizens
                 if isinstance(c, dict) and c.get("idle")
                 and _is_workable(c)]
    if not idle_pool:
        return None
    try:
        ranked = rank_candidates(idle_pool)
    except TypeError:
        return None
    if not ranked:
        return None
    for count, labor in pairs:
        holders = _holders(citizens, labor)
        want = _want(labor, count)
        if holders >= want:
            continue
        chosen = ranked[0]
        # The chosen dwarf must lack the labor — the pool is
        # idle adults, not labor-filtered, so re-check: a
        # dwarf already holding it cannot be toggled on.
        # (ranked[0] may hold this labor while a later
        # candidate lacks it; take the first ranked dwarf
        # lacking it.)
        chosen = next(
            (c for c in ranked
             if isinstance(c.get("labors"), list)
             and labor not in c["labors"]),
            None)
        if chosen is None:
            continue
        name = chosen.get("name") or f"#{chosen.get('id')}"
        return {
            "priority": 2, "domain": "needs",
            "decision": f"enable {labor} on {name} "
                        "(idle hands)",
            "reason": (f"{idle_info['idle']} of "
                       f"{idle_info['adults']} adult dwarves are "
                       f"idle and {count} {labor} job(s) are "
                       f"waiting with only {holders} holder(s) "
                       f"(want {want}) — {name} lacks it, so "
                       f"enabling the labor puts an idle dwarf "
                       f"on real work"),
            "action": "labor_toggle",
            "kwargs": {"unit": chosen.get("id"),
                       "labor": labor, "on": True},
            "goal_key": f"idle:labor:{labor}:{chosen.get('id')}"}
    return None


def describe_mass_idleness(summary: Any) -> Optional[str]:
    """The mass-idleness attention text, or None when it does
    not hold. Carries the idle count AND the specific work
    waiting — queued jobs by type, brews at stills, idle
    workshops with what they could run, fallow plots — and
    the honest case when nothing is waiting (no queued work:
    the fort needs new work designated before idle dwarves
    have anything to do). Every number comes from the same
    summary the snapshot's own sections print."""
    if not isinstance(summary, dict):
        return None
    idle_info = mass_idleness(summary.get("citizen_list"))
    if idle_info is None:
        return None
    work = waiting_work(summary)
    parts: list[str] = []
    queued = work["queued"]
    for jtype in sorted(queued, key=lambda t: (-queued[t], t))[:3]:
        parts.append(f"{queued[jtype]} {jtype} job(s) queued")
    if work["brew_at_still"] > 0:
        parts.append(
            f"{work['brew_at_still']} brew(s) queued at stills")
    for w in work["idle_workshops"][:2]:
        subtype = w.get("subtype") or "workshop"
        bid = w.get("id")
        label = (f"{subtype} #{bid}" if _is_int(bid)
                 else str(subtype))
        parts.append(f"{label} idle with nothing queued")
    if work["fallow_plots"] > 0:
        parts.append(f"{work['fallow_plots']} farm plot(s) "
                     "fallow")
    if not parts:
        waiting = ("no work is queued and no workshop stands "
                   "idle — the fort needs new work designated "
                   "(gather, dig, build) before idle dwarves "
                   "have anything to do")
    else:
        waiting = "work waiting: " + "; ".join(parts)
    return (f"MASS IDLENESS: {idle_info['idle']} of "
            f"{idle_info['adults']} adult dwarves are idle; "
            f"{waiting}. Idle dwarves do not pick up jobs they "
            f"hold no labor for — enable the missing labor on "
            f"an idle dwarf (labor_toggle) or queue the work "
            f"(queue_job / designate_gather).")


def meeting_area_step(summary: Any, site: Any
                      ) -> Optional[dict[str, Any]]:
    """The meeting-area step for a breaking dwarf, or None.

    Fires when a sane category-0 OR category-1 dwarf's
    Socialize need is deeply unmet (focus <= NEED_FOCUS_DEEP)
    and no meeting area exists: create a 3x3 meeting_area zone
    at the given verified site (a workshop site origin —
    probe-verified free ground; a zone is abstract, it exists
    at once, no construction job). DF wiki Zone: idle dwarves
    congregate in a meeting area, social skills rise, "it makes
    idle dwarves a little less idle". One decision; once a meeting
    area exists the rule goes silent (has_meeting_area reads
    the zone_kind the buildings collect now emits). An insane
    dwarf never fires this: he will not socialize. ``site``
    is the (x, y, z) the caller picked through
    _first_free_site — None or malformed means no step.

    Category 1 is the early band: S2 live, Fikod Mistêmseng
    was highly stressed (category 1) from the 2nd of Hematite
    and only tipped into raving on the 9th — a week of sane,
    reachable time with a deeply unmet need, while the rule
    fired only at category 0, by when he was already raving.
    The cost of firing a step early is one 3x3 zone, and the
    rule goes silent once one exists, so it can fire at most
    once per fort.
    """
    if not isinstance(summary, dict):
        return None
    if not (isinstance(site, (list, tuple)) and len(site) == 3
            and all(_is_int(v) for v in site)):
        return None
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, (list, tuple)):
        return None
    worst: Optional[int] = None
    worst_category: Optional[int] = None
    worst_citizen: Optional[dict[str, Any]] = None
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if _is_insane(citizen):
            continue
        category = _stress_category(citizen)
        if category not in (0, 1):
            continue
        focus, _ = worst_need_focus([citizen], SOCIALIZE_NEED)
        if focus is None or focus > NEED_FOCUS_DEEP:
            continue
        cid = citizen.get("id")
        if worst is None or focus < worst or (
                focus == worst and _is_int(cid)
                and _is_int(worst_citizen.get("id"))
                and cid < worst_citizen["id"]):
            worst = focus
            worst_category = category
            worst_citizen = citizen
    if worst_citizen is None or worst is None \
            or worst_category is None:
        return None
    if has_meeting_area(summary.get("buildings")):
        return None
    name = worst_citizen.get("name") \
        or f"#{worst_citizen.get('id')}"
    band = ("at breaking point" if worst_category == 0
            else "highly stressed (one step from breaking point)")
    return {
        "priority": 2, "domain": "needs",
        "decision": f"create a meeting area for {name} "
                    "(breaking-dwarf relief)",
        "reason": (f"{name} is {band} and their "
                   f"{SOCIALIZE_NEED} need is deeply unmet "
                   f"(focus {worst}); no meeting area exists — "
                   f"idle dwarves gather and socialize in one, "
                   f"so create a 3x3 meeting area at the "
                   f"verified site"),
        "action": "create_zone",
        "kwargs": {"zone_type": "meeting_area",
                   "pos": list(site), "width": 3, "height": 3},
        "goal_key": "needs:meeting-area"}


def _pray_need(citizen: dict[str, Any]) -> Optional[tuple[int, int]]:
    """(focus, deity_id) of the citizen's PrayOrMeditate need,
    or None. The need is per-deity (live-probed 2026-12-13:
    need.deity_id is the worshipped deity's histfig id, other
    needs carry none) — a need entry without a readable
    deity_id has no dedication target and reads as None,
    never a guessed deity."""
    needs = citizen.get("needs")
    if not isinstance(needs, (list, tuple)):
        return None
    for entry in needs:
        if not isinstance(entry, dict):
            continue
        if entry.get("need") != PRAY_NEED:
            continue
        focus = entry.get("focus")
        deity_id = entry.get("deity_id")
        if _is_int(focus) and _is_int(deity_id) \
                and deity_id >= 0:
            return focus, deity_id
        return None
    return None


#: Labors the relief routes toggle onto a breaking dwarf
#: deliberately (STRESS.md §2.5: STONE_CRAFT/WOOD_CRAFT/COOK
#: for craft/meal, CARPENTER/MASON construction sequencing,
#: MASON/DETAIL slab chain). The strip rule never touches
#: these — stripping them would fight the relief rules tick
#: for tick.
RELIEF_LABORS = frozenset({
    "STONE_CRAFT", "WOOD_CRAFT", "COOK",
    "CARPENTER", "MASON", "DETAIL",
})


def labor_strip_step(summary: Any) -> Optional[dict[str, Any]]:
    """The labor-strip step for a breaking dwarf, or None.

    LP-26/VG-49: a sane category-0 dwarf takes no work jobs
    at all (live: Logem idle and mobile for 68k+ ticks,
    claimed zero work while holding CARPENTER, STONE_CRAFT,
    COOK, HERBALIST, BREWER, PLANT; need jobs still fired).
    Every non-relief labor he holds is therefore pure harm:
    holder counts read the want as met, so idle-hands and
    the labor-want rules stay silent while queued work sits
    handless, and any job he does claim ends in a
    cancellation. Toggling a labor off is instant and needs
    nothing from the dwarf — a lever executable on a
    non-working dwarf, unlike craft/meal/slab relief. One
    toggle per tick (deterministic: lowest citizen id, then
    labor name), priority 2 needs, goal key per unit+labor
    so a failed toggle backs off only that pair. Category 1
    is NOT stripped: a highly stressed dwarf still works,
    and the early-band relief (meeting area, craft, meal)
    is his lever. Relief labors (RELIEF_LABORS) are exempt.
    An insane dwarf is not stripped either: labor_toggle
    resolves sane citizens only, and his labors already
    count as no holder everywhere. Nor is a breaking dwarf
    stripped when no other able adult exists: in a
    sole-citizen fort his labors are the survival route
    (LP-21 gather), and there is nobody for the freed work
    to go to — holder exclusion alone covers the wants.
    """
    if not isinstance(summary, dict):
        return None
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, (list, tuple)):
        return None
    able_other = any(
        isinstance(c, dict) and not _is_insane(c)
        and (_stress_category(c) or 0) >= 1
        and c.get("profession") not in _NONWORKING_PROFESSIONS
        for c in citizens)
    if not able_other:
        return None
    best: Optional[tuple[int, str, dict[str, Any]]] = None
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if _is_insane(citizen):
            continue
        if _stress_category(citizen) != 0:
            continue
        if citizen.get("profession") in _NONWORKING_PROFESSIONS:
            continue
        cid = citizen.get("id")
        labors = citizen.get("labors")
        if not _is_int(cid) or not isinstance(labors, list):
            continue
        for labor in labors:
            if not isinstance(labor, str) or not labor:
                continue
            if labor in RELIEF_LABORS:
                continue
            if best is None or (cid, labor) < (best[0], best[1]):
                best = (cid, labor, citizen)
    if best is None:
        return None
    cid, labor, citizen = best
    name = citizen.get("name") or f"#{cid}"
    return {
        "priority": 2, "domain": "needs",
        "decision": f"strip {labor} from {name} "
                    f"(breaking-dwarf relief)",
        "reason": (f"{name} is at breaking point and takes "
                   f"no work jobs (VG-49), but still holds "
                   f"{labor} — holder counts read the want "
                   f"as met while queued {labor} work sits "
                   f"handless, and any claim ends in a "
                   f"cancellation; toggling it off is instant "
                   f"and needs nothing from him"),
        "action": "labor_toggle",
        "kwargs": {"unit": cid, "labor": labor, "on": False},
        "goal_key": f"needs:labor-strip:{cid}:{labor}"}


def _need_route(summary: dict[str, Any], citizen: dict[str, Any],
                need: str, focus: int) -> str:
    """One plain-words intervention line for one unmet need:
    the route, and whether it can run right now. Craft/meal
    name the LP-26 relief step and its gate (workshop, labor,
    material, queue); Socialize names the meeting area; prayer
    and everything else name the honest absence of a route —
    never an invented one."""
    name = citizen.get("name") or f"#{citizen.get('id')}"
    deep = focus <= NEED_FOCUS_DEEP
    if need == "CraftObject":
        workshop = _workshop(summary, "Craftsdwarfs")
        stone = _count(summary.get("stone"))
        wood = _count(summary.get("wood"))
        if not deep:
            return (f"CraftObject unmet (focus {focus}) but not "
                    f"deeply so — the craft relief fires at "
                    f"focus <= {NEED_FOCUS_DEEP}; no action "
                    f"this tick")
        if workshop is None:
            if stone < 1 and wood < 1:
                return (f"CraftObject deeply unmet (focus "
                        f"{focus}) but no stone or wood is on "
                        f"hand, so no craftsdwarf's workshop "
                        f"can be built and no craft queued")
            material = "stone" if stone >= 1 else "wood"
            return (f"CraftObject deeply unmet (focus {focus}): "
                    f"craft relief — build a craftsdwarf's "
                    f"workshop ({material} on hand), enable "
                    f"STONE_CRAFT on {name}, queue a stone "
                    f"craft")
        bid = workshop.get("id")
        label = (f"craftsdwarf's workshop #{bid}"
                 if _is_int(bid) else "the craftsdwarf's workshop")
        if not _holders(summary.get("citizen_list"),
                        "STONE_CRAFT"):
            return (f"CraftObject deeply unmet (focus {focus}): "
                    f"craft relief — nobody holds STONE_CRAFT, "
                    f"enable it on {name}, then queue a stone "
                    f"craft at {label}")
        if _jobs_at(summary, workshop, "MakeCrafts") > 0:
            return (f"CraftObject deeply unmet (focus {focus}): "
                    f"a craft is already queued at {label} — "
                    f"it is in progress")
        return (f"CraftObject deeply unmet (focus {focus}): "
                f"craft relief — queue a stone craft at "
                f"{label} (idle, no craft queued)")
    if need == "EatGoodMeal":
        kitchen = _workshop(summary, "Kitchen")
        # Cookable is cookable food stacks, not food_stacks (meals
        # count in food_stacks — see _cook_affordable). A summary
        # predating the key falls back to food_stacks.
        raw = summary.get("cookable_stacks")
        if not isinstance(raw, int) or isinstance(raw, bool):
            raw = summary.get("raw_food_stacks")
        stacks = (_count(raw) if isinstance(raw, int)
                  and not isinstance(raw, bool)
                  else _count(summary.get("food_stacks")))
        if not deep:
            return (f"EatGoodMeal unmet (focus {focus}) but not "
                    f"deeply so — the meal relief fires at "
                    f"focus <= {NEED_FOCUS_DEEP}; no action "
                    f"this tick")
        # Value gate (stress_relief.meal_value_gate): say
        # plainly when relief cooking cannot satisfy the need,
        # instead of promising a meal order the planner will
        # not make.
        gate = meal_value_gate(summary)
        if gate is not None \
                and gate["state"] == "good_meal_in_stock":
            return (f"EatGoodMeal deeply unmet (focus {focus}): "
                    f"{gate['good_meal_units']} unit(s) of "
                    f">{GOOD_MEAL_UNIT_VALUE}☼/unit meal already "
                    f"in stock — eating one satisfies the need, "
                    f"so meal relief orders nothing")
        if gate is not None \
                and gate["state"] == "unsatisfiable":
            best = gate["best_predicted"]
            best_txt = (f"best predicted meal value "
                        f"{best}☼/unit" if best is not None
                        else "no readable ingredient value")
            return (f"EatGoodMeal deeply unmet (focus {focus}) "
                    f"but no cookable stack can plausibly make "
                    f"a >{GOOD_MEAL_UNIT_VALUE}☼/unit meal "
                    f"({best_txt}, {stacks} cookable stack(s)) "
                    f"— meal relief does not re-order cheap "
                    f"meals that cannot satisfy it; a valuable "
                    f"ingredient (cheese, large-animal meat) "
                    f"reopens the route")
        if kitchen is None:
            return (f"EatGoodMeal deeply unmet (focus {focus}): "
                    f"meal relief — no kitchen exists, build "
                    f"one, enable COOK on {name}, order a meal")
        bid = kitchen.get("id")
        label = (f"kitchen #{bid}" if _is_int(bid)
                 else "the kitchen")
        if not _holders(summary.get("citizen_list"), "COOK"):
            return (f"EatGoodMeal deeply unmet (focus {focus}): "
                    f"meal relief — nobody holds COOK, enable "
                    f"it on {name}, then order a meal at "
                    f"{label}")
        if _jobs_at(summary, kitchen, "PrepareMeal") > 0:
            return (f"EatGoodMeal deeply unmet (focus {focus}): "
                    f"a meal is already queued at {label} — "
                    f"it is in progress")
        if stacks < 1:
            return (f"EatGoodMeal deeply unmet (focus {focus}) "
                    f"but only {stacks} cookable food stack(s) are "
                    f"on hand — a meal needs 1 cookable food stack, "
                    f"so gather food first")
        return (f"EatGoodMeal deeply unmet (focus {focus}): "
                f"meal relief — order a meal at {label} "
                f"(idle, no meal queued)")
    if need == SOCIALIZE_NEED:
        buildings = summary.get("buildings")
        if has_meeting_area(buildings):
            return (f"Socialize unmet (focus {focus}): a meeting "
                    f"area exists — idle dwarves gather and "
                    f"socialize there; recovery is slow, "
                    f"in-game years")
        if isinstance(buildings, list) and any(
                isinstance(b, dict) and b.get("type") == "Civzone"
                for b in buildings):
            return (f"Socialize unmet (focus {focus}): a zone "
                    f"exists but its kind is not recorded — "
                    f"check whether it is a meeting area "
                    f"before building another")
        if not deep:
            return (f"Socialize unmet (focus {focus}) but not "
                    f"deeply so — a meeting area lets idle "
                    f"dwarves gather and socialize, and the "
                    f"relief rule builds one when the need is "
                    f"deeply unmet (focus <= "
                    f"{NEED_FOCUS_DEEP})")
        return (f"Socialize deeply unmet (focus {focus}): "
                f"meeting-area relief — no meeting area "
                f"exists, create one (create_zone "
                f"meeting_area) so idle dwarves gather and "
                f"socialize")
    if need == PRAY_NEED:
        pray = _pray_need(citizen)
        deity_txt = (f" (deity {pray[1]})" if pray else "")
        buildings = summary.get("buildings")
        if pray is not None and isinstance(
                buildings, (list, tuple)) and any(
                isinstance(b, dict)
                and b.get("location_type") == "temple"
                and b.get("location_deity") == pray[1]
                for b in buildings):
            return (f"PrayOrMeditate unmet (focus {focus}): a "
                    f"temple to his deity{deity_txt} exists — "
                    f"prayer there is his own need job; "
                    f"recovery is slow, in-game years")
        return (f"PrayOrMeditate unmet (focus {focus})"
                f"{deity_txt}: no harness route — a temple "
                f"is a location, and a hand-built location "
                f"induced no prayer in live scratch testing "
                f"(2026-12-13); the labor-strip and "
                f"meeting-area relief are the levers that "
                f"run on a non-working dwarf")
    return (f"{need} unmet (focus {focus}): no harness route")


def breaking_interventions(summary: Any, citizen: Any
                           ) -> Optional[str]:
    """The intervention lines for one breaking dwarf, or None
    when the record carries nothing to say. An insane
    (raving) dwarf takes no orders: the lines say so plainly
    and name only what the fort around him can do. Otherwise
    the worst unmet needs (focus < 0, worst first, at most 3)
    each get their route — craft / meal relief with its live
    gate, the meeting area, or the honest no-route. Malformed
    input reads as nothing to say, never a raise."""
    if not isinstance(summary, dict) \
            or not isinstance(citizen, dict):
        return None
    name = citizen.get("name") or f"#{citizen.get('id')}"
    if _is_insane(citizen):
        mood = citizen.get("mood_name")
        mood_txt = (mood.lower() if isinstance(mood, str)
                    and mood else "insane")
        ghosts = summary.get("ghosts")
        ghost_txt = ""
        if isinstance(ghosts, list) and ghosts:
            ghost_txt = (" If a ghost is battering him, the "
                         "slab route is the lever: engrave a "
                         "slab for the named ghost and place it "
                         "as a memorial.")
        return (f"{name} is {mood_txt} — insane dwarves take no "
                f"orders and will not work, eat, or drink "
                f"reliably, so no labor or job can be assigned "
                f"to them. The fort can only wait for the mood "
                f"to pass and keep drink and food where he can "
                f"reach them.{ghost_txt}")
    needs = citizen.get("needs")
    if not isinstance(needs, list):
        return None
    unmet: list[tuple[int, str]] = []
    for entry in needs:
        if not isinstance(entry, dict):
            continue
        need = entry.get("need")
        focus = entry.get("focus")
        if not isinstance(need, str) or not need:
            continue
        if not _is_int(focus) or focus >= 0:
            continue
        unmet.append((focus, need))
    if not unmet:
        return (f"{name} has no unmet need recorded — nothing "
                f"specific to relieve; keep them fed and "
                f"watered and wait for stress recovery or "
                f"migrants")
    unmet.sort(key=lambda nf: (nf[0], nf[1]))
    lines = [_need_route(summary, citizen, need, focus)
             for focus, need in unmet[:3]]
    return "Interventions: " + "; ".join(lines) + "."
