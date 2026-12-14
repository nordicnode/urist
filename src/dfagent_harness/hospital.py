"""Hospital/healthcare (R2-11, harness-level).

The gap register's R2-11 entry reads "Hospital/healthcare — zone-name
strings only": the harness knew the word ``hospital`` (it is a
``ZONE_KINDS`` entry and ``create_zone`` can make one, verified live
2026-11-26) and nothing else. This module is the pure half of the
hospital: zone planning, patient triage, healthcare staffing, and
supply tracking, all over the observe state the harness already
collects. No DFHack/RPC calls live here and no harness imports — the
daemon calls it and acts on the verdict; the wiring lives in
docs/integrations/INTEGRATION-R2-11.md (the coordinator does it at merge time).

Facts (DF wiki "Health care" page, read 2026-11-28; runtime enum
``tests/fixtures/runtime-enums-0.47.05-r8.json``):

* A hospital uses the beds, tables, traction benches, and chests
  built inside its zone. It requisitions thread, cloth, splints,
  crutches, plaster powder (casts), buckets, and soap for medical
  use.
* Four doctoring occupations: diagnosis, surgery, setting bones,
  and "doctor" (all of the above). A chief medical dwarf (appointed
  noble) instructs them. Doctors treat a patient ONLY after a
  diagnostician has prescribed the treatment; without a diagnosis
  patients cannot be treated and occupy the hospital until they
  die.
* Suturing and wound dressing are orderly work; their quality is
  not affected by skill. The ``RECOVER_WOUNDED`` labor carries an
  injured dwarf to a hospital zone (or the nearest unoccupied bed);
  it is an extremely low-priority task in the game.
* Surgery happens on a table (at least one, next to the beds);
  several dwarves may share one table. A traction bench (mechanic's
  workshop: table + mechanism + rope/chain) immobilizes one dwarf
  with compound fractures at a time. Splints (1 wood at the
  carpenter's, or 3 metal bars at the forge) immobilize a limb but
  the dwarf cannot leave the hospital until healed; a plaster cast
  (gypsum powder + bucket + cloth + water) is better because the
  dwarf can leave and resume duties.
* Soap lowers infection chances and cleans wounds. Crutches let a
  dwarf walk with disabled legs.
* Wound classes: internal organs (surgeon, tables/traction),
  bones (bone doctor; thread+cloth for minor fractures, splints or
  casts, traction for compound), skin/muscle (suturer, thread+cloth;
  the wound keeps bleeding until sutured), closed wounds (wound
  dresser).

Honest limits of this module (the observe state is the bound):

* Wounds arrive as ``{"id": int, "parts": int}`` only (units.lua).
  There is no wound type, body part, bleeding flag, or infection
  flag in the observe state. Triage severity is therefore a
  heuristic over wound count and total parts affected — more parts
  and more wounds is worse — and every treatment it names is a
  *possibility pending diagnosis*, never a prescription. The live
  proof should tune the thresholds; a Lua extension emitting wound
  detail (body part, type, bleeding) is named in
  docs/integrations/INTEGRATION-R2-11.md as the follow-up that would make triage
  exact.
* The buildings section carries the zone kind since R2-11's
  buildings.lua extension (``zone_kind`` on Civzone entries), and
  :func:`hospital_summary` derives the zones list from the
  buildings list when the caller passes none. ``assess_hospital``
  still takes an explicit ``zones`` list; without any zones list
  or zone-kind field it reports hospital presence as ``None``
  (unknown, never a false negative).
* The stocks section does not break powder down by material, so
  plaster-powder stock is ``None`` (unknown) unless the caller
  passes ``plaster_powder_units`` explicitly. Water is map state,
  not stocks, so water on hand is ``None`` too.
* The 0.47.05 runtime enum has no feed-patients labor token (the
  wiki's "Feed patients/prisoners" is a v50 work detail; the
  closest 0.47.05 labor is ``FEED_WATER_CIVILIANS``, which is
  giving water to thirsty civilians, not patients). Patient
  feeding is therefore not staffable by labor here — a finding,
  not an omission.

A treatment that commits a dwarf to surgery is never auto-executed
by this module (it executes nothing — it is pure logic) and
``propose_treatment`` marks surgery proposals
``requires_model_decision: True``. Diagnosis, bone setting,
suturing, and dressing are routine jobs the daemon may queue once
a diagnosis exists.
"""

from __future__ import annotations

from typing import Any

