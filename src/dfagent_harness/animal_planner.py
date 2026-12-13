"""Rule 2b3: the animal food routes (animal-planner track).

Pure decision logic over the daemon's normalised probe_animals
payload (animals.normalize_probe output) plus the planner
summary: a starving fort automatically uses its livestock —
pasture the grazers before they starve, milk the ready animals,
slaughter surplus non-pets — instead of repeating gather/cook
while yak/sheep stand unused (Zokunthob 2026-12-12: edible 0,
yak 7 + sheep 1 + goose/chicken present, no butcher route in
the planner at all).

Returns plain decision dicts {priority, domain, decision,
reason, action, kwargs, goal_key}; planner.decide wraps them
in Decision. Goal keys are food:* so the survival-escalation
ladder (survival.is_escalation_candidate) can take the step
over on a model tick that keeps ignoring it. A missing or
malformed animals payload is silence, never a guessed herd.
"""
from __future__ import annotations

from typing import Any, Optional

from . import animals as _animals


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _workshops(summary: dict[str, Any],
               subtype: str) -> list[dict[str, Any]]:
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return []
    return [b for b in buildings
            if isinstance(b, dict)
            and b.get("type") == "Workshop"
            and b.get("subtype") == subtype]


def _built_workshop(summary: dict[str, Any],
                    subtype: str) -> Optional[dict[str, Any]]:
    """First BUILT workshop of a subtype (stage None/3), or None.

    A workshop still under construction cannot take a milk or
    slaughter job; queueing at a stage-0 shop is a doomed job,
    so built-ness is read explicitly. A pending shop is
    _pending_workshop's read — its build is already in flight,
    so no second build is proposed beside it.
    """
    for b in _workshops(summary, subtype):
        if b.get("construction_stage") in (None, 3) \
                and _is_int(b.get("id")):
            return b
    return None


def _pending_workshop(summary: dict[str, Any],
                      subtype: str) -> bool:
    return any(b.get("construction_stage") not in (None, 3)
               for b in _workshops(summary, subtype))


def _count_jobs(summary: dict[str, Any], job_type: str) -> int:
    jobs = summary.get("jobs")
    if not isinstance(jobs, list):
        return 0
    return sum(1 for j in jobs
               if isinstance(j, dict)
               and j.get("type") == job_type)


def _first_free_site(workshop_sites: Any,
                     claimed: set) -> Optional[tuple]:
    """First workshop site no decision this tick claimed.

    ``claimed`` is the set of pos tuples earlier decisions took
    for build_workshop/create_zone (planner._first_free_site's
    rule, read off the decisions the caller already holds).
    Malformed entries are skipped, never returned.
    """
    if not isinstance(workshop_sites, (list, tuple)):
        return None
    for site in workshop_sites:
        if not isinstance(site, (list, tuple)) \
                or len(site) != 3:
            continue
        if any(not _is_int(v) for v in site):
            continue
        if tuple(site) not in claimed:
            return tuple(site)
    return None


def _name(a: dict[str, Any]) -> str:
    race = a.get("race")
    return (f"{race.lower()} unit_{a['id']}"
            if isinstance(race, str) and race
            else f"unit_{a['id']}")


def _decision(priority: int, decision: str, reason: str,
              action: str, kwargs: dict[str, Any],
              goal_key: str) -> dict[str, Any]:
    return {"priority": priority, "domain": "needs",
            "decision": decision, "reason": reason,
            "action": action, "kwargs": kwargs,
            "goal_key": goal_key}


