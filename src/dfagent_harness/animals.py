"""Animal handling breadth (R2-21): pure logic over the
probe_animals.lua payload.

The game reads live in lua/probe_animals.lua; this module
validates that untrusted JSON and derives the summary the
snapshot/route guidance uses: which grazers have no pasture
(they starve — docs/ANIMAL_HUSBANDRY.md §2.2), which animals
are milk/shear-ready now, what is marked for slaughter, and
whether each pasture is over capacity (wiki rule of thumb:
20000 / grazer-value tiles per grazer, §4.1).

Malformed payloads raise ValueError naming the field — a bad
read must never render as "no animals, all fine".
"""
from __future__ import annotations

import math
from typing import Any

#: Wiki pasture sizing: tiles per grazer ~= 20000 / grazer value.
GRAZER_TILE_NUMERATOR = 20000

_BOOL_FIELDS = (
    "milkable", "milk_ready", "shearable", "shear_ready",
    "egg_layer", "pregnant", "marked_slaughter", "gelded",
    "marked_gelding",
)
# R2-21 remainder2 fields: absent on collects predating the
# training/cage leg — defaulted (False/None), but a present
# wrong-typed value is still a corrupt read.
_NEW_BOOL_FIELDS = ("trainable_war", "trainable_hunting",
                    "caged", "chained")
_INT_FIELDS = ("id", "sex", "grazer", "training_level",
               "wound_count")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def pasture_tiles_needed(grazer: int) -> int:
    """Tiles one grazer needs; 0 for a non-grazer."""
    if not _is_int(grazer) or grazer <= 0:
        return 0
    return math.ceil(GRAZER_TILE_NUMERATOR / grazer)