#: Healthcare roles. Labor and skill names are the 0.47.05 runtime
#: enum tokens (``tests/fixtures/runtime-enums-0.47.05-r8.json``:
#: unit_labors DIAGNOSE/SURGERY/BONE_SETTING/SUTURING/
#: DRESSING_WOUNDS/RECOVER_WOUNDED; job_skills DIAGNOSE/SURGERY/
#: SET_BONE/SUTURE/DRESS_WOUNDS). ``skill`` is None where the role
#: has no corresponding skill.
HEALTHCARE_ROLES: dict[str, dict[str, Any]] = {
    "diagnostician": {
        "labor": "DIAGNOSE",
        "skill": "DIAGNOSE",
        "orderly": False,
        "minimum": 1,
        "why": "Without a diagnosis no patient can be treated.",
    },
    "surgeon": {
        "labor": "SURGERY",
        "skill": "SURGERY",
        "orderly": False,
        "minimum": 1,
        "why": "Repairs internal-organ damage and infected wounds.",
    },
    "bone_doctor": {
        "labor": "BONE_SETTING",
        "skill": "SET_BONE",
        "orderly": False,
        "minimum": 1,
        "why": "Sets fractures; splints, casts, and traction benches.",
    },
    "suturer": {
        "labor": "SUTURING",
        "skill": "SUTURE",
        "orderly": True,
        "minimum": 1,
        "why": "Stops serious bleeding. Orderly work: skill does "
               "not affect quality.",
    },
    "wound_dresser": {
        "labor": "DRESSING_WOUNDS",
        "skill": "DRESS_WOUNDS",
        "orderly": True,
        "minimum": 1,
        "why": "Finalizes closed wounds for healing. Orderly work: "
               "skill does not affect quality.",
    },
    "recoverer": {
        "labor": "RECOVER_WOUNDED",
        "skill": None,
        "orderly": True,
        "minimum": 1,
        "why": "Carries wounded dwarves to the hospital. Low "
               "priority in the game, so coverage matters.",
    },
}

#: Furniture a hospital needs, with the building_type names
#: buildings.lua emits (case-insensitive match; "Box" counts as a
#: container alongside "Chest"). Spellings verified live
#: 2026-12-14: building_type Box (not Chest) and
#: TractionBench; item types BOX and TRACTION_BENCH.
HOSPITAL_FURNITURE: dict[str, dict[str, Any]] = {
    "bed": {
        "types": {"bed"},
        "why": "Hospital beds: injured dwarves go here to recuperate.",
    },
    "table": {
        "types": {"table"},
        "why": "Surgery happens on a table, next to the beds.",
    },
    "traction_bench": {
        "types": {"tractionbench", "traction_bench"},
        "why": "Immobilizes one dwarf with compound fractures.",
    },
    "chest": {
        "types": {"chest", "box"},
        "why": "Stores medical supplies reserved for hospital use.",
    },
}

#: Supplies the hospital requisitions (wiki "Health care"). ``need``
#: is computed per patient load in :func:`supply_status`; ``None``
#: means the need cannot be derived from the observe state.
SUPPLIES: tuple[str, ...] = (
    "thread",
    "cloth",
    "soap",
    "splint",
    "crutch",
    "plaster_powder",
    "bucket",
    "water",
)

#: Triage severity thresholds over (wound_count, total_parts).
#: A track choice, not a game fact — the observe state carries no
#: wound type or bleeding flag, so more wounds and more affected
#: parts is the only severity signal. Live proof should tune these.
CRITICAL_WOUNDS = 3
CRITICAL_PARTS = 5
SERIOUS_WOUNDS = 2
SERIOUS_PARTS = 3


def _require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a dict, got "
                         f"{type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list, got "
                         f"{type(value).__name__}")
    return value


def _require_pos(pos: Any) -> tuple[int, int, int]:
    if (not isinstance(pos, (list, tuple)) or len(pos) != 3
            or not all(isinstance(v, int) and not isinstance(v, bool)
                       for v in pos)):
        raise ValueError(f"pos must be 3 ints, got {pos!r}")
    return (pos[0], pos[1], pos[2])


def _require_count(value: Any, what: str) -> int:
    if (not isinstance(value, int) or isinstance(value, bool)
            or value < 0):
        raise ValueError(f"{what} must be a non-negative int, "
                         f"got {value!r}")
    return value


