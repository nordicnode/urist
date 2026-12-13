"""Rule 2b4: the fishing food route (fishery-route track).

Pure decision logic over the daemon's normalised probe_fishing
payload plus the planner summary. The route is a chain, and the
rule proposes exactly the next missing link, one per tick:

1. raw fish in stock + a built fishery + no PrepareRawFish job
   queued -> queue prepare_raw_fish (cleaning what is already
   caught is right even where the water itself is fishless);
2. raw fish + no fishery -> build the fishery (the raw fish rot
   without it), or a held log when no verified site exists;
3. water not viable (no revealed water, no dry shore, or no
   local VERMIN_FISH population for the water kind — the embark
   fort's murky pools: "There is nothing to catch in the
   central swamps.", live 2026-12-12) -> silence at warn, a held
   log naming the missing piece at critical;
4. viable + no fishery (built or pending) -> build_workshop
   fishery on a verified site, else a held log;
5. viable + nobody holds FISH -> labor_toggle FISH on the
   stress-ranked best candidate;
6. viable + nobody holds CLEAN_FISH -> labor_toggle CLEAN_FISH
   (preferring a dwarf who is not the fisher: a fisher almost
   never cleans his own catch, fishing outranks cleaning);
7. chain complete -> silence; the game fishes and auto-queues
   cleaning, and the outcome tracker verifies eat_now rises.

The water chain (steps 3-6) fires only at food warn/critical:
fishing is a survival route, not a standing industry the
planner staffs in peacetime (the model can still build a
fishery itself through the catalog). The raw-fish steps (1-2)
fire at any food level: a catch already made rots uncleaned
whatever the stock says (live 2026-12-12: wagon deconstruction
put eat_now at 45 with 2 raw turtles already caught, and the
warn-gated rule left them to rot). A missing or malformed
probe payload is silence, never a guessed river.
"""
from __future__ import annotations

from typing import Any, Optional

_KINDS = ("pool", "river", "ocean")
_NONWORKING = ("Dwarven Child", "Dwarven Baby")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_probe(payload: Any) -> dict[str, Any]:
    """Validate a probe_fishing.lua payload; return it normalised.

    Malformed raises ValueError naming the field — a bad read
    must never render as "no fish, all fine" or as a viable
    river that is not there.
    """
    if not isinstance(payload, dict):
        raise ValueError(
            f"fishing probe payload is not an object: "
            f"{payload!r:.120}")
    if payload.get("ok") is not True:
        raise ValueError(
            f"fishing probe failed: {payload.get('error')!r}")
    out: dict[str, Any] = {}
    for field in ("water_tiles", "shore_tiles"):
        value = payload.get(field)
        if not _is_int(value) or value < 0:
            raise ValueError(
                f"fishing probe {field} must be a non-negative "
                f"int, got {value!r}")
        out[field] = value
    kinds = payload.get("kinds")
    if not isinstance(kinds, list) or not all(
            isinstance(k, str) and k in _KINDS for k in kinds):
        raise ValueError(
            f"fishing probe kinds must be a list drawn from "
            f"{_KINDS}, got {kinds!r:.120}")
    out["kinds"] = list(kinds)
    shore = payload.get("nearest_shore")
    if shore is not None and not (
            isinstance(shore, list) and len(shore) == 3
            and all(_is_int(v) for v in shore)):
        raise ValueError(
            f"fishing probe nearest_shore must be [x, y, z] "
            f"ints or absent, got {shore!r}")
    out["nearest_shore"] = shore
    species = payload.get("species")
    if not isinstance(species, list):
        raise ValueError("fishing probe: species is not a list")
    rows = []
    for i, row in enumerate(species):
        if not isinstance(row, dict):
            raise ValueError(f"fishing probe species[{i}] is not "
                             f"an object: {row!r:.120}")
        race = row.get("race")
        quantity = row.get("quantity")
        skinds = row.get("kinds")
        if not isinstance(race, str) or not race:
            raise ValueError(
                f"fishing probe species[{i}].race must be a "
                f"non-empty string, got {race!r}")
        if not _is_int(quantity) or quantity <= 0:
            raise ValueError(
                f"fishing probe species[{i}].quantity must be a "
                f"positive int, got {quantity!r}")
        if not isinstance(skinds, list) or not skinds or not all(
                isinstance(k, str) and k in _KINDS
                for k in skinds):
            raise ValueError(
                f"fishing probe species[{i}].kinds must be a "
                f"non-empty list drawn from {_KINDS}, "
                f"got {skinds!r:.120}")
        rows.append({"race": race, "quantity": quantity,
                     "kinds": list(skinds)})
    out["species"] = rows
    return out