def _validate_animal(raw: Any, index: int) -> dict[str, Any]:
    where = f"animals[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} is not an object: {raw!r:.120}")
    out = dict(raw)
    for field in _INT_FIELDS:
        if not _is_int(out.get(field)):
            raise ValueError(
                f"{where}.{field} must be an int, "
                f"got {out.get(field)!r}")
    if out["sex"] not in (0, 1):
        raise ValueError(
            f"{where}.sex must be 0 (female) or 1 (male), "
            f"got {out['sex']!r}")
    if not isinstance(out.get("race"), str) or not out["race"]:
        raise ValueError(
            f"{where}.race must be a non-empty string, "
            f"got {out.get('race')!r}")
    pos = out.get("pos")
    if not (isinstance(pos, list) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        raise ValueError(f"{where}.pos must be [x, y, z] ints, "
                         f"got {pos!r}")
    for field in _BOOL_FIELDS:
        if not isinstance(out.get(field), bool):
            raise ValueError(
                f"{where}.{field} must be a bool, "
                f"got {out.get(field)!r}")
    for field in _NEW_BOOL_FIELDS:
        out.setdefault(field, False)
        if not isinstance(out.get(field), bool):
            raise ValueError(
                f"{where}.{field} must be a bool, "
                f"got {out.get(field)!r}")
    profession = out.get("profession")
    if profession is not None and not (
            isinstance(profession, str) and profession):
        raise ValueError(
            f"{where}.profession must be a non-empty string "
            f"or null, got {profession!r}")
    out.setdefault("profession", None)
    mode = out.get("training_mode")
    if mode is not None and mode not in (
            "war", "hunting", "tame"):
        raise ValueError(
            f"{where}.training_mode must be war/hunting/tame "
            f"or null, got {mode!r}")
    out.setdefault("training_mode", None)
    # Lua JSON drops nil fields: absent == null for optionals.
    for field in ("owner", "pasture", "pasture_ref",
                  "pasture_listed", "milk_counter", "age",
                  "job", "cage", "trainer_id", "restraint"):
        out.setdefault(field, None)
    for field in ("owner", "pasture", "pasture_ref",
                  "pasture_listed", "milk_counter", "cage",
                  "trainer_id", "restraint"):
        value = out.get(field)
        if value is not None and not _is_int(value):
            raise ValueError(
                f"{where}.{field} must be an int or null, "
                f"got {value!r}")
    age = out.get("age")
    if age is not None and not (
            isinstance(age, (int, float))
            and not isinstance(age, bool)):
        raise ValueError(f"{where}.age must be a number or null, "
                         f"got {age!r}")
    # The two halves of a pasture assignment must agree; a
    # half-written assignment is a corrupt read, not a state to
    # summarise as pastured.
    if out.get("pasture_ref") != out.get("pasture_listed"):
        raise ValueError(
            f"{where} pasture assignment halves disagree: "
            f"ref={out.get('pasture_ref')!r} "
            f"listed={out.get('pasture_listed')!r}")
    out["sex_name"] = "female" if out["sex"] == 0 else "male"
    out["pasture_tiles_needed"] = pasture_tiles_needed(
        out["grazer"])
    return out


def _validate_pasture(raw: Any, index: int) -> dict[str, Any]:
    where = f"pastures[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} is not an object: {raw!r:.120}")
    out = dict(raw)
    for field in ("id", "width", "height", "tiles"):
        if not _is_int(out.get(field)) or out[field] < 0:
            raise ValueError(
                f"{where}.{field} must be a non-negative int, "
                f"got {out.get(field)!r}")
    if out["tiles"] != out["width"] * out["height"]:
        raise ValueError(
            f"{where}.tiles {out['tiles']} != width*height "
            f"{out['width']}*{out['height']}")
    if not isinstance(out.get("active"), bool):
        raise ValueError(f"{where}.active must be a bool, "
                         f"got {out.get('active')!r}")
    assigned = out.get("assigned")
    if not (isinstance(assigned, list)
            and all(_is_int(v) for v in assigned)):
        raise ValueError(f"{where}.assigned must be a list of "
                         f"ints, got {assigned!r:.120}")
    pos = out.get("pos")
    if not (isinstance(pos, list) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        raise ValueError(f"{where}.pos must be [x, y, z] ints, "
                         f"got {pos!r}")
    return out


def _validate_nest_box(raw: Any, index: int) -> dict[str, Any]:
    where = f"nest_boxes[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} is not an object: {raw!r:.120}")
    out = dict(raw)
    for field in ("id", "eggs", "egg_stacks"):
        if not _is_int(out.get(field)) or out[field] < 0:
            raise ValueError(
                f"{where}.{field} must be a non-negative int, "
                f"got {out.get(field)!r}")
    pos = out.get("pos")
    if not (isinstance(pos, list) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        raise ValueError(f"{where}.pos must be [x, y, z] ints, "
                         f"got {pos!r}")
    stage = out.get("stage")
    if stage is not None and not _is_int(stage):
        raise ValueError(
            f"{where}.stage must be an int or null, "
            f"got {stage!r}")
    out.setdefault("stage", None)
    out.setdefault("eggs_forbidden", 0)
    if not _is_int(out["eggs_forbidden"]) or not (
            0 <= out["eggs_forbidden"] <= out["eggs"]):
        raise ValueError(
            f"{where}.eggs_forbidden must be an int in "
            f"[0, eggs], got {out['eggs_forbidden']!r}")
    return out


def _validate_zone_like(raw: Any, index: int,
                        key: str) -> dict[str, Any]:
    where = f"{key}[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} is not an object: {raw!r:.120}")
    out = dict(raw)
    for field in ("id", "width", "height", "tiles"):
        if not _is_int(out.get(field)) or out[field] < 0:
            raise ValueError(
                f"{where}.{field} must be a non-negative int, "
                f"got {out.get(field)!r}")
    if out["tiles"] != out["width"] * out["height"]:
        raise ValueError(
            f"{where}.tiles {out['tiles']} != width*height")
    if not isinstance(out.get("active"), bool):
        raise ValueError(f"{where}.active must be a bool, "
                         f"got {out.get('active')!r}")
    pos = out.get("pos")
    if not (isinstance(pos, list) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        raise ValueError(f"{where}.pos must be [x, y, z] ints, "
                         f"got {pos!r}")
    return out


def _validate_cage(raw: Any, index: int) -> dict[str, Any]:
    where = f"cages[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} is not an object: {raw!r:.120}")
    out = dict(raw)
    if not _is_int(out.get("id")) or out["id"] < 0:
        raise ValueError(
            f"{where}.id must be a non-negative int, "
            f"got {out.get('id')!r}")
    pos = out.get("pos")
    if not (isinstance(pos, list) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        raise ValueError(f"{where}.pos must be [x, y, z] ints, "
                         f"got {pos!r}")
    stage = out.get("stage")
    if stage is not None and not _is_int(stage):
        raise ValueError(
            f"{where}.stage must be an int or null, "
            f"got {stage!r}")
    out.setdefault("stage", None)
    assigned = out.get("assigned")
    if not (isinstance(assigned, list)
            and all(_is_int(v) for v in assigned)):
        raise ValueError(f"{where}.assigned must be a list of "
                         f"ints, got {assigned!r:.120}")
    return out


def _validate_restraint(raw: Any, index: int) -> dict[str, Any]:
    """A built Chain building (restraint). ``jail`` marks a
    restraint designated as a jail cell (is_room + justice):
    prisoners go there, never a guard animal."""
    out = _validate_cage(raw, index)
    out.setdefault("jail", False)
    out.setdefault("chained_id", None)
    # reachable: >=2 stand tiles beside the chain walking
    # to a citizen (probe_animals.lua). None = unknown
    # (old collect / no citizen anchor) — never guessed.
    out.setdefault("reachable", None)
    if out["reachable"] is not None and not isinstance(
            out["reachable"], bool):
        raise ValueError(
            f"restraints[{index}].reachable must be a bool "
            f"or null, got {out['reachable']!r}")
    if out["chained_id"] is not None and not _is_int(
            out["chained_id"]):
        raise ValueError(
            f"restraints[{index}].chained_id must be an int "
            f"or null, got {out['chained_id']!r}")
    if not isinstance(out["jail"], bool):
        raise ValueError(
            f"restraints[{index}].jail must be a bool, "
            f"got {out['jail']!r}")
    return out


def _validate_wild_caged(raw: Any,
                         index: int) -> dict[str, Any]:
    where = f"wild_caged[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} is not an object: {raw!r:.120}")
    out = dict(raw)
    for field in ("id", "sex", "training_level"):
        if not _is_int(out.get(field)):
            raise ValueError(
                f"{where}.{field} must be an int, "
                f"got {out.get(field)!r}")
    if out["sex"] not in (0, 1):
        raise ValueError(
            f"{where}.sex must be 0 or 1, got {out['sex']!r}")
    if not isinstance(out.get("race"), str) or not out["race"]:
        raise ValueError(
            f"{where}.race must be a non-empty string, "
            f"got {out.get('race')!r}")
    if not isinstance(out.get("tamable"), bool):
        raise ValueError(
            f"{where}.tamable must be a bool, "
            f"got {out.get('tamable')!r}")
    pos = out.get("pos")
    if not (isinstance(pos, list) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        raise ValueError(f"{where}.pos must be [x, y, z] ints, "
                         f"got {pos!r}")
    mode = out.get("training_mode")
    if mode is not None and mode not in (
            "war", "hunting", "tame"):
        raise ValueError(
            f"{where}.training_mode must be war/hunting/tame "
            f"or null, got {mode!r}")
    out.setdefault("training_mode", None)
    for field in ("age", "cage", "trainer_id"):
        out.setdefault(field, None)
    for field in ("cage", "trainer_id"):
        if out[field] is not None and not _is_int(out[field]):
            raise ValueError(
                f"{where}.{field} must be an int or null, "
                f"got {out[field]!r}")
    age = out.get("age")
    if age is not None and not (
            isinstance(age, (int, float))
            and not isinstance(age, bool)):
        raise ValueError(f"{where}.age must be a number or "
                         f"null, got {age!r}")
    return out


def normalize_probe(payload: Any) -> dict[str, Any]:
    """Validate a probe_animals.lua payload; return the
    normalised {animals, pastures} with derived fields."""
    if not isinstance(payload, dict):
        raise ValueError(
            f"animals probe payload is not an object: "
            f"{payload!r:.120}")
    if payload.get("ok") is not True:
        raise ValueError(
            f"animals probe failed: {payload.get('error')!r}")
    raw_animals = payload.get("animals")
    raw_pastures = payload.get("pastures")
    # Absent on collects predating the eggs leg: no boxes read
    # is "none known", summarised as zero boxes — the guidance
    # then names the make/build route, which is the safe side.
    raw_nest_boxes = payload.get("nest_boxes", [])
    # Same absent-on-old-collect rule for the remainder2
    # sections: none known, never invented.
    raw_training_zones = payload.get("training_zones", [])
    raw_cages = payload.get("cages", [])
    raw_restraints = payload.get("restraints", [])
    raw_wild_caged = payload.get("wild_caged", [])
    if not isinstance(raw_animals, list):
        raise ValueError("animals probe: animals is not a list")
    if not isinstance(raw_pastures, list):
        raise ValueError("animals probe: pastures is not a list")
    if not isinstance(raw_nest_boxes, list):
        raise ValueError(
            "animals probe: nest_boxes is not a list")
    for key, raw in (("training_zones", raw_training_zones),
                     ("cages", raw_cages),
                     ("restraints", raw_restraints),
                     ("wild_caged", raw_wild_caged)):
        if not isinstance(raw, list):
            raise ValueError(
                f"animals probe: {key} is not a list")
    animals = [_validate_animal(a, i)
               for i, a in enumerate(raw_animals)]
    pastures = [_validate_pasture(p, i)
                for i, p in enumerate(raw_pastures)]
    nest_boxes = [_validate_nest_box(b, i)
                  for i, b in enumerate(raw_nest_boxes)]
    training_zones = [
        _validate_zone_like(z, i, "training_zones")
        for i, z in enumerate(raw_training_zones)]
    cages = [_validate_cage(c, i)
             for i, c in enumerate(raw_cages)]
    restraints = [_validate_restraint(r, i)
                  for i, r in enumerate(raw_restraints)]
    wild_caged = [_validate_wild_caged(w, i)
                  for i, w in enumerate(raw_wild_caged)]
    ids = [a["id"] for a in animals]
    if len(set(ids)) != len(ids):
        raise ValueError(f"animals probe: duplicate unit ids {ids}")
    by_id = {a["id"]: a for a in animals}
    for pasture in pastures:
        needed = 0
        for uid in pasture["assigned"]:
            animal = by_id.get(uid)
            if animal is not None:
                needed += animal["pasture_tiles_needed"]
        pasture["tiles_needed"] = needed
        pasture["over_capacity"] = needed > pasture["tiles"]
    return {"animals": animals, "pastures": pastures,
            "nest_boxes": nest_boxes,
            "training_zones": training_zones,
            "cages": cages, "restraints": restraints,
            "wild_caged": wild_caged}


def _rows(normalized: Any, key: str) -> list[dict[str, Any]]:
    """Dict rows of a normalised probe section, else [].

    The planner/snapshot consume a cached normalised probe; a
    malformed cache must read as "no animal route known", never
    raise out of decide()/assemble() and never invent animals.
    """
    if not isinstance(normalized, dict):
        return []
    rows = normalized.get(key)
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)]


