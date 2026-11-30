"""LP-13 memorial slab route for Lòr Mebzuthkin's ghost. Pure
functions only — no harness imports, no RPC, no live game.

Pinned facts (0.47.05 runtime enums,
tests/fixtures/runtime-enums-0.47.05-r8.json — indices verified
in code, not from memory):

* ``job_types[209]`` = ConstructSlab, ``job_types[210]`` =
  EngraveSlab; ``item_types[87]`` = SLAB.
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
2. Placement. actions.FURNITURE_ITEMS has no "Slab" entry and
   queue_job's JOB_SPECS has no make_slab/engrave_slab entries, so
   today the harness cannot queue either job or place a slab at
   all. The JOB_SPECS additions are specified here (plain job
   types, NOT CustomReaction — same shape as "cook", job_type 115,
   reaction None). Whether build_furniture can select the ENGRAVED
   slab for Lòr (rather than any blank slab) is UNVERIFIED: the
   placement step gates on a caller-supplied engraved count, which
   only the journal can supply (a completed EngraveSlab job),
   because items_by_type SLAB cannot tell blank from engraved.
"""

from __future__ import annotations

import re
from typing import Any, Optional

__all__ = [
    "CONSTRUCT_SLAB_JOB_TYPE",
    "ENGRAVE_SLAB_JOB_TYPE",
    "SLAB_ITEM_TYPE",
    "SLAB_JOB_SPECS",
    "GHOST_PROFESSION_PREFIX",
    "parse_ghost_announcement",
    "find_ghosts",
    "count_jobs",
    "next_slab_step",
]

#: Pinned from runtime-enums-0.47.05-r8.json (job_types list).
CONSTRUCT_SLAB_JOB_TYPE = 209
ENGRAVE_SLAB_JOB_TYPE = 210
#: Pinned from runtime-enums-0.47.05-r8.json (item_types list).
SLAB_ITEM_TYPE = 87

#: The JOB_SPECS entries the coordinator adds to actions.py (see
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
    name ("ConstructSlab") or its enum index (209): the jobs list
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


def next_slab_step(summary: Any, ghost_name: Any, jobs: Any,
                   items_by_type: Any, workshop_sites: Any,
                   engraved_slabs: Any = 0,
                   place_site: Any = None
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
    if mason is None:
        if stone < 1 or not sites:
            return None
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
            return None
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
