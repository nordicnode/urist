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
    if not isinstance(raw_animals, list):
        raise ValueError("animals probe: animals is not a list")
    if not isinstance(raw_pastures, list):
        raise ValueError("animals probe: pastures is not a list")
    if not isinstance(raw_nest_boxes, list):
        raise ValueError(
            "animals probe: nest_boxes is not a list")
    animals = [_validate_animal(a, i)
               for i, a in enumerate(raw_animals)]
    pastures = [_validate_pasture(p, i)
                for i, p in enumerate(raw_pastures)]
    nest_boxes = [_validate_nest_box(b, i)
                  for i, b in enumerate(raw_nest_boxes)]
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
            "nest_boxes": nest_boxes}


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
            if animal.get("pregnant") or animal.get(
                    "marked_slaughter"):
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
            f"(cook before eating); forbid a clutch in the box "
            f"instead if it should hatch.")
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
        "slaughter_candidates": candidates,
        "pastures_over_capacity": over,
        "guidance": guidance,
    }