def slaughter_candidates(
        normalized: dict[str, Any]) -> list[dict[str, Any]]:
    """Surplus animals a starving fort may slaughter, ranked.

    Deterministic and conservative — slaughter is irreversible,
    so the breeding core is never a candidate: per race keep up
    to two females (pregnant / milk-ready / egg-laying first,
    then youngest) and one male. A candidate must be a non-pet
    (owner is None — the action refuses pets anyway), not
    pregnant, not already marked, and adult (age >= 1 year when
    age is known; a juvenile is future stock, not meat now).
    A race with a single animal yields no candidate: the sole
    sheep is milk and breeding stock, not one meal. Ranking:
    wounded first (it may die unbutchered), then males, then
    non-milkable, then oldest, then lowest id — the renewable
    producers go last.
    """
    animals = [a for a in _rows(normalized, "animals")
               if _is_int(a.get("id"))
               and isinstance(a.get("race"), str) and a["race"]
               and a.get("sex") in (0, 1)]
    by_race: dict[str, list[dict[str, Any]]] = {}
    for animal in animals:
        by_race.setdefault(animal["race"], []).append(animal)
    candidates: list[dict[str, Any]] = []
    for race in sorted(by_race):
        herd = by_race[race]
        if len(herd) < 2:
            continue
        females = sorted(
            (a for a in herd if a["sex"] == 0
             and not a.get("pregnant")),
            key=lambda a: (
                not bool(a.get("pregnant")),
                not bool(a.get("milk_ready")),
                not bool(a.get("egg_layer")),
                a["age"] if isinstance(a.get("age"), (int, float))
                and not isinstance(a.get("age"), bool) else 999.0,
                a["id"]))
        males = sorted(
            (a for a in herd if a["sex"] == 1),
            key=lambda a: (
                # Adult first: a juvenile is not the breeding
                # male yet, and picking him would make the
                # adult male a slaughter candidate.
                isinstance(a.get("age"), (int, float))
                and not isinstance(a.get("age"), bool)
                and a["age"] < 1,
                a["age"] if isinstance(a.get("age"), (int, float))
                and not isinstance(a.get("age"), bool) else 999.0,
                a["id"]))
        # Pregnant females are keepers on top of the two-female
        # core: she is next season's herd, not surplus.
        keepers = {a["id"] for a in females[:2] + males[:1]}
        keepers |= {a["id"] for a in herd if a.get("pregnant")}
        for animal in herd:
            if animal["id"] in keepers:
                continue
            if animal.get("owner") is not None:
                continue
            if animal.get("chained") is True or animal.get(
                    "restraint") is not None:
                continue
            if animal.get("pregnant") or animal.get(
                    "marked_slaughter"):
                continue
            # War/hunting trained animals are defense, not
            # meat (live 2026-12-13: a fresh TRAINED_WAR dog
            # read as surplus slaughter candidate).
            if animal.get("profession") in (
                    "TRAINED_WAR", "TRAINED_HUNTER"):
                continue
            age = animal.get("age")
            if (isinstance(age, (int, float))
                    and not isinstance(age, bool) and age < 1):
                continue
            candidates.append(animal)
    candidates.sort(key=lambda a: (
        not (_is_int(a.get("wound_count"))
             and a["wound_count"] > 0),
        a["sex"] != 1,
        bool(a.get("milkable")),
        -(a["age"] if isinstance(a.get("age"), (int, float))
          and not isinstance(a.get("age"), bool) else 0.0),
        a["id"]))
    return candidates