def animal_decisions(summary: dict[str, Any], animals: Any,
                     sites: Any, workshop_sites: Any,
                     claimed: set,
                     eat_crit: bool, eat_warn: bool,
                     eat_txt: str) -> list[dict[str, Any]]:
    """The animal routes for one tick, renewable first.

    * Pasture: a grazer with no pasture starves whatever the
      food stock says, so this fires at any food level — assign
      to a pasture with wiki capacity room, else create a
      pen_pasture zone on the daemon's verified grass site
      (sites["pasture_site"]), else a held log naming the
      missing grass site. One assign per tick.
    * Milk: milk-ready animals at food warn/critical queue
      milk_creature at a built farmer's workshop (P3 warn, P1
      critical); no shop + critical + a verified workshop site
      builds the farmer's workshop (P2). A pending shop or a
      queued MilkCreature job is silence — the route is moving.
    * Slaughter: food critical only, surplus non-pets only
      (animals.slaughter_candidates keeps the breeding core).
      A marked animal + built butcher's shop + no queued
      SlaughterAnimal job queues the job; else mark the top
      candidate (the game queues the job itself beside a built
      shop); no shop + a site builds the butcher's shop (P2);
      no site is a held log. One animal per tick.
    """
    rows = _animals._rows(animals, "animals")
    if not rows:
        return []
    out: list[dict[str, Any]] = []
    claimed = set(claimed)

    def _claim(site: tuple) -> None:
        claimed.add(tuple(site))

    # Pasture first: the grazer is starving on its own clock.
    unpastured = sorted(
        (a for a in rows
         if _is_int(a.get("grazer")) and a["grazer"] > 0
         and a.get("pasture") is None and _is_int(a.get("id"))),
        key=lambda a: a["id"])
    if unpastured:
        grazer = unpastured[0]
        zone_id = _animals.pasture_choice(animals, grazer)
        if zone_id is not None:
            out.append(_decision(
                2, f"pasture the {_name(grazer)}",
                f"{_name(grazer)} is a grazer with no pasture "
                f"and will starve without grass; pasture zone "
                f"#{zone_id} has room "
                f"({grazer.get('pasture_tiles_needed')} tiles "
                f"needed)",
                "assign_pasture",
                {"unit_id": grazer["id"],
                 "building_id": zone_id},
                f"food:pasture:{grazer['id']}"))
        else:
            site = sites.get("pasture_site") \
                if isinstance(sites, dict) else None
            pos = site.get("pos") if isinstance(site, dict) \
                else None
            width = site.get("width") \
                if isinstance(site, dict) else None
            height = site.get("height") \
                if isinstance(site, dict) else None
            site_ok = (isinstance(pos, (list, tuple))
                       and len(pos) == 3
                       and all(_is_int(v) for v in pos)
                       and _is_int(width) and 1 <= width <= 31
                       and _is_int(height)
                       and 1 <= height <= 31)
            # Partial pasture beats none: on a fragmented-grass
            # map (Zokunthob live: no 5x5 all-grass rect within
            # r45, 3x3 exists) every derivable zone is smaller
            # than one yak's 44 tiles, so a capacity-only rule
            # creates undersized zones forever and assigns
            # nobody. Once a pasture exists, assign the grazer
            # to the freest one (over-capacity guidance names
            # the shortfall) instead of zoning another patch.
            needed = grazer.get("pasture_tiles_needed")
            if not _is_int(needed):
                needed = _animals.pasture_tiles_needed(
                    grazer.get("grazer"))
            partial = None
            for pasture in _animals._rows(animals, "pastures"):
                pid, tiles = pasture.get("id"), \
                    pasture.get("tiles")
                used = pasture.get("tiles_needed")
                if not (_is_int(pid) and _is_int(tiles)
                        and _is_int(used)
                        and pasture.get("active") is True):
                    continue
                free = tiles - used
                if free > 0 and (partial is None
                                 or (free, -pid)
                                 > (partial[1], -partial[0])):
                    partial = (pid, free, tiles)
            if partial is not None and (
                    not site_ok
                    or width * height < needed):
                out.append(_decision(
                    2, f"pasture the {_name(grazer)} "
                    f"(undersized zone)",
                    f"{_name(grazer)} is a grazer with no "
                    f"pasture and will starve without grass; "
                    f"no pasture has the full {needed} tiles "
                    f"it needs and no bigger grass site is on "
                    f"hand, so assign it to pasture zone "
                    f"#{partial[0]} ({partial[2]} tiles, "
                    f"{partial[1]} free) — partial grazing "
                    f"beats starving loose",
                    "assign_pasture",
                    {"unit_id": grazer["id"],
                     "building_id": partial[0]},
                    f"food:pasture:{grazer['id']}"))
            elif site_ok:
                out.append(_decision(
                    2, "create a pasture on grass",
                    f"{len(unpastured)} grazer(s) have no "
                    f"pasture with room and will starve without "
                    f"grass ({_name(grazer)} first); verified "
                    f"grass site {list(pos)} {width}x{height}",
                    "create_zone",
                    {"zone_type": "pen_pasture",
                     "pos": list(pos), "width": width,
                     "height": height},
                    "food:pasture-zone"))
                _claim(tuple(pos))
            else:
                held = (
                    f"{len(unpastured)} grazer(s) have no "
                    f"pasture with room ({_name(grazer)} first) "
                    f"and no verified grass pasture site is on "
                    f"hand — grazers starve without grass; the "
                    f"pasture route is held until a grass site "
                    f"is derived")
                out.append(_decision(
                    2, "pasture held: no grass site", held,
                    "log", {"message": held},
                    "food:pasture:held"))

    if not (eat_crit or eat_warn):
        return out
    milk_ready = sorted(
        a["id"] for a in rows if a.get("milk_ready") is True
        and _is_int(a.get("id")))
    if milk_ready:
        farmers = _built_workshop(summary, "Farmers")
        if farmers is not None:
            if _count_jobs(summary, "MilkCreature") == 0:
                out.append(_decision(
                    1 if eat_crit else 3,
                    "milk the ready animals",
                    f"edible food {eat_txt} and "
                    f"{len(milk_ready)} animal(s) milk-ready "
                    f"(unit ids {milk_ready}) — milk at "
                    f"farmer's workshop #{farmers['id']} "
                    f"(MILK labor, needs a bucket)",
                    "queue_job",
                    {"building_id": farmers["id"],
                     "job": "milk_creature",
                     "count": min(2, len(milk_ready))},
                    "food:milk"))
        elif eat_crit and not _pending_workshop(
                summary, "Farmers"):
            site = _first_free_site(workshop_sites, claimed)
            if site is not None:
                out.append(_decision(
                    2, "build a farmer's workshop (milk route)",
                    f"edible food {eat_txt} (critical), "
                    f"{len(milk_ready)} animal(s) milk-ready "
                    f"(unit ids {milk_ready}) and no farmer's "
                    f"workshop to milk them at",
                    "build_workshop",
                    {"kind": "farmers", "pos": list(site)},
                    "food:farmers"))
                _claim(site)

    if not eat_crit:
        return out
    marked = sorted(
        a["id"] for a in rows
        if a.get("marked_slaughter") is True
        and _is_int(a.get("id")))
    candidates = _animals.slaughter_candidates(animals)
    if not marked and not candidates:
        return out
    butcher = _built_workshop(summary, "Butchers")
    if butcher is not None:
        if marked:
            if _count_jobs(summary, "SlaughterAnimal") == 0:
                out.append(_decision(
                    1, "slaughter the marked animal",
                    f"edible food {eat_txt} (critical) and "
                    f"animal(s) {marked} marked for slaughter "
                    f"with no slaughter job queued — queue it "
                    f"at butcher's shop #{butcher['id']} "
                    f"(BUTCHER labor)",
                    "queue_job",
                    {"building_id": butcher["id"],
                     "job": "slaughter_animal", "count": 1},
                    "food:slaughter"))
        elif candidates:
            top = candidates[0]
            out.append(_decision(
                1, f"mark the surplus {_name(top)} "
                   f"for slaughter",
                f"edible food {eat_txt} (critical); "
                f"{_name(top)} is surplus non-pet stock "
                f"(breeding core kept) and butcher's shop "
                f"#{butcher['id']} is built — marking it "
                f"queues the slaughter job (meat, fat, bone, "
                f"hide)",
                "mark_slaughter", {"unit_id": top["id"]},
                f"food:slaughter-mark:{top['id']}"))
    elif not _pending_workshop(summary, "Butchers"):
        site = _first_free_site(workshop_sites, claimed)
        who = (f"animal(s) {marked} marked for slaughter"
               if marked else
               f"surplus {_name(candidates[0])} to slaughter")
        if site is not None:
            out.append(_decision(
                2, "build a butcher's shop (slaughter route)",
                f"edible food {eat_txt} (critical), {who}, "
                f"and no butcher's shop — the meat route "
                f"needs the shop first (BUTCHER labor)",
                "build_workshop",
                {"kind": "butcher", "pos": list(site)},
                "food:butcher"))
            _claim(site)
        else:
            held = (
                f"edible food {eat_txt} (critical), {who}, "
                f"no butcher's shop and no verified workshop "
                f"site on hand — the slaughter route is held "
                f"until a site is derived")
            out.append(_decision(
                1, "slaughter held: no butcher site", held,
                "log", {"message": held},
                "food:slaughter:held"))
    return out