def viability(fishing: Any) -> tuple[bool, str]:
    """(viable, reason) for a normalised probe payload.

    The reason names the missing piece when not viable — the
    outcome-escalation diagnosis and the held log both quote it,
    so "fish: no route" is never the whole story.
    """
    if not isinstance(fishing, dict):
        return False, ("fish: fishing probe unknown (no payload "
                       "this tick)")
    water = fishing.get("water_tiles")
    shore = fishing.get("shore_tiles")
    kinds = fishing.get("kinds")
    species = fishing.get("species")
    if not _is_int(water) or not _is_int(shore) \
            or not isinstance(kinds, list) \
            or not isinstance(species, list):
        return False, "fish: fishing probe malformed"
    if water <= 0:
        return False, ("fish: no revealed surface water near the "
                       "fort")
    kind_txt = "/".join(k for k in kinds if isinstance(k, str)) \
        or "pool"
    if shore <= 0:
        return False, (f"fish: {water} {kind_txt} water tiles "
                       f"but no dry standable shore beside them")
    live_species = [s for s in species
                    if isinstance(s, dict)
                    and isinstance(s.get("race"), str)]
    if not live_species:
        return False, (
            f"fish: {water} {kind_txt} water tiles with shore, "
            f"but no local fish population for {kind_txt} water "
            f"(nothing to catch here)")
    names = ", ".join(s["race"] for s in live_species[:3])
    return True, (f"{water} {kind_txt} water tiles, {shore} "
                  f"shore tiles, local fish: {names}")


def _workshops(summary: dict[str, Any]) -> list[dict[str, Any]]:
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return []
    return [b for b in buildings
            if isinstance(b, dict)
            and b.get("type") == "Workshop"
            and b.get("subtype") == "Fishery"]


def _built_fishery(summary: dict[str, Any]) -> Optional[dict]:
    for b in _workshops(summary):
        if b.get("construction_stage") in (None, 3) \
                and _is_int(b.get("id")):
            return b
    return None


def _pending_fishery(summary: dict[str, Any]) -> bool:
    return any(b.get("construction_stage") not in (None, 3)
               for b in _workshops(summary))


def _holders(summary: dict[str, Any], labor: str) -> list[dict]:
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, list):
        return []
    from .moods import is_insane
    return [c for c in citizens
            if isinstance(c, dict)
            and isinstance(c.get("labors"), list)
            and labor in c["labors"]
            and not is_insane(c)]


def _candidate(summary: dict[str, Any], labor: str,
               avoid_labor: Optional[str] = None
               ) -> Optional[dict]:
    """Best citizen to enable ``labor`` on, or None.

    Stress-ranked (stress.rank_candidates: category-0 and insane
    excluded, idle-first within a band); children/babies never;
    ``avoid_labor`` holders rank last (the cleaner should not be
    the fisher when anyone else can clean). A citizen without a
    labors list is skipped — unknown labors never read as
    "lacks it".
    """
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, list):
        return None
    pool = [c for c in citizens
            if isinstance(c, dict)
            and _is_int(c.get("id"))
            and isinstance(c.get("labors"), list)
            and labor not in c["labors"]
            and c.get("profession") not in _NONWORKING]
    if not pool:
        return None
    from .stress import rank_candidates
    try:
        ranked = rank_candidates(pool)
    except (TypeError, ValueError):
        return None
    if not ranked:
        return None
    if avoid_labor:
        others = [c for c in ranked
                  if avoid_labor not in c["labors"]]
        if others:
            return others[0]
    return ranked[0]


def _first_free_site(workshop_sites: Any,
                     claimed: set) -> Optional[tuple]:
    if not isinstance(workshop_sites, (list, tuple)):
        return None
    for site in workshop_sites:
        if not isinstance(site, (list, tuple)) or len(site) != 3:
            continue
        if any(not _is_int(v) for v in site):
            continue
        if tuple(site) not in claimed:
            return tuple(site)
    return None


def _decision(priority: int, decision: str, reason: str,
              action: str, kwargs: dict[str, Any],
              goal_key: str) -> dict[str, Any]:
    return {"priority": priority, "domain": "needs",
            "decision": decision, "reason": reason,
            "action": action, "kwargs": kwargs,
            "goal_key": goal_key}


