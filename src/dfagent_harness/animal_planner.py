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


def _count_active_jobs(summary: dict[str, Any],
                       job_type: str) -> int:
    """Queued jobs that can still dispatch (not suspended).

    A suspended stale job stays listed forever (removeJob
    does not remove an unclaimed job, VG-21) — counting it
    as in-flight blocks the route permanently (R2-21
    remainder3 live: two suspended MakePotashFromLye
    experiment jobs silenced the lye route)."""
    jobs = summary.get("jobs")
    if not isinstance(jobs, list):
        return 0
    return sum(1 for j in jobs
               if isinstance(j, dict)
               and j.get("type") == job_type
               and j.get("suspend") is not True
               and j.get("suspended") is not True)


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


def _labor_decision(summary: dict[str, Any], labor: str,
                    priority: int, reason: str,
                    ) -> Optional[dict[str, Any]]:
    """Enable ``labor`` on one sane citizen when no known
    holder exists, else None. Lite collects carry no labors
    field at all (live 2026-12-13: citizen_list entries
    without "labors" — the MILK toggle never fired and the
    milk jobs sat unclaimed), so unknown labors read as no
    known holder: enabling the labor on one citizen is
    harmless if he already holds it, and the alternative is
    a job nobody works. Insane citizens count as no holder
    and are never picked (LP-21)."""
    from .moods import is_insane
    raw = summary.get("citizen_list")
    citizens = [c for c in raw if isinstance(c, dict)
                and _is_int(c.get("id"))] \
        if isinstance(raw, list) else []
    def _holds(c):
        labors = c.get("labors")
        return isinstance(labors, list) and labor in labors
    if not citizens or any(
            _holds(c) and not is_insane(c) for c in citizens):
        return None
    pick = next((c for c in citizens
                 if not _holds(c) and not is_insane(c)), None)
    if pick is None:
        return None
    return _decision(
        priority, f"enable {labor}", reason,
        "labor_toggle",
        {"unit": pick["id"], "labor": labor, "on": True},
        f"labor:{labor}:{pick['id']}")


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
    * Cheese: milk known in stock converts at a built
      farmer's workshop at any food level (one job per
      container, MAKE_CHEESE labor enabled beside it).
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
    # Cheese conversion reads only the summary (milk in stock
    # can be traded in with no herd at all), so an empty herd
    # is silence only when there is also no milk to convert.
    _milk = summary.get("milk_units")
    if not rows and not (_is_int(_milk) and _milk >= 1):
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

    # Shear (R2-21 remainder): wool is clothing thread; a
    # shear-ready animal at a built farmer's workshop queues
    # regardless of food level (P3 — below survival, above
    # expansion), one job per ready animal capped at 2. No
    # shop: the milk route below builds it at critical; at
    # warn with shear-ready stock the same build fires.
    shear_ready = sorted(
        a["id"] for a in rows if a.get("shear_ready") is True
        and _is_int(a.get("id")))
    farmers_built = _built_workshop(summary, "Farmers")
    if shear_ready and farmers_built is not None:
        if _count_jobs(summary, "ShearCreature") == 0:
            out.append(_decision(
                3, "shear the ready animals",
                f"{len(shear_ready)} animal(s) shear-ready "
                f"(unit ids {shear_ready}) — wool thread at "
                f"farmer's workshop #{farmers_built['id']} "
                f"(SHEARER labor)",
                "queue_job",
                {"building_id": farmers_built["id"],
                 "job": "shear_creature",
                 "count": min(2, len(shear_ready))},
                "food:shear"))

    # Eggs (R2-21 remainder): a layer with no nest box lays
    # nothing. Boxes short of layers: place a stocked nest
    # box item on a verified site, else make one at a built
    # craftsdwarf's (1 wood), else held log at food warn+.
    egg_layers = sorted(
        a["id"] for a in rows if a.get("egg_layer") is True
        and _is_int(a.get("id")))
    if egg_layers:
        # Built furniture stage is 1 (live NestBox #11);
        # stage 0 is still under construction.
        boxes = [b for b in _animals._rows(animals,
                                           "nest_boxes")
                 if b.get("stage") is None
                 or (_is_int(b.get("stage"))
                     and b["stage"] >= 1)]
        pending_boxes = [b for b in _animals._rows(
            animals, "nest_boxes")
            if b.get("stage") == 0]
        if len(boxes) + len(pending_boxes) < len(egg_layers):
            nest_items = summary.get("nest_box_units")
            site = _first_free_site(workshop_sites, claimed)
            crafts = _built_workshop(summary, "Craftsdwarfs")
            if _is_int(nest_items) and nest_items >= 1 \
                    and site is not None:
                out.append(_decision(
                    2 if (eat_crit or eat_warn) else 3,
                    "place a nest box for the egg-layers",
                    f"{len(egg_layers)} egg-layer(s) (unit ids "
                    f"{egg_layers}) but {len(boxes)} built "
                    f"nest box(es) — a layer with no box lays "
                    f"nothing; {nest_items} nest box item(s) "
                    f"in stock, verified site {list(site)}",
                    "build_furniture",
                    {"kind": "NestBox", "pos": list(site)},
                    "food:nest-box"))
                _claim(site)
            elif crafts is not None \
                    and _count_jobs(summary, "MakeTool") == 0:
                wood = summary.get("wood")
                if _is_int(wood) and wood >= 1:
                    out.append(_decision(
                        2 if (eat_crit or eat_warn) else 3,
                        "make a nest box for the egg-layers",
                        f"{len(egg_layers)} egg-layer(s) "
                        f"(unit ids {egg_layers}) but "
                        f"{len(boxes)} built nest box(es) and "
                        f"no nest box item in stock — make one "
                        f"at craftsdwarf's workshop "
                        f"#{crafts['id']} (1 wood), then place "
                        f"it (build_furniture kind=NestBox)",
                        "queue_job",
                        {"building_id": crafts["id"],
                         "job": "make_nest_box", "count": 1},
                        "food:nest-box-make"))
            elif eat_crit or eat_warn:
                held = (
                    f"edible food {eat_txt}, "
                    f"{len(egg_layers)} egg-layer(s) (unit ids "
                    f"{egg_layers}) with {len(boxes)} built "
                    f"nest box(es), no nest box item, and no "
                    f"built craftsdwarf's workshop or verified "
                    f"site on hand — the egg route is held")
                out.append(_decision(
                    2, "eggs held: no nest box route", held,
                    "log", {"message": held},
                    "food:nest-box:held"))

    # Gelding queue: only animals already marked (the planner
    # never marks — gelding is irreversible and the breeding
    # call is the model's); a marked animal + built farmer's
    # workshop + no queued GeldAnimal job queues it.
    marked_gelding = sorted(
        a["id"] for a in rows
        if a.get("marked_gelding") is True
        and _is_int(a.get("id")))
    if marked_gelding and farmers_built is not None \
            and _count_jobs(summary, "GeldAnimal") == 0:
        out.append(_decision(
            3, "geld the marked animal",
            f"animal(s) {marked_gelding} marked for gelding "
            f"with no geld job queued — queue it at farmer's "
            f"workshop #{farmers_built['id']} (GELD labor)",
            "queue_job",
            {"building_id": farmers_built["id"],
             "job": "geld_animal", "count": 1},
            "food:geld"))

    # Training (R2-21 remainder2): war-train surplus adult
    # trainable animals (breeding female kept untrained —
    # animals.training_candidates). The job only fires with
    # the animal pastured or in an animal_training zone
    # (live 2026-12-13: unpastured dog sat untrained,
    # pastured dog became TRAINED_WAR), so an unpastured
    # candidate with no training zone is pastured first
    # (room-checked), else a 3x3 training zone is created on
    # a verified site. P3: defense preparation, below
    # survival. Taming a caged wild animal rides the same
    # zone: assign mode=tame when a zone exists.
    training_zones = [z for z in _animals._rows(
        animals, "training_zones")
        if z.get("active") is True and _is_int(z.get("id"))]
    candidates = _animals.training_candidates(animals)
    if candidates:
        cand = candidates[0]
        if cand.get("pasture") is not None or training_zones:
            out.append(_decision(
                3, f"war-train the {_name(cand)}",
                f"{_name(cand)} is an adult trainable animal "
                f"(breeding female kept untrained) "
                + (f"pastured in zone #{cand['pasture']}"
                   if cand.get("pasture") is not None
                   else f"with animal training zone "
                        f"#{training_zones[0]['id']} standing")
                + " — assign war training (ANIMALTRAIN "
                  "labor); a war animal is stronger and buys "
                  "dwarves time to escape",
                "assign_training",
                {"unit_id": cand["id"], "mode": "war"},
                f"food:train-war:{cand['id']}"))
        else:
            zone_id = _animals.pasture_choice(animals, cand)
            site = _first_free_site(workshop_sites, claimed)
            if zone_id is not None:
                out.append(_decision(
                    3, f"pasture the {_name(cand)} for "
                       f"training",
                    f"{_name(cand)} is trainable but neither "
                    f"pastured nor in a training zone, so a "
                    f"war-training assignment would never "
                    f"fire; pasture zone #{zone_id} has room",
                    "assign_pasture",
                    {"unit_id": cand["id"],
                     "building_id": zone_id},
                    f"food:train-pasture:{cand['id']}"))
            elif site is not None:
                out.append(_decision(
                    3, "create an animal training zone",
                    f"{_name(cand)} is trainable but neither "
                    f"pastured nor in a training zone and no "
                    f"pasture has room; verified site "
                    f"{list(site)} for a 3x3 animal_training "
                    f"zone (war training and taming both need "
                    f"one, ANIMALTRAIN labor)",
                    "create_zone",
                    {"zone_type": "animal_training",
                     "pos": list(site), "width": 3,
                     "height": 3},
                    "food:training-zone"))
                _claim(site)
    # Guard post (R2-21 work/restraint): an empty non-jail
    # restraint standing in the fort is a deliberate guard
    # post; a trained animal with no owner and no post fills
    # it (reversible — unassign_restraint). The planner never
    # assigns a work animal: that is irreversible and the
    # animal follows its owner into danger, so it stays a
    # model decision (guidance names it).
    # Reachable posts only when reach is known: a restraint
    # no citizen can walk to never draws the haul job, so
    # posting there re-fires forever and chains nothing
    # (chain #25, ~60k ticks). Unknown reach (old collect)
    # stays eligible; known-reachable sorts first.
    empty_restraints = sorted(
        (r for r in _animals._rows(animals, "restraints")
         if _is_int(r.get("id")) and not r.get("assigned")
         and r.get("jail") is not True
         and r.get("reachable") is not False
         and (r.get("stage") is None
              or (_is_int(r.get("stage"))
                  and r["stage"] >= 1))),
        key=lambda r: (r.get("reachable") is not True,
                       r["id"]))
    if empty_restraints:
        guard = next(
            (a for a in sorted(
                rows, key=lambda a: a.get("id") or 0)
             if _is_int(a.get("id"))
             and a.get("owner") is None
             and a.get("restraint") is None
             and a.get("caged") is not True
             and a.get("chained") is not True
             and a.get("profession") in (
                 "TRAINED_WAR", "TRAINED_HUNTER")), None)
        if guard is not None:
            out.append(_decision(
                3, f"post the {_name(guard)} on guard duty",
                f"{_name(guard)} is trained with no owner and "
                f"restraint #{empty_restraints[0]['id']} "
                f"stands empty — assign_restraint posts it as "
                f"a guard (spots ambushers/thieves, cannot "
                f"wander; reversible)",
                "assign_restraint",
                {"unit_id": guard["id"],
                 "building_id": empty_restraints[0]["id"]},
                f"food:guard:{guard['id']}"))

    wild_tamable = [w for w in _animals._rows(
        animals, "wild_caged")
        if w.get("tamable") is True
        and w.get("training_mode") is None
        and _is_int(w.get("id"))]
    if wild_tamable and training_zones:
        wild = wild_tamable[0]
        out.append(_decision(
            3, f"tame the caged {str(wild.get('race', '')).lower()}",
            f"caged wild {str(wild.get('race', '')).lower()} "
            f"unit_{wild['id']} is tamable and animal "
            f"training zone #{training_zones[0]['id']} stands "
            f"— assign taming (ANIMALTRAIN labor; the trainer "
            f"brings food to the cage)",
            "assign_training",
            {"unit_id": wild["id"], "mode": "tame"},
            f"food:tame:{wild['id']}"))

    # ANIMALTRAIN hands (R2-21 remainder2): a training /
    # taming assignment with no holder sits unworked.
    # Gated on an actual candidate / caged wild animal —
    # an unconditional labor want fired in every hungry
    # fort with no trainable animal at all (suite
    # 2026-12-13). Insane citizens count as no holder and
    # are never picked (LP-21).
    if candidates or wild_tamable:
        from .moods import is_insane
        citizens = [c for c in summary.get("citizen_list", [])
                    if isinstance(c, dict)
                    and isinstance(c.get("labors"), list)
                    and _is_int(c.get("id"))]
        holders = [c for c in citizens
                   if "ANIMALTRAIN" in c["labors"]
                   and not is_insane(c)]
        if not holders:
            pick = next((c for c in citizens
                         if "ANIMALTRAIN" not in c["labors"]
                         and not is_insane(c)), None)
            if pick is not None:
                out.append(_decision(
                    3, "enable ANIMALTRAIN",
                    "a trainable / caged wild animal waits "
                    "but no citizen holds ANIMALTRAIN — "
                    "the training assignment would sit "
                    "unworked",
                    "labor_toggle",
                    {"unit": pick["id"],
                     "labor": "ANIMALTRAIN", "on": True},
                    f"labor:ANIMALTRAIN:{pick['id']}"))

    # Clutch forbidding (R2-21 remainder2): a small poultry
    # flock with a male present breeds instead of eating
    # every clutch — forbid a clutch in the box so it can
    # hatch. Never at food critical (eggs are food then),
    # never when the race is already numerous.
    if not eat_crit:
        layers_by_race: dict[str, list[dict[str, Any]]] = {}
        for a in rows:
            if a.get("egg_layer") is True and isinstance(
                    a.get("race"), str):
                layers_by_race.setdefault(
                    a["race"], []).append(a)
        breed_races = {
            race for race, herd in layers_by_race.items()
            if len(herd) <= 4
            and any(a.get("sex") == 1 for a in rows
                    if a.get("race") == race)}
        if breed_races:
            for box in _animals._rows(animals, "nest_boxes"):
                eggs = box.get("eggs")
                forbidden = box.get("eggs_forbidden") or 0
                if (_is_int(box.get("id")) and _is_int(eggs)
                        and eggs > 0
                        and _is_int(forbidden)
                        and forbidden < eggs
                        and (box.get("stage") is None
                             or (_is_int(box.get("stage"))
                                 and box["stage"] >= 1))):
                    out.append(_decision(
                        3, "forbid the clutch to hatch",
                        f"nest box #{box['id']} holds {eggs} "
                        f"egg(s) ({forbidden} forbidden) and "
                        f"the {sorted(breed_races)} flock is "
                        f"small with a male present — forbid "
                        f"the clutch so haulers leave it to "
                        f"hatch instead of collecting it for "
                        f"food",
                        "forbid_clutch",
                        {"building_id": box["id"],
                         "enable": True},
                        f"food:clutch:{box['id']}"))
                    break

    # Cheese (R2-21 milk-completion): milk in a bucket is not
    # a meal and ties the bucket up; one MakeCheese manager
    # order at a farmer's workshop converts the whole
    # container into
    # cheese (edible, cookable) and frees the bucket. Fires
    # at any food level (P3, P1 when critical) whenever milk
    # is known in stock — the milk route above only queues
    # milking at warn/critical, so without this leg a bucket
    # of milk sat forever (the remainder3 completion gap).
    # No shop + critical + a site builds the shop, same goal
    # key as the milk build so the two never double-build.
    milk_units = summary.get("milk_units")
    if _is_int(milk_units) and milk_units >= 1:
        farmers = _built_workshop(summary, "Farmers")
        if farmers is not None:
            labor = _labor_decision(
                summary, "MAKE_CHEESE",
                1 if eat_crit else 3,
                f"{milk_units} unit(s) of milk in stock but "
                f"no citizen holds MAKE_CHEESE — the cheese "
                f"job would sit unworked")
            if labor is not None:
                out.append(labor)
            pending_cheese = sum(
                o["amount_left"] for o in
                summary.get("manager_orders") or []
                if isinstance(o, dict)
                and str(o.get("job_type_name", "")).lower()
                == "makecheese"
                and _is_int(o.get("amount_left")))
            if (pending_cheese == 0
                    and _count_active_jobs(
                        summary, "MakeCheese") == 0):
                out.append(_decision(
                    1 if eat_crit else 3,
                    "make cheese from the milk",
                    f"{milk_units} unit(s) of milk in stock — "
                    f"order cheese at farmer's workshop "
                    f"#{farmers['id']} (MAKE_CHEESE labor; one "
                    f"order converts the whole container and "
                    f"frees the bucket; manager order — the "
                    f"direct job cancels live)",
                    "manager_order_create",
                    {"job_type": "MakeCheese", "amount": 1},
                    "food:cheese"))
        elif eat_crit and not _pending_workshop(
                summary, "Farmers"):
            site = _first_free_site(workshop_sites, claimed)
            if site is not None:
                out.append(_decision(
                    2, "build a farmer's workshop "
                       "(cheese route)",
                    f"edible food {eat_txt} (critical) and "
                    f"{milk_units} unit(s) of milk in stock "
                    f"but no farmer's workshop to make cheese "
                    f"at",
                    "build_workshop",
                    {"kind": "farmers", "pos": list(site)},
                    "food:farmers"))
                _claim(site)

    if not (eat_crit or eat_warn):
        return out
    milk_ready = sorted(
        a["id"] for a in rows if a.get("milk_ready") is True
        and _is_int(a.get("id")))
    if milk_ready:
        farmers = _built_workshop(summary, "Farmers")
        # Milk completion gates (R2-21 remainder3): the job
        # needs an empty bucket and a MILK holder or it sits /
        # cancels naming the bucket (animal-planner leg:
        # queued, never completed). Known-zero buckets make
        # a bucket first instead of queueing a doomed milk;
        # no MILK holder enables the labor beside the queue.
        # Unknown bucket stock (old collect) queues as before.
        buckets = summary.get("bucket_units")
        milk_blocked = False
        if farmers is not None and buckets == 0 \
                and _is_int(buckets):
            carpenters = _built_workshop(summary, "Carpenters")
            wood = summary.get("wood")
            if (carpenters is not None and _is_int(wood)
                    and wood >= 1
                    and _count_jobs(summary, "MakeBucket") == 0):
                out.append(_decision(
                    1 if eat_crit else 3,
                    "make a bucket (milk route)",
                    f"edible food {eat_txt} and "
                    f"{len(milk_ready)} animal(s) milk-ready "
                    f"(unit ids {milk_ready}) but no empty "
                    f"bucket — a milk job without one cancels; "
                    f"make one at carpenter's workshop "
                    f"#{carpenters['id']} (1 wood)",
                    "queue_job",
                    {"building_id": carpenters["id"],
                     "job": "make_bucket", "count": 1},
                    "food:milk-bucket"))
            milk_blocked = True
        if farmers is not None and not milk_blocked:
            labor = _labor_decision(
                summary, "MILK", 1 if eat_crit else 3,
                f"{len(milk_ready)} animal(s) milk-ready "
                f"(unit ids {milk_ready}) but no citizen "
                f"holds MILK — the milk job would sit "
                f"unworked")
            if labor is not None:
                out.append(labor)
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
        elif farmers is None and (eat_crit or shear_ready) \
                and not _pending_workshop(summary, "Farmers"):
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