def _as_int(value: Any) -> int | None:
    """An int from a loose value, or None when it is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _wound_totals(citizen: dict[str, Any]) -> tuple[int, int]:
    """(wound_count, total_parts) for one citizen record.

    Prefers the ``wounds`` list (``{"id", "parts"}`` per wound);
    falls back to ``wound_count`` when the list is absent. A wound
    dict without an int ``parts`` counts as one part.
    """
    wounds = citizen.get("wounds")
    if isinstance(wounds, list):
        parts = 0
        for w in wounds:
            if isinstance(w, dict):
                p = w.get("parts")
                parts += p if isinstance(p, int) and p >= 0 else 1
            else:
                parts += 1
        return len(wounds), parts
    count = _as_int(citizen.get("wound_count"))
    return (count if count is not None else 0), 0


def severity_for(wound_count: int, total_parts: int) -> str:
    """Triage severity from wound count and total parts affected.

    ``critical``: 3+ wounds or 5+ parts. ``serious``: 2+ wounds or
    3+ parts. Otherwise ``minor``. Heuristic — see the module
    docstring; the live proof should tune these thresholds.
    """
    if wound_count >= CRITICAL_WOUNDS or total_parts >= CRITICAL_PARTS:
        return "critical"
    if wound_count >= SERIOUS_WOUNDS or total_parts >= SERIOUS_PARTS:
        return "serious"
    return "minor"


def plan_hospital(pos: Any, width: int = 5, height: int = 5, *,
                  patients: int = 0, serious: int = 0,
                  critical: int = 0) -> dict[str, Any]:
    """Plan a hospital zone: the ``create_zone`` call plus what it
    needs inside it.

    ``pos`` is the zone's corner (3 ints); ``width``/``height`` use
    the same 1..31 bounds as ``actions.create_zone``. ``patients``
    is the expected patient load (0 plans a hospital ready for the
    first casualty); ``serious``/``critical`` are the severe-patient
    counts, which drive traction benches and splints.

    Furniture needs (wiki "Health care"): one bed per patient
    (minimum 1 — an empty hospital still wants a bed ready), one
    table for surgery, one traction bench plus one per three severe
    patients (a bench holds one dwarf at a time), two chests for
    supplies. Returns the zone args and the furniture/supply
    checklists; nothing is built here.
    """
    pos = _require_pos(pos)
    if (not isinstance(width, int) or isinstance(width, bool)
            or not 1 <= width <= 31):
        raise ValueError(f"width must be an int 1..31, got {width!r}")
    if (not isinstance(height, int) or isinstance(height, bool)
            or not 1 <= height <= 31):
        raise ValueError(f"height must be an int 1..31, got {height!r}")
    patients = _require_count(patients, "patients")
    serious = _require_count(serious, "serious")
    critical = _require_count(critical, "critical")
    severe = serious + critical
    furniture = {
        "bed": {"need": max(1, patients),
                "why": HOSPITAL_FURNITURE["bed"]["why"]},
        "table": {"need": 1,
                  "why": HOSPITAL_FURNITURE["table"]["why"]},
        "traction_bench": {"need": 1 + severe // 3,
                           "why": HOSPITAL_FURNITURE[
                               "traction_bench"]["why"]},
        "chest": {"need": 2,
                  "why": HOSPITAL_FURNITURE["chest"]["why"]},
    }
    supplies = _supply_needs(patients, severe)
    return {
        "zone": {"zone_type": "hospital", "pos": list(pos),
                 "width": width, "height": height},
        "furniture": furniture,
        "supplies": supplies,
        "note": ("Zone creation itself is actions.create_zone with "
                 "zone_type 'hospital' (verified live 2026-11-26). "
                 "Furniture is built inside the zone with "
                 "build_furniture; supplies are requisitioned by the "
                 "hospital once the zone exists."),
    }


def _supply_needs(patients: int, severe: int) -> dict[str, dict[str, Any]]:
    """Supply needs per patient load. ``need`` is None where the
    observe state cannot derive it (see the module docstring)."""
    return {
        "thread": {"need": patients,
                   "why": "Suturing: 1 thread per patient."},
        "cloth": {"need": patients,
                  "why": "Dressing and casts: 1 cloth per patient."},
        "soap": {"need": patients,
                 "why": "Wound cleaning; lowers infection chance."},
        "splint": {"need": severe,
                   "why": "Fracture immobilization for severe "
                          "patients; casts preferred when plaster "
                          "powder is available."},
        "crutch": {"need": None,
                   "why": "Leg injuries are not visible in the "
                          "observe state, so crutch need is unknown."},
        "plaster_powder": {"need": severe,
                           "why": "Casts for severe patients; a cast "
                                  "lets the dwarf leave the hospital, "
                                  "a splint does not."},
        "bucket": {"need": max(1, patients),
                   "why": "Washing and casts: 1 bucket per patient."},
        "water": {"need": patients,
                  "why": "Cleaning and casts: 1 bucket of water per "
                         "patient. Water is map state, not stocks."},
    }


def _in_rect(entry: dict[str, Any],
             rect: dict[str, Any] | None) -> bool:
    """True when a buildings-list entry lies inside ``rect``.

    ``rect`` is ``{"x1","y1","z","x2","y2"}``; with no rect every
    entry counts (fort-wide). An entry without a usable center
    counts only when no rect is given.
    """
    if rect is None:
        return True
    center = entry.get("center")
    if (not isinstance(center, (list, tuple)) or len(center) < 3
            or not all(isinstance(v, int) for v in center[:3])):
        return False
    x, y, z = center[0], center[1], center[2]
    return (rect["x1"] <= x <= rect["x2"]
            and rect["y1"] <= y <= rect["y2"]
            and z == rect["z"])


def assess_hospital(buildings: Any,
                    zones: Any = None,
                    *,
                    patients: int = 0) -> dict[str, Any]:
    """Assess the fort's hospital from the buildings section.

    ``buildings`` is the observe-state buildings section
    (``{"list": [...], "summary": [...]}``). ``zones`` is an
    optional list of ``{"id", "kind", "x1","y1","z","x2","y2"}``
    — the shape the buildings.lua extension in
    docs/integrations/INTEGRATION-R2-11.md will emit. Without it, hospital presence
    is ``None`` (unknown): the buildings list carries no zone-kind
    field, so a hospital zone is indistinguishable from a
    meeting-area zone there, and this module never reports a false
    negative.

    Furniture is counted inside the hospital rect when one is
    known, else fort-wide (flagged in ``scope``). ``missing`` lists
    furniture below the base minimum (1 bed, 1 table, 1 traction
    bench, 2 chests) for the expected ``patients`` load.
    """
    buildings = _require_dict(buildings, "buildings")
    entries = buildings.get("list") or []
    if not isinstance(entries, list):
        raise ValueError("buildings['list'] must be a list")
    patients = _require_count(patients, "patients")

    hospital_zones: list[dict[str, Any]] = []
    hospital_present: bool | None = None
    if zones is not None:
        zones = _require_list(zones, "zones")
        for z in zones:
            if not isinstance(z, dict):
                raise ValueError(f"each zone must be a dict, got {z!r}")
            kind = z.get("kind")
            if not isinstance(kind, str):
                raise ValueError(f"zone kind must be a str, got {kind!r}")
            if kind.strip().lower() == "hospital":
                hospital_zones.append(z)
        hospital_present = len(hospital_zones) > 0

    rect = None
    if hospital_zones:
        z0 = hospital_zones[0]
        try:
            rect = {"x1": int(z0["x1"]), "y1": int(z0["y1"]),
                    "z": int(z0["z"]), "x2": int(z0["x2"]),
                    "y2": int(z0["y2"])}
        except (KeyError, TypeError, ValueError):
            rect = None

    counts: dict[str, int] = {k: 0 for k in HOSPITAL_FURNITURE}
    for e in entries:
        if not isinstance(e, dict):
            continue
        etype = e.get("type")
        if not isinstance(etype, str):
            continue
        key = etype.strip().lower().replace(" ", "_")
        for name, spec in HOSPITAL_FURNITURE.items():
            if key in spec["types"] and _in_rect(e, rect):
                counts[name] += 1

    needed = {"bed": max(1, patients), "table": 1,
              "traction_bench": 1, "chest": 2}
    missing = [name for name, want in needed.items()
               if counts[name] < want]
    return {
        "hospital_present": hospital_present,
        "hospital_zones": hospital_zones,
        "civzones": sum(1 for e in entries
                        if isinstance(e, dict)
                        and e.get("type") == "Civzone"),
        "furniture": counts,
        "needed": needed,
        "missing": missing,
        "scope": ("hospital zone" if rect is not None
                  else "fort-wide (no hospital rect known)"),
        "ready": (hospital_present is True and not missing),
        "note": ("hospital_present is None when no zones list is "
                 "given: the buildings section carries no zone-kind "
                 "field. Furniture counts are fort-wide unless a "
                 "hospital rect is known."),
    }


def triage_patient(citizen: Any) -> dict[str, Any]:
    """Triage one citizen record into a patient dict.

    ``citizen`` is an observe-state citizen (``id``, ``name``,
    ``wounds`` as ``[{"id","parts"}]``, ``wound_count``). A citizen
    with no wounds returns ``{"is_patient": False}``. A patient
    carries severity (heuristic over wound count and parts — see
    the module docstring), the next step (always ``diagnose``:
    no treatment can happen without a diagnosis), and
    ``possible_treatments`` — what the wound class MIGHT need once
    diagnosed, clearly labeled as possibilities, never a
    prescription. ``may_need_immobilization`` flags severe patients
    who may need a splint, cast, or traction bench.
    """
    citizen = _require_dict(citizen, "citizen")
    name = citizen.get("name")
    if not isinstance(name, str):
        raise ValueError(f"citizen name must be a str, got {name!r}")
    unit_id = citizen.get("id")
    if not isinstance(unit_id, int) or isinstance(unit_id, bool):
        raise ValueError(f"citizen id must be an int, got {unit_id!r}")
    wound_count, total_parts = _wound_totals(citizen)
    # Healthcare request flags (units.lua health_flags, live
    # 2026-12-14): a wound alone is not a patient. The two
    # wounded citizens on r2212-zok carry syndrome wounds
    # with every rq_* flag false — no diagnosis or treatment
    # job will ever generate for them, yet wound-count triage
    # called them patients and the hospital step fired
    # forever. When the flags are present they decide: a
    # patient is a citizen the game is requesting healthcare
    # for. Absent flags (old collect) keep the wound
    # heuristic — unknown is never read as healthy.
    flags = citizen.get("health_flags")
    flag_set = ({f for f in flags if isinstance(f, str)}
                if isinstance(flags, list) else None)
    if flag_set is not None and not (
            flag_set & {"needs_healthcare", "rq_diagnosis",
                        "needs_recovery"}):
        return {"unit_id": unit_id, "name": name,
                "is_patient": False,
                "wound_count": wound_count,
                "total_parts": total_parts,
                "health_flags": sorted(flag_set)}
    if wound_count == 0 and flag_set is None:
        return {"unit_id": unit_id, "name": name,
                "is_patient": False, "wound_count": 0,
                "total_parts": 0}
    severity = severity_for(wound_count, total_parts)
    if severity == "critical":
        possible = ["surgery", "bone_setting", "suturing", "dressing"]
    elif severity == "serious":
        possible = ["bone_setting", "suturing", "dressing"]
    else:
        possible = ["dressing"]
    # Prescribed treatments from the rq_* flags, when the
    # game has already diagnosed: rq_suture -> suturing etc.
    # rq_diagnosis means diagnosis is still owed.
    prescribed = []
    if flag_set is not None:
        for flag, treatment in (
                ("rq_surgery", "surgery"),
                ("rq_setting", "bone_setting"),
                ("rq_suture", "suturing"),
                ("rq_dressing", "dressing"),
                ("rq_cleaning", "cleaning"),
                ("rq_immobilize", "immobilize"),
                ("rq_traction", "traction"),
                ("rq_crutch", "crutch")):
            if flag in flag_set:
                prescribed.append(treatment)
    needs_diagnosis = (flag_set is None
                       or "rq_diagnosis" in flag_set)
    return {
        "unit_id": unit_id,
        "name": name,
        "is_patient": True,
        "wound_count": wound_count,
        "total_parts": total_parts,
        "severity": severity,
        "next_step": ("diagnose" if needs_diagnosis
                      else (prescribed[0] if prescribed
                            else "recover")),
        "needs_diagnosis": needs_diagnosis,
        "possible_treatments": possible,
        "prescribed_treatments": prescribed,
        "health_flags": (sorted(flag_set)
                         if flag_set is not None else None),
        "may_need_immobilization": (
            severity in ("serious", "critical")
            or bool(flag_set and flag_set & {
                "rq_immobilize", "rq_traction"})),
        "note": ("Treatment is unknown until a diagnostician "
                 "prescribes it; possible_treatments is what the "
                 "severity suggests, not a prescription."
                 if needs_diagnosis else
                 "Diagnosed: prescribed_treatments is what the "
                 "game requested (rq_* health flags)."),
    }


#: Severity rank for sorting (worst first).
_SEVERITY_RANK = {"critical": 0, "serious": 1, "minor": 2}


def triage_all(citizens: Any) -> dict[str, Any]:
    """Triage every citizen record. Returns patients worst-first
    plus counts. ``needs_hospital`` is True when any patient
    exists; ``undiagnosed`` counts patients still owing a
    diagnosis (rq_diagnosis, or every patient on an old
    collect with no health flags).
    """
    citizens = _require_list(citizens, "citizens")
    patients = [triage_patient(c) for c in citizens]
    patients = [p for p in patients if p["is_patient"]]
    patients.sort(key=lambda p: (_SEVERITY_RANK[p["severity"]],
                                 -p["total_parts"],
                                 -p["wound_count"]))
    counts = {"critical": 0, "serious": 0, "minor": 0}
    for p in patients:
        counts[p["severity"]] += 1
    return {
        "patients": patients,
        "counts": counts,
        "total": len(patients),
        "undiagnosed": sum(1 for p in patients
                           if p["needs_diagnosis"]),
        "needs_hospital": len(patients) > 0,
    }


def _best_skill(citizen: dict[str, Any], skill: str) -> int | None:
    """A citizen's rating_num for ``skill``, or None when unskilled."""
    for s in citizen.get("skills") or []:
        if isinstance(s, dict) and s.get("skill") == skill:
            num = s.get("rating_num")
            if isinstance(num, int):
                return num
    return None


