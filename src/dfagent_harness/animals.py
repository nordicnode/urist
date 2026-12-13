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
    # Lua JSON drops nil fields: absent == null for optionals.
    for field in ("owner", "pasture", "pasture_ref",
                  "pasture_listed", "milk_counter", "age",
                  "job"):
        out.setdefault(field, None)
    for field in ("owner", "pasture", "pasture_ref",
                  "pasture_listed", "milk_counter"):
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
    if not isinstance(raw_animals, list):
        raise ValueError("animals probe: animals is not a list")
    if not isinstance(raw_pastures, list):
        raise ValueError("animals probe: pastures is not a list")
    animals = [_validate_animal(a, i)
               for i, a in enumerate(raw_animals)]
    pastures = [_validate_pasture(p, i)
                for i, p in enumerate(raw_pastures)]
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
    return {"animals": animals, "pastures": pastures}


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
            f"at a farmer's workshop (needs a bucket; milk is "
            f"food/drink input, cheese via the kitchen).")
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
    if over:
        guidance.append(
            f"pasture(s) {over} are over capacity "
            f"(assigned grazers need more tiles than the zone "
            f"has): enlarge the zone or move animals out, or "
            f"the grass runs out and they starve.")
    return {
        "count": len(animals),
        "by_race": by_race,
        "pasture_count": len(pastures),
        "grazers_unpastured": grazers_unpastured,
        "milk_ready": milk_ready,
        "shear_ready": shear_ready,
        "marked_slaughter": marked,
        "pastures_over_capacity": over,
        "guidance": guidance,
    }