def training_candidates(
        normalized: dict[str, Any]) -> list[dict[str, Any]]:
    """Adult trainable animals the planner may war-train.

    Conservative, mirroring slaughter_candidates' breeding
    core: per race the youngest adult female stays untrained
    (breeding females stay untrained, ANIMAL_HUSBANDRY §8.2)
    and a race with a single adult yields no candidate at
    all. A candidate is a non-pet, uncaged, adult
    (age >= 1 when known) trainable_war animal whose
    profession is not already TRAINED_WAR/TRAINED_HUNTER
    and which has no war/hunting assignment in flight.
    Ranked males first, then oldest, then lowest id.
    """
    rows = [a for a in _rows(normalized, "animals")
            if _is_int(a.get("id"))
            and isinstance(a.get("race"), str) and a["race"]
            and a.get("sex") in (0, 1)
            and a.get("trainable_war") is True]

    def adult(a: dict[str, Any]) -> bool:
        age = a.get("age")
        return not (isinstance(age, (int, float))
                    and not isinstance(age, bool) and age < 1)

    by_race: dict[str, list[dict[str, Any]]] = {}
    for a in rows:
        if adult(a):
            by_race.setdefault(a["race"], []).append(a)
    out: list[dict[str, Any]] = []
    for race in sorted(by_race):
        herd = by_race[race]
        if len(herd) < 2:
            continue
        females = sorted(
            (a for a in herd if a["sex"] == 0),
            key=lambda a: (
                a["age"] if isinstance(a.get("age"),
                                       (int, float))
                and not isinstance(a.get("age"), bool)
                else 999.0, a["id"]))
        keepers = {a["id"] for a in females[:1]}
        for a in herd:
            if a["id"] in keepers:
                continue
            if a.get("owner") is not None:
                continue
            if a.get("caged") is True:
                continue
            if a.get("chained") is True or a.get(
                    "restraint") is not None:
                continue
            if a.get("profession") in (
                    "TRAINED_WAR", "TRAINED_HUNTER"):
                continue
            if a.get("training_mode") in ("war", "hunting"):
                continue
            if a.get("marked_slaughter"):
                continue
            out.append(a)
    out.sort(key=lambda a: (
        a["sex"] != 1,
        -(a["age"] if isinstance(a.get("age"), (int, float))
          and not isinstance(a.get("age"), bool) else 0.0),
        a["id"]))
    return out