def staffing(citizens: Any) -> dict[str, Any]:
    """Healthcare staffing from citizen records.

    For each role in :data:`HEALTHCARE_ROLES`: who has the labor
    enabled (``labors`` list), who is best skilled (highest
    ``rating_num`` among those with the skill), whether the role
    meets its minimum, and a recommendation naming the best
    candidate when the role is uncovered. ``gaps`` lists uncovered
    roles. Citizens are read-only inputs; nothing is assigned here.
    """
    citizens = _require_list(citizens, "citizens")
    for c in citizens:
        if not isinstance(c, dict):
            raise ValueError(f"each citizen must be a dict, got {c!r}")
        if not isinstance(c.get("name"), str):
            raise ValueError(
                f"citizen name must be a str, got {c.get('name')!r}")
        cid = c.get("id")
        if not isinstance(cid, int) or isinstance(cid, bool):
            raise ValueError(f"citizen id must be an int, got {cid!r}")
    roles: dict[str, dict[str, Any]] = {}
    gaps: list[str] = []
    recommendations: list[str] = []
    for role, spec in HEALTHCARE_ROLES.items():
        labor = spec["labor"]
        skill = spec["skill"]
        assigned: list[str] = []
        best: dict[str, Any] | None = None
        for c in citizens:
            name = c.get("name") or ""
            labors = c.get("labors") or []
            if isinstance(labors, list) and labor in labors:
                assigned.append(name)
            if skill is not None:
                num = _best_skill(c, skill)
                if num is not None and (best is None
                                        or num > best["rating_num"]):
                    best = {"name": name, "rating_num": num,
                            "rating": next(
                                (s.get("rating") or ""
                                 for s in (c.get("skills") or [])
                                 if isinstance(s, dict)
                                 and s.get("skill") == skill),
                                "")}
        covered = len(assigned) >= spec["minimum"]
        if not covered:
            gaps.append(role)
            if best is not None:
                recommendations.append(
                    f"Assign {best['name']} to {role} "
                    f"(best {skill} skill, "
                    f"rating {best['rating'] or best['rating_num']}).")
            else:
                recommendations.append(
                    f"No dwarf has any {skill or labor} skill or "
                    f"labor for {role}; train one or accept the gap.")
        roles[role] = {
            "labor": labor,
            "skill": skill,
            "orderly": spec["orderly"],
            "minimum": spec["minimum"],
            "assigned": sorted(assigned),
            "assigned_count": len(assigned),
            "best": best,
            "covered": covered,
            "why": spec["why"],
        }
    return {"roles": roles, "gaps": gaps,
            "recommendations": recommendations,
            "staffed": not gaps}


