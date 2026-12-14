"""LP-13 memorial slab route for Lòr Mebzuthkin's ghost. Pure
functions only — no harness imports, no RPC, no live game.

Pinned facts (live 0.47.05 runtime enums, probed on the game —
indices verified live, not from memory or the fixture):

* Live (probed 2026-12-01 on the scratch fort, DFHack
  0.47.05-r8, forward ``df.job_type`` name -> number lookup):
  ``job_types[212]`` = ConstructSlab, ``job_types[213]`` =
  EngraveSlab; ``df.item_type.SLAB`` = 86. The runtime-enums
  fixture said 209/210/87 — a stale snapshot whose job_types
  list compressed the enum's gaps (41, 112, 124, 150), shifting
  every index from 42 on, so trusting it queued BringCrutch
  (209) jobs instead of slabs for days (journal rows 2412-2559)
  until the live probe corrected the indices. Never re-pin
  these from an unprobed index: the fixture is indexed by live
  value since its 2026-12-04 re-derivation
  (scripts/derive_runtime_enums.lua), so its slab entries agree
  with the live values — and the whole fixture was verified
  index-for-index against the live enums in the same run.
* A slab is built at the stoneworker's (mason's) workshop from a
  single stone (DF wiki: Slab; STONEWORKING.md §3.1: "Querns,
  slabs, and millstones can only be made here"), then engraved at
  the SAME workshop by an engraver, then built as a memorial
  (build menu b-f-l; pick the engraved slab by material, search
  "memorial" or the creature's name). When a slab commemorating
  the deceased is placed, "the ghost's spirit will be calmed and
  disappear" — live message: "<name>, Ghostly <profession> has
  been put to rest."
* Ghost: Lòr Mebzuthkin, Ghostly Carpenter, following Logem
  (coordinator-verified live, game report @367203). Died
  unmemorialized; a slab needs no body part, unlike a coffin, so
  it works even though the body is unrecoverable.

Two gaps this module does NOT paper over (both UNVERIFIED, with
their live bars in docs/LP13_FORT_SURVIVAL.md):

1. Ghost detection. units.lua's compact() record for non-citizens
   carries id/name/race/pos/kind/role — NO profession. A ghost's
   profession ("Ghostly Carpenter") is the only thing that
   distinguishes it from a visitor in the observe state, and it is
   never emitted. ``find_ghosts`` therefore scans every unit list
   for a profession starting with "Ghostly" and returns [] on the
   current observe state; the Lua change (emit ``profession`` on
   compact records, or a ``ghost`` flag) is named in
   docs/integrations/INTEGRATION.md. VG-14 LANDED the Lua half differently: the
   collect partitions ghosts into their own ``units.ghosts`` list
   with ``dfhack.units.isGhost`` (the profession prefix still
   never appears on a unit record — it exists only in
   announcement text), and ``find_ghosts`` reads that list first,
   keeping the profession scan only as the fallback for older
   states. The second route is the announcement text:
   ``parse_ghost_announcement`` parses "<name>, Ghostly <prof>
   has risen and is haunting" out of a report — whether
   reports.lua surfaces that announcement is itself UNVERIFIED.
2. Placement selection. The JOB_SPECS entries live in actions.py (plain job
   types, NOT CustomReaction — same shape as "cook", job_type 115,
   reaction None) and FURNITURE_ITEMS has a "Slab" entry, so the
   harness can queue both jobs and place a slab. The open question is
   whether build_furniture can select the ENGRAVED slab for Lòr (rather
   than any blank slab) — UNVERIFIED: the placement step gates
   on a caller-supplied engraved count, which only the journal
   can supply (a completed EngraveSlab job), because
   items_by_type SLAB cannot tell blank from engraved.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .moods import is_insane as _is_insane

__all__ = [
    "CONSTRUCT_SLAB_JOB_TYPE",
    "ENGRAVE_SLAB_JOB_TYPE",
    "SLAB_ITEM_TYPE",
    "SLAB_JOB_SPECS",
    "MASON_LABOR",
    "DETAIL_LABOR",
    "GHOST_PROFESSION_PREFIX",
    "parse_ghost_announcement",
    "find_ghosts",
    "count_jobs",
    "next_slab_step",
]

#: Live values (probed 2026-12-01, DFHack 0.47.05-r8, forward
#: df.job_type lookup): ConstructSlab 212, EngraveSlab 213. The
#: runtime-enums fixture said 209/210 — stale (its job_types
#: list compressed the enum's gaps, so every index from 42 on
#: is shifted); trusting it queued BringCrutch (209) jobs
#: instead of slabs. Never re-pin these from the fixture.
CONSTRUCT_SLAB_JOB_TYPE = 212
ENGRAVE_SLAB_JOB_TYPE = 213
#: Live value (probed 2026-12-01): df.item_type.SLAB == 86.
#: The fixture's item_types list is indexed by live value since
#: its 2026-12-04 re-derivation, so SLAB sits at position 86
#: there too (it used to sit at 87 under the old +1 layout).
SLAB_ITEM_TYPE = 86

#: The JOB_SPECS entries in actions.py (see
#: docs/integrations/INTEGRATION.md). Plain job types, not CustomReaction: Construct
#: Slab / Engrave Slab are real df.job_type values, like cook's
#: PrepareMeal (115). Skills from the enums' job_skills list:
#: MASONRY makes the slab, DETAILSTONE engraves it (wiki Slab
#: table: labors "Stone carving" / "Stone engraving"; enums
#: unit_labors carries MASON and DETAIL).
SLAB_JOB_SPECS: dict[str, dict[str, Any]] = {
    "make_slab": {"job_type": CONSTRUCT_SLAB_JOB_TYPE,
                  "reaction_name": None, "skill": "MASONRY"},
    "engrave_slab": {"job_type": ENGRAVE_SLAB_JOB_TYPE,
                     "reaction_name": None, "skill": "DETAILSTONE"},
}

#: A ghost's profession reads "Ghostly <profession>" (live: Lòr
#: Mebzuthkin, Ghostly Carpenter).
GHOST_PROFESSION_PREFIX = "Ghostly "

#: Labors for the slab chain (enums unit_labors — the same tokens
#: suspended_job._JOB_LABOR attributes to the jobs): MASON builds
#: the mason's workshop, works make_slab (MASONRY), and
#: constructs the placed stone memorial; DETAIL engraves the slab
#: (DETAILSTONE). LP-26 stress fix: the chain needs these toggles
#: because the route's work steps would otherwise stall — the
#: MASON-before-build toggle is retained sequencing under VG-55
#: (no labor gates ConstructBuilding uptake), and a
#: slab/engraving job with no holder sits unworked. The toggles
#: are relief labors under STRESS.md §2.5 (extended): they fire
#: only as steps of the named-ghost slab route, one per tick,
#: only when the work step they enable would fire. They do NOT
#: re-enable general candidacy: the selection below is the
#: lowest-id sane citizen with a labors list lacking the labor
#: — never a child or baby (the planner passes its
#: _NONWORKING_PROFESSIONS as exclude_professions; a caller
#: that does not pass them gets no exclusion, the old behaviour
#: for the other steps), and never an insane dwarf (LP-21: mood
#: 5/6/7 — he takes no orders, so the toggle would fail named
#: at labor_toggle and the chain would loop on it every tick).
MASON_LABOR = "MASON"
DETAIL_LABOR = "DETAIL"

#: "<name>, Ghostly <profession> has risen and is haunting ..."
#: or "<name>, Ghostly <profession> is following <dwarf> ..."
#: — the rise announcement and the follow reports both name the
#: ghost before ", Ghostly ". The follow shape matters: Lòr
#: Mebzuthkin has NO rise announcement in the journal (his rise
#: predates it) — only 7 "is following" reports (verified live
#: 2026-11-29). Without the second alternative he is invisible
#: to the journal seed.
_GHOST_ANNOUNCEMENT = re.compile(
    r"^(.+?), Ghostly .+ (?:has risen and is haunting|is following)")


def parse_ghost_announcement(text: Any) -> Optional[str]:
    """The dead dwarf's name out of a ghost-rise announcement, or
    None. Input is untrusted report text: a non-string, an empty
    string, or anything not matching the announcement shape returns
    None, never raises. The name is the text before ", Ghostly ".
    """
    if not isinstance(text, str) or not text:
        return None
    m = _GHOST_ANNOUNCEMENT.match(text.strip())
    if m is None:
        return None
    name = m.group(1).strip()
    return name or None


def _is_ghost(rec: Any) -> bool:
    if not isinstance(rec, dict):
        return False
    prof = rec.get("profession")
    return (isinstance(prof, str)
            and prof.startswith(GHOST_PROFESSION_PREFIX))


def find_ghosts(state: Any) -> list[dict[str, Any]]:
    """Ghosts visible in the observe state.

    VG-14: the collect now emits a structural ``units.ghosts``
    list (units.lua / units_lite.lua partition ghosts out of the
    citizen list with ``dfhack.units.isGhost``) — that list is
    read FIRST. The profession scan below is the fallback for
    older states that predate it (and for states built without a
    Lua collect): a profession starting with "Ghostly ".

    The profession scan ALONE was PROBED LIVE 2026-11-29 and it
    CANNOT work: the four journal-confirmed ghosts (Lòr, Litast,
    Olon, Zulban) are in the visitors list with their LIVING
    professions — profession enum CARPENTER / JEWELER /
    FISH_CLEANER / BOWYER, display name "Carpenter" etc. — and
    flags1/flags2 carry no ghost (or dead) field at all in
    0.47.05 DFHack. The "Ghostly " prefix exists only in
    announcement text. So on a pre-VG-14 state this still
    returns [], and callers must use the report/journal names
    (parse_ghost_announcement) instead — never read [] as
    "the ghost is gone". A ghost confirmed by other means
    (the announcement, the coordinator's live read) is passed
    to next_slab_step by name instead.

    Returns {id, name, race, pos} per ghost.
    """
    if not isinstance(state, dict):
        return []
    units = state.get("units")
    if not isinstance(units, dict):
        return []
    structural = units.get("ghosts")
    if isinstance(structural, list) and structural:
        out = []
        for rec in structural:
            if not isinstance(rec, dict):
                continue
            pos = rec.get("pos")
            out.append({
                "id": rec.get("id"),
                "name": rec.get("name"),
                "race": rec.get("race"),
                "pos": (list(pos) if isinstance(pos, list)
                        else None),
            })
        if out:
            return out
    out = []
    for key in ("citizens", "hostiles", "visitors", "wildlife",
                "livestock"):
        entries = units.get(key)
        if not isinstance(entries, list):
            continue
        for rec in entries:
            if _is_ghost(rec):
                pos = rec.get("pos")
                out.append({
                    "id": rec.get("id"),
                    "name": rec.get("name"),
                    "race": rec.get("race"),
                    "pos": (list(pos) if isinstance(pos, list)
                            else None),
                })
    return out


def _count(value: Any) -> int:
    return value if isinstance(value, int) \
        and not isinstance(value, bool) else 0


def count_jobs(jobs: Any, job_type: Any) -> int:
    """Jobs of one type in the jobs list. ``job_type`` is the job
    name ("ConstructSlab") or its enum index (212): the jobs list
    carries the name (jobs.lua emits tostring(df.job_type[...])).
    An unknown name or index matches nothing — never a silent
    count of malformed entries. Malformed entries are skipped; a
    non-list jobs value is 0."""
    if not isinstance(jobs, list):
        return 0
    names = {"ConstructSlab": CONSTRUCT_SLAB_JOB_TYPE,
             "EngraveSlab": ENGRAVE_SLAB_JOB_TYPE}
    if isinstance(job_type, str):
        if job_type not in names:
            return 0
        want_name, want_idx = job_type, names[job_type]
    elif isinstance(job_type, int) and not isinstance(job_type, bool):
        want_idx = job_type
        want_name = next((n for n, i in names.items() if i == job_type),
                         None)
    else:
        return 0
    n = 0
    for j in jobs:
        if not isinstance(j, dict):
            continue
        t = j.get("type")
        if want_name is not None and t == want_name:
            n += 1
        elif isinstance(t, int) and not isinstance(t, bool) \
                and t == want_idx:
            n += 1
    return n


def _stress_category(citizen: dict[str, Any]) -> int:
    """Stress category, 0 (breaking) when unreadable — the
    idle._stress_category fail-closed rule, restated locally.
    A missing or malformed stress record must never read as
    calm hands for the slab chain."""
    stress = citizen.get("stress")
    if not isinstance(stress, dict):
        return 0
    category = stress.get("category")
    if not isinstance(category, int) \
            or isinstance(category, bool) \
            or category not in range(7):
        return 0
    return category


def _has_labor(citizens: Any, labor: str) -> bool:
    """True when an able citizen holds ``labor``. An insane
    holder does not count (LP-21: mood 5/6/7 — he takes no
    orders, so a work step gated on his labor would sit
    unworked), and neither does a sane category-0 holder
    (VG-49: he takes no work jobs at all, so the slab work
    step gated on his MASON/DETAIL would sit unworked while
    the toggle onto an able dwarf never fires). Category 1
    counts; unreadable stress reads category 0 (fail-closed).
    Malformed input never raises."""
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


def _first_without_labor(citizens: Any, labor: str,
                         exclude_professions: Any
                         ) -> Optional[dict[str, Any]]:
    """The lowest-id sane citizen with a labors list lacking
    ``labor``, or None. Citizens without a labors list are
    skipped (fail closed: unknown labors are never read as
    "lacks it"); a citizen whose profession is in
    ``exclude_professions`` is skipped (children/babies never
    take a labor — the LP-13 baby-labor bug); an insane citizen
    is skipped (LP-21: mood 5/6/7 Melancholy/Raving/Berserk —
    he takes no orders, so the toggle would fail named at
    labor_toggle and the chain would loop on it every tick; the
    work step fires instead, the no-candidate behaviour). A
    non-list exclude set means "no exclusion". Malformed input
    never raises."""
    if not isinstance(citizens, (list, tuple)):
        return None
    # Coerced to a tuple: `in` on a set raises TypeError for an
    # unhashable profession (a malformed record), while `in` on
    # a tuple only does equality checks — this function never
    # raises.
    excluded = tuple(exclude_professions) \
        if isinstance(exclude_professions, (list, tuple, set,
                                            frozenset)) else ()
    # VG-49: an able candidate (category >= 1) wins over a
    # breaking one even at a higher id — a toggle on the
    # breaking dwarf is wasted while able hands exist.
    # Category 0 is the fallback only when nobody able
    # qualifies (sole-citizen slab route).
    best: Optional[dict[str, Any]] = None
    best_key: Optional[tuple[int, int]] = None
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if citizen.get("profession") in excluded:
            continue
        if _is_insane(citizen):
            continue
        labors = citizen.get("labors")
        if not isinstance(labors, list) or labor in labors:
            continue
        cid = citizen.get("id")
        if not isinstance(cid, int) or isinstance(cid, bool):
            continue
        key = (0 if _stress_category(citizen) >= 1 else 1, cid)
        if best_key is None or key < best_key:
            best = citizen
            best_key = key
    return best


def _labor_step(citizens: Any, labor: str, ghost_name: str,
                work: str, goal_key: str,
                exclude_professions: Any
                ) -> Optional[dict[str, Any]]:
    """The labor_toggle step that enables ``labor`` for the slab
    chain's next work step, or None when a sane holder exists
    (the work step fires instead) or no citizen qualifies. One
    toggle per tick per step — the caller returns this instead
    of the work step, so the chain advances one step at a time
    like every other rule."""
    if _has_labor(citizens, labor):
        return None
    citizen = _first_without_labor(citizens, labor,
                                   exclude_professions)
    if citizen is None:
        return None
    name = citizen.get("name") or f"#{citizen.get('id')}"
    # VG-55: only the mason's-workshop BUILD step is exempt —
    # no labor gates ConstructBuilding uptake, so the MASON
    # toggle before the build is a retained sequencing step,
    # not a requirement. The other work steps (slab making,
    # engraving, placement) are workshop jobs that DO need
    # their labors, so their reason keeps the "cannot be
    # worked without it" claim.
    if work == "mason's workshop build":
        why = (f"nobody holds {labor} — enable it first "
               f"(STRESS.md §2.5 exception: the construction "
               f"labor is part of the relief build; VG-55: the "
               f"labor is not required to build, the toggle is "
               f"retained so the chain is unchanged)")
    else:
        why = (f"nobody holds {labor} — the {work} cannot be "
               f"worked without it (STRESS.md §2.5 exception: "
               f"the slab-chain labor IS the relief)")
    return {
        "priority": 4, "domain": "production",
        "decision": f"enable {labor} on {name} "
                    f"(memorial for {ghost_name} — {work})",
        "reason": (f"ghost {ghost_name} haunts the fort and "
                   f"{why}"),
        "action": "labor_toggle",
        "kwargs": {"unit": citizen.get("id"),
                   "labor": labor, "on": True},
        "goal_key": goal_key}


def _stone_step(ghost_name: str, stone: int, dig_plan: Any,
                dig_ready: Any, buildings: Any
                ) -> Optional[dict[str, Any]]:
    """The stone-0 step: dig for stone, or the diagnosis when no
    stone-bearing site can be named.

    The slab chain's stone block (ghost-slab-stone-zero): with
    stone 0 the mason build and the slab make both used to
    return None, so rule 4a emitted nothing — no step, no
    diagnosis — while the ghost kept haunting. The dig is the
    §5 plan (stone_dig.next_dig_plan, shallow stages or the
    deep machine), passed in by the planner already gated on
    the §5 dig gates (an able miner, a pick in play) —
    this module never re-derives
    digging and never proposes a dig nobody can claim. When
    the gates fail the planner passes dig_ready False and the
    chain stays quiet: the §5 hold log names that blocker
    that tick. When the gates pass but no plan can be named
    (no derived site, or the site is exhausted), the step is
    the diagnosis: a log decision naming stone 0 and the dig
    down for stone, so the model sees why no slab step
    exists. A malformed plan reads as no plan — digging blind
    is worse than not digging.
    """
    if not dig_ready:
        return None
    if isinstance(dig_plan, dict):
        box = dig_plan.get("box")
        mode = dig_plan.get("mode")
        surface_z = dig_plan.get("surface_z")
        entrance = dig_plan.get("entrance")
        reason = dig_plan.get("reason")
        if (isinstance(box, (list, tuple)) and len(box) == 6
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in box)
                and isinstance(mode, str) and mode
                and (surface_z is None
                     or (isinstance(surface_z, int)
                         and not isinstance(surface_z, bool)))
                and isinstance(entrance, (list, tuple))
                and len(entrance) == 2
                and all(isinstance(v, int)
                        and not isinstance(v, bool)
                        for v in entrance)):
            bldgs = buildings if isinstance(buildings, list) else []
            _plan_reason = (reason if isinstance(reason, str)
                            and reason
                            else "dig below the surface for stone")
            return {
                "priority": 4, "domain": "production",
                "decision": (f"dig down for stone (memorial for "
                             f"{ghost_name})"),
                "reason": (f"ghost {ghost_name} haunts the fort and "
                           f"stone is {stone}u — no slab can be made "
                           f"until the fort digs down for stone: "
                           f"{_plan_reason}"),
                "action": "dig_to_completion",
                "kwargs": {"box": list(box), "mode": mode,
                           "surface_z": surface_z,
                           "buildings": bldgs,
                           "entrance": list(entrance)},
                "goal_key": "slab:dig"}
    _message = (f"ghost {ghost_name} haunts the fort and stone is "
                f"{stone}u — no slab can be made: the fort must dig "
                f"down for stone, and no stone-bearing dig site "
                f"could be named")
    return {
        "priority": 4, "domain": "production",
        "decision": (f"slab blocked on stone (memorial for "
                     f"{ghost_name})"),
        "reason": _message,
        "action": "log",
        "kwargs": {"message": _message},
        "goal_key": "slab:dig:held"}


def next_slab_step(summary: Any, ghost_name: Any, jobs: Any,
                   items_by_type: Any, workshop_sites: Any,
                   engraved_slabs: Any = 0,
                   place_site: Any = None,
                   exclude_professions: Any = None,
                   dig_plan: Any = None,
                   dig_ready: Any = False
                   ) -> Optional[dict[str, Any]]:
    """The single next slab step, or None when the route is done
    or blocked. One step at a time (same one-corrective-per-domain
    rule as the planner): build mason -> make slab -> engrave slab
    -> place memorial. ``summary`` is the planner _summary shape
    (stone level, buildings list); ``ghost_name`` is the ghost's
    name (from find_ghosts or parse_ghost_announcement — None
    means "no ghost known", and the route does not run on a
    rumour); ``engraved_slabs`` is the count of ENGRAVED slabs in
    stock, which only the journal can supply (a completed
    EngraveSlab job) because items_by_type SLAB cannot tell blank
    from engraved — with it at 0 the place step never fires;
    ``place_site`` is a verified 1x1 furniture site for the
    memorial (same probe as bed_sites) — no site, no place.
    ``exclude_professions`` is the set of professions that never
    take a labor (the planner's _NONWORKING_PROFESSIONS —
    children/babies); None means no exclusion.
    ``dig_plan`` is the §5 dig plan for the stone-0 step
    (stone_dig.next_dig_plan, passed in by the planner —
    this module never derives a dig site); ``dig_ready``
    says the §5 dig gates pass (an able miner, a pick in
    play). With stone 0 and
    the gates passing, the mason-build and make-slab
    branches return the dig-for-stone step (goal_key
    "slab:dig") when a plan is on hand, or the diagnosis
    log ("slab:dig:held") when no stone-bearing site can
    be named — the chain never goes silent on stone 0
    (ghost-slab-stone-zero). With the gates failing
    (dig_ready False) it stays None: the §5 hold log
    names that blocker that tick. A caller passing
    neither keeps the old behaviour (None at stone 0);
    every in-repo caller passes both since
    ghost-slab-chain-stone-zero (planner rules 1d2 and 4a,
    the assembler slab-step suggestion).

    Each work step is preceded, when no citizen holds its labor,
    by a labor_toggle step for that labor (LP-26 stress fix):
    MASON before the mason's build, MASON before make_slab,
    DETAIL before engrave_slab, MASON before the memorial
    placement. The make_slab / engrave_slab / placement toggles
    are required — those workshop jobs need their labors — but
    the MASON-before-build toggle is not: no labor gates
    ConstructBuilding uptake (VG-55, live Udibendok), so the
    build would proceed without it; it is retained as a
    sequencing step so the live-proved chain is not rewired.
    The toggles are relief labors under STRESS.md §2.5: they fire
    only as steps of this named-ghost route, one per tick, and
    the work step fires instead as soon as a holder exists.

    Each step is a plain decision dict (same shape as
    survival.trend_survival_actions) so the coordinator lifts it
    into decide() verbatim. The mason/kitchen workshop-site
    indices follow decide()'s existing convention (workshop_sites
    list, mason takes the next free site after carpenter/still —
    the coordinator pins the index at wiring time; see
    docs/integrations/INTEGRATION.md).
    """
    if not isinstance(ghost_name, str) or not ghost_name:
        return None
    if not isinstance(summary, dict):
        return None
    stone = _count(summary.get("stone"))
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return None
    mason = None
    for b in buildings:
        if isinstance(b, dict) and b.get("type") == "Workshop" \
                and b.get("subtype") == "Masons":
            mason = b
            break
    sites = workshop_sites if isinstance(workshop_sites, list) \
        else []
    slabs = 0
    if isinstance(items_by_type, dict):
        slabs = _count(items_by_type.get("SLAB"))
    engraved = _count(engraved_slabs)
    citizens = summary.get("citizen_list")
    if mason is None:
        if stone < 1:
            return _stone_step(ghost_name, stone, dig_plan,
                               dig_ready, buildings)
        if not sites:
            return None
        _toggle = _labor_step(citizens, MASON_LABOR, ghost_name,
                              "mason's workshop build",
                              "slab:mason:labor", exclude_professions)
        if _toggle is not None:
            return _toggle
        return {
            "priority": 4, "domain": "production",
            "decision": f"build a mason's workshop (memorial for "
                        f"{ghost_name})",
            "reason": (f"a ghost ({ghost_name}) haunts the fort "
                       f"and no mason's workshop exists — slabs "
                       f"can only be made there, and stone is "
                       f"{stone}u"),
            "action": "build_workshop",
            "kwargs": {"kind": "mason", "pos": list(sites[0])},
            "goal_key": "slab:mason"}
    if slabs == 0 and count_jobs(jobs, "ConstructSlab") == 0:
        if stone < 1:
            return _stone_step(ghost_name, stone, dig_plan,
                               dig_ready, buildings)
        _toggle = _labor_step(citizens, MASON_LABOR, ghost_name,
                              "slab making", "slab:make:labor",
                              exclude_professions)
        if _toggle is not None:
            return _toggle
        return {
            "priority": 3, "domain": "production",
            "decision": f"make a slab (memorial for {ghost_name})",
            "reason": (f"ghost {ghost_name} haunts the fort; "
                       f"mason's #{mason.get('id')} idle, no slab "
                       f"in stock — one stone makes one slab"),
            "action": "queue_job",
            "kwargs": {"building_id": mason.get("id"),
                       "job": "make_slab", "count": 1},
            "goal_key": "slab:make"}
    if slabs > 0 and engraved == 0 \
            and count_jobs(jobs, "EngraveSlab") == 0:
        _toggle = _labor_step(citizens, DETAIL_LABOR, ghost_name,
                              "slab engraving", "slab:engrave:labor",
                              exclude_professions)
        if _toggle is not None:
            return _toggle
        return {
            "priority": 3, "domain": "production",
            "decision": f"engrave the slab (memorial for "
                        f"{ghost_name})",
            "reason": (f"ghost {ghost_name} haunts the fort; a "
                       f"blank slab is in stock — engrave it at "
                       f"the mason's so it names {ghost_name}"),
            "action": "queue_job",
            "kwargs": {"building_id": mason.get("id"),
                       "job": "engrave_slab", "count": 1},
            "goal_key": "slab:engrave"}
    if engraved > 0:
        if not isinstance(place_site, (list, tuple)) \
                or len(place_site) != 3 \
                or any(not isinstance(v, int)
                       or isinstance(v, bool) for v in place_site):
            return None
        _toggle = _labor_step(citizens, MASON_LABOR, ghost_name,
                              "memorial placement",
                              "slab:place:labor", exclude_professions)
        if _toggle is not None:
            return _toggle
        return {
            "priority": 2, "domain": "production",
            "decision": f"place the memorial slab for {ghost_name}",
            "reason": (f"an engraved slab for {ghost_name} is in "
                       f"stock — placing it as a memorial lays "
                       f"the ghost to rest"),
            "action": "build_furniture",
            "kwargs": {"kind": "Slab", "pos": list(place_site)},
            "goal_key": "slab:place"}
    return None