def fertilizer_decisions(summary: dict[str, Any],
                         workshop_sites: Any, claimed: set,
                         eat_crit: bool, eat_warn: bool,
                         eat_txt: str,
                         manager: Any = None
                         ) -> list[dict[str, Any]]:
    """Rule 2b3b: potash fertilizer for farm plots.

    A built plot with a crop set this season, seasonal
    fertilize off, and current < max fertilization gets the
    flag set when potash is in stock (P3; P2 at food
    warn/critical — yield is food). No potash but ash + a
    built ashery queues make_potash_from_ash (the ash route
    never touches lye, so the soap allocation is untouched);
    no ash but surplus lye (>= 2 buckets, one kept for soap)
    orders MakePotashFromLye instead (R2-21 remainder3 —
    manager order, never queue_job: the direct job is
    disproved live, every job_item shape cancelled or
    vanished; the order completed lye 3->2 potash 0->1).
    No manager (manager=False) or a pending order is
    silence — the appoint rule is the surfaced step;
    ash + no ashery + food warn/critical + a verified site
    builds the ashery (P2, needs blocks — the build action
    fail-fasts naming them). Unknown potash/ash (old collect)
    is silence, never a guessed stock.
    """
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return []
    plots = [b for b in buildings if isinstance(b, dict)
             and b.get("type") == "FarmPlot"
             and b.get("construction_stage") in (None, 3)
             and _is_int(b.get("id"))
             and b.get("seasonal_fertilize") is False
             and _is_int(b.get("crop_index"))
             and b["crop_index"] >= 0
             and _is_int(b.get("current_fertilization"))
             and _is_int(b.get("max_fertilization"))
             and b["current_fertilization"]
             < b["max_fertilization"]]
    if not plots:
        return []
    plot = min(plots, key=lambda b: b["id"])
    tiles = None
    if all(_is_int(plot.get(k)) for k in ("x1", "x2", "y1", "y2")):
        tiles = ((plot["x2"] - plot["x1"] + 1)
                 * (plot["y2"] - plot["y1"] + 1))
    cost = tiles // 4 + 1 if tiles else None
    potash = summary.get("potash_units")
    if _is_int(potash) and potash >= 1:
        return [_decision(
            2 if (eat_crit or eat_warn) else 3,
            f"fertilize farm plot #{plot['id']}",
            f"farm plot #{plot['id']} has a crop set, "
            f"seasonal fertilize off, fertilization "
            f"{plot['current_fertilization']}/"
            f"{plot['max_fertilization']}, and {potash} "
            f"potash bar(s) in stock"
            + (f" ({cost} per season for {tiles} tiles)"
               if cost else "")
            + " — fertilized tiles yield larger stacks",
            "set_fertilize",
            {"building_id": plot["id"], "enable": True},
            f"food:fertilize:{plot['id']}")]
    ash = summary.get("ash_units")
    ashery = _built_workshop(summary, "Ashery")
    # Lye route (R2-21 remainder3): no ash for the direct
    # route but surplus lye in stock — one lye bucket stays
    # for soap, only the surplus makes potash
    # (MakePotashFromLye 189, live proof
    # proof/r2-21-remainder3). Ash present prefers the ash
    # route below (lye is the soap chain's stock).
    lye = summary.get("lye_units")
    pending_lye_order = sum(
        o["amount_left"] for o in
        summary.get("manager_orders") or []
        if isinstance(o, dict)
        and str(o.get("job_type_name", "")).lower()
        == "makepotashfromlye"
        and _is_int(o.get("amount_left")))
    if (not (_is_int(ash) and ash >= 1)
            and _is_int(lye) and lye >= 2
            and ashery is not None
            and manager is not False
            and pending_lye_order == 0
            and _count_active_jobs(
                summary, "MakePotashFromLye") == 0):
        return [_decision(
            3, "make potash from lye",
            f"farm plot #{plot['id']} is unfertilized, no "
            f"potash or ash in stock, but {lye} bucket(s) of "
            f"lye on hand and ashery #{ashery['id']} built — "
            f"order potash from the surplus lye (one bucket "
            f"stays for soap; POTASH_MAKING labor; manager "
            f"order — the direct job is disproved live)",
            "manager_order_create",
            {"job_type": "MakePotashFromLye",
             "amount": min(lye - 1, cost or 1)},
            "food:potash-lye")]
    if not (_is_int(ash) and ash >= 1):
        return []
    if ashery is not None:
        if _count_active_jobs(
                summary, "MakePotashFromAsh") == 0:
            return [_decision(
                3, "make potash from ash",
                f"farm plot #{plot['id']} is unfertilized, no "
                f"potash in stock, {ash} ash bar(s) on hand "
                f"and ashery #{ashery['id']} built — make "
                f"potash (POTASH_MAKING labor; the ash route "
                f"leaves lye for soap)",
                "queue_job",
                {"building_id": ashery["id"],
                 "job": "make_potash_from_ash",
                 "count": min(ash, cost or 1)},
                "food:potash")]
        return []
    if (eat_crit or eat_warn) and not _pending_workshop(
            summary, "Ashery"):
        site = _first_free_site(workshop_sites, set(claimed))
        if site is not None:
            return [_decision(
                2, "build an ashery (potash route)",
                f"edible food {eat_txt}, farm plot "
                f"#{plot['id']} unfertilized, {ash} ash "
                f"bar(s) on hand and no ashery to make potash "
                f"in (build needs blocks)",
                "build_workshop",
                {"kind": "ashery", "pos": list(site)},
                "food:ashery")]
    return []