def _by_type_units(items: dict[str, Any] | None,
                   item_type: str) -> int | None:
    """Units of ``item_type`` from the items section's by_type list,
    or None when the section is absent (unknown, never zero)."""
    if not isinstance(items, dict):
        return None
    by_type = items.get("by_type")
    if not isinstance(by_type, list):
        return None
    for e in by_type:
        if isinstance(e, dict) and e.get("type") == item_type:
            units = e.get("units")
            if isinstance(units, int):
                return units
    return 0


def _soap_units(stocks: dict[str, Any]) -> int | None:
    """Soap bars on hand, or None when unknown.

    Soap is a BAR item; the stocks section's ``by_material`` lists
    BAR entries with their material token, so a material containing
    "SOAP" is a soap bar. A present ``by_material`` with no soap
    entry means 0 (every BAR item is listed there); only a missing
    ``by_material`` means unknown.
    """
    by_material = stocks.get("by_material")
    if not isinstance(by_material, list):
        return None
    total = 0
    for e in by_material:
        if not isinstance(e, dict):
            continue
        if e.get("type") != "BAR":
            continue
        material = e.get("material") or ""
        if isinstance(material, str) and "SOAP" in material.upper():
            units = e.get("units")
            if isinstance(units, int):
                total += units
    return total


def supply_status(stocks: Any, items: Any = None, *,
                  patients: int = 0, serious: int = 0,
                  critical: int = 0,
                  plaster_powder_units: int | None = None
                  ) -> dict[str, Any]:
    """Hospital supply tracking: have/need/shortfall per supply.

    ``stocks`` is the observe-state stocks section
    (``cloth_units``, ``thread_units``, ``buckets``,
    ``by_material``); ``items`` is the items section
    (``by_type`` list, for splints and crutches). ``patients`` /
    ``serious`` / ``critical`` are the triage counts; needs follow
    :func:`_supply_needs`. ``plaster_powder_units`` is an explicit
    caller count — the stocks section does not break powder down by
    material, so without it plaster on hand is ``None`` (unknown).
    ``shortfall`` is ``need - have`` when both are known, else
    ``None``. A missing stocks section means every ``have`` is
    ``None`` (unknown, never zero — a failed collect must not
    invent a shortage).
    """
    if stocks is None:
        stocks = {}
    stocks = _require_dict(stocks, "stocks")
    if items is not None:
        items = _require_dict(items, "items")
    patients = _require_count(patients, "patients")
    serious = _require_count(serious, "serious")
    critical = _require_count(critical, "critical")
    if (plaster_powder_units is not None
            and (not isinstance(plaster_powder_units, int)
                 or isinstance(plaster_powder_units, bool)
                 or plaster_powder_units < 0)):
        raise ValueError("plaster_powder_units must be a "
                         f"non-negative int, got {plaster_powder_units!r}")
    severe = serious + critical
    needs = _supply_needs(patients, severe)

    def _stock_int(key: str) -> int | None:
        value = stocks.get(key)
        return value if isinstance(value, int) else None

    # Suture/bandage stock is REACHABLE stock when known
    # (RR3-1): cavern webs cannot dress a wound.
    from .thread_reach import reachable_stock
    have: dict[str, int | None] = {
        "thread": reachable_stock(stocks, "thread_units"),
        "cloth": reachable_stock(stocks, "cloth_units"),
        "soap": _soap_units(stocks),
        "splint": _by_type_units(items, "SPLINT"),
        "crutch": _by_type_units(items, "CRUTCH"),
        "plaster_powder": plaster_powder_units,
        "bucket": _stock_int("buckets"),
        "water": None,
    }
    out: dict[str, dict[str, Any]] = {}
    shortfalls: list[str] = []
    for name in SUPPLIES:
        need = needs[name]["need"]
        have_n = have[name]
        shortfall: int | None = None
        if need is not None and have_n is not None:
            shortfall = max(0, need - have_n)
            if shortfall > 0:
                shortfalls.append(name)
        out[name] = {"have": have_n, "need": need,
                     "shortfall": shortfall,
                     "why": needs[name]["why"]}
    return {"supplies": out, "shortfalls": shortfalls,
            "short": bool(shortfalls),
            "note": ("have is None where the observe state cannot "
                     "say: plaster powder (no material breakdown in "
                     "stocks) and water (map state, not stocks). "
                     "crutch need is None: leg injuries are not "
                     "visible in the observe state.")}