def pasture_choice(normalized: dict[str, Any],
                   animal: dict[str, Any]) -> int | None:
    """Pasture zone id with room for ``animal``, or None.

    Room is the wiki capacity rule the summary already uses:
    assigned grazers' tiles_needed plus this animal's must fit
    the zone's tiles. The smallest sufficient pasture wins
    (ties: lowest id), so a big zone stays free for the next
    grazer. A malformed row is skipped, never guessed at.
    """
    needed = animal.get("pasture_tiles_needed")
    if not _is_int(needed):
        needed = pasture_tiles_needed(animal.get("grazer"))
    best: tuple[int, int] | None = None
    for pasture in _rows(normalized, "pastures"):
        pid = pasture.get("id")
        tiles = pasture.get("tiles")
        used = pasture.get("tiles_needed")
        if not (_is_int(pid) and _is_int(tiles)
                and _is_int(used)):
            continue
        if pasture.get("active") is not True:
            continue
        free = tiles - used
        if free >= needed and (best is None
                               or (free, pid) < best):
            best = (free, pid)
    return best[1] if best is not None else None


def summarize(normalized: dict[str, Any]) -> dict[str, Any]:
    """Counts + guidance lines from a normalised probe."""
    animals = normalized["animals"]
    pastures = normalized["pastures"]

    def ids(pred: Any) -> list[int]:
        return [a["id"] for a in animals if pred(a)]

    grazers_unpastured = ids(
        lambda a: a["grazer"] > 0 and a["pasture"] is None)
    milk_ready = ids(lambda a: a["milk_ready"])
    shear_ready = ids(lambda a: a["shear_ready"])
    marked = ids(lambda a: a["marked_slaughter"])
    egg_layers = ids(lambda a: a["egg_layer"])
    nest_boxes = [b for b in normalized.get("nest_boxes") or []
                  if isinstance(b, dict)]
    # Furniture construction_stage maxes at 1 (live
    # 2026-12-13: built NestBox #11 stage 1, 0 jobs) — stage
    # 0 is pending, >= 1 (or unreadable) is built.
    built_boxes = [b for b in nest_boxes
                   if b.get("stage") is None
                   or b["stage"] >= 1]
    eggs_in_boxes = sum(b.get("eggs") or 0 for b in built_boxes)
    marked_gelding = ids(lambda a: a["marked_gelding"])
    eggs_forbidden = sum(
        b.get("eggs_forbidden") or 0 for b in built_boxes)
    war_trained = ids(
        lambda a: a.get("profession") == "TRAINED_WAR")
    hunting_trained = ids(
        lambda a: a.get("profession") == "TRAINED_HUNTER")
    training_assigned = ids(
        lambda a: a.get("training_mode") in ("war", "hunting"))
    trainable = [a["id"] for a in training_candidates(
        normalized)]
    caged = ids(lambda a: a.get("caged") is True)
    chained = ids(lambda a: a.get("chained") is True)
    restrained = ids(lambda a: a.get("restraint") is not None)
    # A work animal is a trained animal with an owner: the
    # owner slot is the assignment (assign_work_animal), and
    # it is irreversible — the animal follows that dwarf.
    work_animals = ids(
        lambda a: a.get("owner") is not None
        and a.get("profession") in (
            "TRAINED_WAR", "TRAINED_HUNTER"))
    pets = ids(lambda a: a.get("owner") is not None
               and a["id"] not in work_animals)
    trained_unassigned = ids(
        lambda a: a.get("owner") is None
        and a.get("restraint") is None
        and a.get("caged") is not True
        and a.get("profession") in (
            "TRAINED_WAR", "TRAINED_HUNTER"))
    restraints = [r for r in normalized.get("restraints") or []
                  if isinstance(r, dict)
                  and r.get("jail") is not True
                  and (r.get("stage") is None
                       or (_is_int(r.get("stage"))
                           and r["stage"] >= 1))]
    # A known-unreachable restraint (walled/locked away from
    # every citizen) can never draw the haul job that chains
    # the guard — it is not an empty post (R2-21 follow-up:
    # chain #25 boxed in, assigned 60k ticks, never chained).
    empty_restraints = [r["id"] for r in restraints
                        if _is_int(r.get("id"))
                        and not r.get("assigned")
                        and r.get("reachable") is not False]
    training_zones = [
        z for z in normalized.get("training_zones") or []
        if isinstance(z, dict)]
    cages = [c for c in normalized.get("cages") or []
             if isinstance(c, dict)
             and (c.get("stage") is None
                  or (_is_int(c.get("stage"))
                      and c["stage"] >= 1))]
    wild_caged = [
        w for w in normalized.get("wild_caged") or []
        if isinstance(w, dict)]
    wild_tamable = [w["id"] for w in wild_caged
                    if w.get("tamable") is True
                    and w.get("training_mode") is None]
    over = [p["id"] for p in pastures if p["over_capacity"]]
    by_race: dict[str, int] = {}
    for a in animals:
        by_race[a["race"]] = by_race.get(a["race"], 0) + 1
    guidance: list[str] = []
    if grazers_unpastured:
        names = ", ".join(
            f"{a['race'].lower()} unit_{a['id']}"
            for a in animals if a["id"] in grazers_unpastured)
        guidance.append(
            f"{len(grazers_unpastured)} grazer(s) have no "
            f"pasture and will starve without grass: {names}. "
            f"Create a pen_pasture zone on grass "
            f"(create_zone) and assign_pasture each one "
            f"(~20000/grazer-value tiles each).")
    if milk_ready:
        guidance.append(
            f"{len(milk_ready)} animal(s) milk-ready now "
            f"(unit ids {milk_ready}): queue_job milk_creature "
            f"at a farmer's workshop (needs a bucket; then "
            f"manager_order_create MakeCheese turns the milk "
            f"into cheese and frees the bucket — the direct "
            f"job cancels).")
    if shear_ready:
        guidance.append(
            f"{len(shear_ready)} animal(s) shear-ready now "
            f"(unit ids {shear_ready}): queue_job shear_creature "
            f"at a farmer's workshop for wool thread.")
    if marked:
        guidance.append(
            f"{len(marked)} animal(s) marked for slaughter "
            f"(unit ids {marked}): queue_job "
            f"slaughter_animal at a butcher's shop (BUTCHER "
            f"labor; a built shop also queues it itself); "
            f"unmark with "
            f"mark_slaughter enable=false.")
    if egg_layers and len(built_boxes) < len(egg_layers):
        guidance.append(
            f"{len(egg_layers)} egg-layer(s) (unit ids "
            f"{egg_layers}) but only {len(built_boxes)} built "
            f"nest box(es): a layer with no box to claim lays "
            f"nothing. Make one (queue_job make_nest_box at a "
            f"craftsdwarf's workshop, 1 wood) and place it "
            f"(build_furniture kind=NestBox); eggs are food "
            f"once hauled to a food stockpile and cooked.")
    elif egg_layers and eggs_in_boxes:
        guidance.append(
            f"{eggs_in_boxes} egg(s) in nest box(es) "
            f"{[b['id'] for b in built_boxes if b.get('eggs')]}: "
            f"a food hauler collects them to a food stockpile "
            f"(cook before eating); forbid_clutch on the box "
            f"instead if it should hatch "
            f"({eggs_forbidden} already forbidden).")
    if trainable:
        guidance.append(
            f"{len(trainable)} adult trainable animal(s) "
            f"(unit ids {trainable}) could be war-trained "
            f"for defense (breeding female kept untrained): "
            f"assign_training mode=war — the animal must be "
            f"pastured or in an animal_training zone and a "
            f"dwarf must hold ANIMALTRAIN; war animals are "
            f"stronger and buy dwarves time to escape.")
    if wild_tamable:
        guidance.append(
            f"{len(wild_tamable)} caged wild animal(s) "
            f"(unit ids {wild_tamable}) can be tamed: "
            f"assign_training mode=tame (trainer brings food "
            f"to the cage; needs an animal_training zone and "
            f"ANIMALTRAIN labor; children tame permanently).")
    if marked_gelding:
        guidance.append(
            f"{len(marked_gelding)} animal(s) marked for "
            f"gelding (unit ids {marked_gelding}): queue_job "
            f"geld_animal at a farmer's workshop (GELD labor); "
            f"unmark with mark_gelding enable=false.")
    if over:
        guidance.append(
            f"pasture(s) {over} are over capacity "
            f"(assigned grazers need more tiles than the zone "
            f"has): enlarge the zone or move animals out, or "
            f"the grass runs out and they starve.")
    if empty_restraints and trained_unassigned:
        guidance.append(
            f"empty restraint(s) {empty_restraints} and "
            f"trained animal(s) {trained_unassigned} with no "
            f"owner: assign_restraint posts one as a guard "
            f"(it spots ambushers/thieves and cannot wander), "
            f"or assign_work_animal to a dwarf instead — that "
            f"one is irreversible and the animal follows the "
            f"dwarf into danger.")
    elif trained_unassigned:
        guidance.append(
            f"trained animal(s) {trained_unassigned} have no "
            f"owner and no restraint post: assign_work_animal "
            f"to a dwarf (irreversible; follows them, hunting "
            f"dogs target what the owner targets) or build a "
            f"restraint (build_furniture kind=Chain) and "
            f"assign_restraint for guard duty.")
    candidates = [a["id"] for a in slaughter_candidates(normalized)]
    if candidates:
        guidance.append(
            f"surplus non-pet animal(s) {candidates} could be "
            f"slaughtered if food is critical (breeding core "
            f"kept: up to 2 females + 1 male per race): "
            f"mark_slaughter one, then queue_job "
            f"slaughter_animal at a butcher's shop — build the "
            f"shop (build_workshop kind=butcher) if none exists.")
    return {
        "count": len(animals),
        "by_race": by_race,
        "pasture_count": len(pastures),
        "grazers_unpastured": grazers_unpastured,
        "milk_ready": milk_ready,
        "shear_ready": shear_ready,
        "marked_slaughter": marked,
        "egg_layers": egg_layers,
        "nest_box_count": len(built_boxes),
        "eggs_in_boxes": eggs_in_boxes,
        "marked_gelding": marked_gelding,
        "eggs_forbidden": eggs_forbidden,
        "war_trained": war_trained,
        "hunting_trained": hunting_trained,
        "training_assigned": training_assigned,
        "training_candidates": trainable,
        "caged": caged,
        "chained": chained,
        "restrained": restrained,
        "restraint_count": len(restraints),
        "empty_restraints": empty_restraints,
        "work_animals": work_animals,
        "pets": pets,
        "trained_unassigned": trained_unassigned,
        "training_zone_count": len(training_zones),
        "cage_count": len(cages),
        "wild_caged": [w["id"] for w in wild_caged],
        "wild_tamable": wild_tamable,
        "slaughter_candidates": candidates,
        "pastures_over_capacity": over,
        "guidance": guidance,
    }