def fish_decisions(summary: dict[str, Any], fishing: Any,
                   workshop_sites: Any, claimed: set,
                   eat_crit: bool, eat_warn: bool,
                   eat_txt: str) -> list[dict[str, Any]]:
    """The fishing route's next step for one tick (0 or 1 rows).

    See the module docstring for the chain order. ``summary``
    reads: buildings, jobs, citizen_list, items_by_type
    (FISH_RAW). Malformed summary pieces degrade to silence on
    that step, never a raise out of decide().
    """
    if not isinstance(summary, dict):
        return []
    priority = 1 if eat_crit else 3
    by_type = summary.get("items_by_type")
    raw_fish = by_type.get("FISH_RAW") \
        if isinstance(by_type, dict) else None
    raw_fish = raw_fish if _is_int(raw_fish) and raw_fish > 0 \
        else 0
    built = _built_fishery(summary)
    pending = _pending_fishery(summary)

    # 1/2. Raw fish already caught: clean them before anything
    # else — they rot, and this step needs no viable water.
    if raw_fish > 0 and built is not None:
        jobs = summary.get("jobs")
        queued = sum(
            1 for j in jobs
            if isinstance(j, dict)
            and j.get("type") == "PrepareRawFish") \
            if isinstance(jobs, list) else 0
        if queued == 0:
            return [_decision(
                priority, "prepare raw fish at the fishery",
                f"edible food {eat_txt}; {raw_fish} raw fish in "
                f"stock and fishery #{built['id']} built with no "
                f"PrepareRawFish job queued — raw fish are "
                f"inedible until cleaned",
                "queue_job",
                {"building_id": built["id"],
                 "job": "prepare_raw_fish",
                 "count": min(raw_fish, 5)},
                "food:fish-prepare")]
        return []
    if raw_fish > 0 and not pending:
        site = _first_free_site(workshop_sites, claimed)
        if site is not None:
            return [_decision(
                2 if eat_crit else 3,
                "build a fishery (raw fish rotting)",
                f"edible food {eat_txt}; {raw_fish} raw fish in "
                f"stock and no fishery to clean them at — they "
                f"rot uncleaned",
                "build_workshop",
                {"kind": "fishery", "pos": list(site)},
                "food:fishery")]
        if eat_crit:
            held = (f"edible food {eat_txt}; {raw_fish} raw "
                    f"fish in stock but no fishery and no "
                    f"verified workshop site to build one")
            return [_decision(
                1, "raw fish held (no fishery site)", held,
                "log", {"message": held}, "food:fishery:held")]
        return []

    # Peacetime: the catch is cleaned (above), but the planner
    # does not staff a fishing industry on a full stockpile.
    if not (eat_crit or eat_warn):
        return []

    # 3. No raw fish: the water itself must be viable.
    viable, why = viability(fishing)
    if not viable:
        if eat_crit and isinstance(fishing, dict):
            held = (f"edible food {eat_txt}; fishing cannot "
                    f"feed the fort — {why}")
            return [_decision(
                1, "fishing route unavailable", held,
                "log", {"message": held}, "food:fish:held")]
        return []

    # 4. Fishery first: catching before cleaning exists just
    # rots fish.
    if built is None and not pending:
        site = _first_free_site(workshop_sites, claimed)
        if site is not None:
            return [_decision(
                2 if eat_crit else 3,
                "build a fishery (fishing route)",
                f"edible food {eat_txt}; fishing is viable "
                f"({why}) and no fishery exists to clean the "
                f"catch",
                "build_workshop",
                {"kind": "fishery", "pos": list(site)},
                "food:fishery")]
        if eat_crit:
            held = (f"edible food {eat_txt}; fishing is viable "
                    f"({why}) but no verified workshop site for "
                    f"a fishery")
            return [_decision(
                1, "fishery held (no verified site)", held,
                "log", {"message": held}, "food:fishery:held")]
        return []

    # 5/6. Labors, fisher before cleaner.
    if not _holders(summary, "FISH"):
        cand = _candidate(summary, "FISH")
        if cand is not None:
            name = cand.get("name") or f"#{cand['id']}"
            return [_decision(
                priority, f"enable FISH labor on {name}",
                f"edible food {eat_txt}; fishing is viable "
                f"({why}) and nobody holds the FISH labor",
                "labor_toggle",
                {"unit": cand["id"], "labor": "FISH",
                 "on": True},
                f"food:fish-labor:{cand['id']}")]
        return []
    if not _holders(summary, "CLEAN_FISH"):
        cand = _candidate(summary, "CLEAN_FISH",
                          avoid_labor="FISH")
        if cand is not None:
            name = cand.get("name") or f"#{cand['id']}"
            return [_decision(
                priority, f"enable CLEAN_FISH labor on {name}",
                f"edible food {eat_txt}; fishing is viable "
                f"({why}) and nobody holds the CLEAN_FISH labor "
                f"to prepare the catch at the fishery",
                "labor_toggle",
                {"unit": cand["id"], "labor": "CLEAN_FISH",
                 "on": True},
                f"food:fish-clean-labor:{cand['id']}")]
        return []

    # 7. Chain complete.
    return []