def propose_treatment(patient: Any) -> dict[str, Any]:
    """Propose the next treatment step for one triaged patient.

    ``patient`` is a :func:`triage_patient` output dict. An
    undiagnosed patient proposes only ``diagnose`` — no treatment
    can happen without a diagnosis, so nothing else is proposed.
    A diagnosed patient (``needs_diagnosis`` False, with
    ``diagnosed_treatments`` listing what the diagnostician
    prescribed) proposes the first prescribed treatment; surgery
    proposals carry ``requires_model_decision: True`` because
    surgery commits the dwarf to a risky procedure — the model
    decides, the harness never auto-executes it. Routine
    procedures (bone setting, suturing, dressing) are safe to
    queue once diagnosed.
    """
    patient = _require_dict(patient, "patient")
    if not patient.get("is_patient", False):
        raise ValueError("propose_treatment needs a patient "
                         "(is_patient False)")
    name = patient.get("name") or ""
    if patient.get("needs_diagnosis", True):
        return {
            "patient": name,
            "unit_id": patient.get("unit_id"),
            "procedure": "diagnose",
            "requires_model_decision": False,
            "reason": ("No treatment can happen without a diagnosis; "
                       "a diagnostician must examine the patient "
                       "first."),
        }
    prescribed = patient.get("diagnosed_treatments")
    if not isinstance(prescribed, list) or not prescribed:
        raise ValueError("a diagnosed patient needs "
                         "diagnosed_treatments (a non-empty list)")
    procedure = prescribed[0]
    if not isinstance(procedure, str):
        raise ValueError("diagnosed_treatments entries must be str")
    procedure = procedure.strip().lower()
    if procedure not in ("surgery", "bone_setting", "suturing",
                         "dressing"):
        raise ValueError(f"unknown prescribed procedure "
                         f"{procedure!r}")
    risky = procedure == "surgery"
    return {
        "patient": name,
        "unit_id": patient.get("unit_id"),
        "procedure": procedure,
        "requires_model_decision": risky,
        "reason": ("Surgery commits the patient to a risky "
                   "procedure; the model decides."
                   if risky else
                   f"Diagnosed {procedure.replace('_', ' ')}; "
                   "routine once diagnosed."),
    }