#: Sample fields whose change is a history event, in render
#: order: (field, event kind, plain-words label).
_HISTORY_FIELDS = (
    ("owner", "owner", "owner"),
    ("pasture", "pasture", "pasture"),
    ("cage", "cage", "cage"),
    ("restraint", "restraint", "restraint"),
    ("profession", "profession", "profession"),
    ("training_level", "training_level", "training level"),
)


def history_events(samples: Any) -> list[dict[str, Any]]:
    """Derive one animal's life events from its daily samples
    (Store.animal_history rows, oldest first).

    Events are diffs between consecutive samples — first seen,
    owner/pasture/cage/restraint/profession/training changes,
    pregnancy, slaughter/gelding marks, gelding, new wounds —
    each stamped with the tick of the sample that first showed
    it (the change happened between that sample and the one
    before; the record never claims a sharper time than the
    daily cadence proves). Malformed samples are skipped.
    """
    rows = [r for r in samples if isinstance(r, dict)
            and _is_int(r.get("tick"))] \
        if isinstance(samples, list) else []
    rows.sort(key=lambda r: r["tick"])
    events: list[dict[str, Any]] = []
    prev: dict[str, Any] | None = None
    for row in rows:
        tick = row["tick"]
        if prev is None:
            race = row.get("race")
            events.append({
                "tick": tick, "kind": "first_seen",
                "detail": f"first sampled: "
                          f"{str(race).lower() if race else 'animal'}"
                          f" unit_{row.get('unit_id')}, "
                          f"profession "
                          f"{row.get('profession') or 'unknown'}"})
        else:
            for field, kind, label in _HISTORY_FIELDS:
                before, after = prev.get(field), row.get(field)
                if before != after:
                    events.append({
                        "tick": tick, "kind": kind,
                        "from": before, "to": after,
                        "detail": f"{label} "
                                  f"{before if before not in (None, '') else 'none'}"
                                  f" -> "
                                  f"{after if after not in (None, '') else 'none'}"})
            for field, kind, on, off in (
                    ("pregnant", "pregnancy",
                     "became pregnant", "no longer pregnant"),
                    ("marked_slaughter", "slaughter_mark",
                     "marked for slaughter",
                     "slaughter mark removed"),
                    ("marked_gelding", "gelding_mark",
                     "marked for gelding",
                     "gelding mark removed"),
                    ("gelded", "gelded", "gelded", None),
                    ("chained", "chained",
                     "chained to its restraint",
                     "unchained"),
                    ("caged", "caged", "caged", "released")):
                before = prev.get(field) is True
                after = row.get(field) is True
                if after and not before:
                    events.append({"tick": tick, "kind": kind,
                                   "detail": on})
                elif before and not after and off:
                    events.append({"tick": tick, "kind": kind,
                                   "detail": off})
            wounds_before = prev.get("wound_count")
            wounds_after = row.get("wound_count")
            if _is_int(wounds_before) and _is_int(wounds_after) \
                    and wounds_after > wounds_before:
                events.append({
                    "tick": tick, "kind": "wounds",
                    "detail": f"wounds {wounds_before} -> "
                              f"{wounds_after}"})
        prev = row
    return events