def hospital_summary(state: Any) -> dict[str, Any]:
    """One-call hospital brief over a full observe state.

    ``state`` is the observe-state dict (``units``, ``buildings``,
    ``stocks``, ``items``). Returns triage, staffing, hospital
    assessment, and supplies, plus a one-line ``brief`` for the
    model. Missing sections are treated as empty/unknown, never as
    zero patients or a present hospital.
    """
    state = _require_dict(state, "state")
    units = state.get("units") or {}
    if not isinstance(units, dict):
        raise ValueError("state['units'] must be a dict")
    buildings = state.get("buildings") or {}
    if not isinstance(buildings, dict):
        raise ValueError("state['buildings'] must be a dict")
    stocks = state.get("stocks") or {}
    if not isinstance(stocks, dict):
        raise ValueError("state['stocks'] must be a dict")
    citizens = units.get("citizens") or []
    triage = triage_all(citizens)
    staff = staffing(citizens)
    # Zones: the caller may pass an explicit ``zones`` list, but
    # the usual path is the buildings list — buildings.lua emits
    # ``zone_kind`` on Civzone entries (R2-11), so the zones are
    # derived here when no explicit list is given. A Civzone
    # without a readable kind is skipped, never guessed — and it
    # keeps presence unknown: a kind-less zone could BE the
    # hospital, so a derived list with no hospital in it is a
    # false negative while any kind is unreadable. The
    # derivation runs only on a non-empty buildings list: an
    # empty or missing list is a failed collect, and deriving
    # ``[]`` from it would read unknown as "no hospital".
    zones = state.get("zones")
    zone_kind_unknown = False
    if zones is None:
        buildings_list = buildings.get("list") or []
        if isinstance(buildings_list, list) and buildings_list:
            zones = []
            for e in buildings_list:
                if not isinstance(e, dict):
                    continue
                if e.get("type") != "Civzone":
                    continue
                kind = e.get("zone_kind")
                if not isinstance(kind, str):
                    zone_kind_unknown = True
                    continue
                zone = {"id": e.get("id"), "kind": kind}
                for key in ("x1", "y1", "z", "x2", "y2"):
                    value = e.get(key)
                    if isinstance(value, int) and not isinstance(
                            value, bool):
                        zone[key] = value
                zones.append(zone)
    hospital = assess_hospital(buildings,
                               zones,
                               patients=triage["total"])
    if zone_kind_unknown and not hospital["hospital_zones"]:
        hospital["hospital_present"] = None
        hospital["ready"] = False
    supplies = supply_status(stocks,
                             state.get("items"),
                             patients=triage["total"],
                             serious=triage["counts"]["serious"],
                             critical=triage["counts"]["critical"])
    present = hospital["hospital_present"]
    present_txt = ("present" if present is True else
                   "absent" if present is False else "unknown")
    brief = (
        f"Hospital: {present_txt}; "
        f"patients: {triage['total']} "
        f"({triage['counts']['critical']} critical, "
        f"{triage['counts']['serious']} serious, "
        f"{triage['counts']['minor']} minor); "
        f"staff gaps: {', '.join(staff['gaps']) or 'none'}; "
        f"supply shortfalls: {', '.join(supplies['shortfalls']) or 'none'}; "
        f"furniture missing: {', '.join(hospital['missing']) or 'none'}."
    )
    return {
        "triage": triage,
        "staffing": staff,
        "hospital": hospital,
        "supplies": supplies,
        "brief": brief,
    }
