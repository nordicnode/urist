"""Corpse-burial route (G1 / VG-37): coffins before ghosts.

Pure functions only — no RPC, no live game. The slab route
(slab.py) lays a risen ghost to rest; this route is the
prevention half that was missing: when dead citizens' corpses
are present, queue coffin production (direct workshop job —
ConstructCoffin manager orders complete vacuously, live
2026-12-12), place
the coffin, enable it for citizen burial, and make sure a
living dwarf holds the burial labor (HAUL_BODY), so the game
itself hauls the corpse in (PlaceItemInTomb) before a ghost
rises.

Grounded facts:
* Wiki (export, Coffin/Ghost/Hauling): a coffin (stone/glass),
  casket (wood) or sarcophagus (metal) must be built as
  furniture and enabled for burial; enabling citizen burial
  auto-assigns it to the next creature in the burial queue;
  dwarves with the burial labor haul corpses to coffins;
  ghosts rise (up to 3 months after death) when a citizen is
  neither buried nor memorialized, and burial dismisses them.
* Runtime-enums fixture (live-derived 2026-12-04):
  job_types[73] = ConstructCoffin, job_types[36] =
  PlaceItemInTomb, building_types[3] = Coffin,
  item_types[21] = COFFIN, item_types[23] = CORPSE,
  unit_labors carries HAUL_BODY (the burial labor).

Live findings (2026-12-12, burial live proof): a bare
ConstructCoffin manager order dispatched and completed as
"Construct unknown material Coffin" with NO coffin item; a
material-named order (oak) also vanished coffinless. Manager
orders for this job type are refused in actions.py; production
is direct queue_job (make_coffin/make_casket, make_slab shape).
All verified live 2026-12-12 (proof/corpse-burial-route/
PROOF.md live section): direct job -> loose casket item;
burial_mode {allow_burial, no_citizens, no_pets} with
is_room cleared (is_room=true blocks the queue); loose
corpse/coffin counts fall/rise on burial/placement;
occupant_id from the contained corpse item. Full 3-month
ghost window observed, ghosts 0.

Need accounting (the anti-loop rule): units.dead never falls
when a citizen is buried — the unit stays dead — so need is
NOT dead_count alone. Need is min(dead citizens, loose
corpse items) when the corpse count is known: a buried
citizen's corpse leaves the loose count, so the route goes
quiet; animal/hostile corpses cannot inflate need past the
dead-citizen count. On an old collect with no corpse count,
need falls back to dead_count and supply (loose + built +
queued + ordered coffins) still caps production, so the
route cannot order coffins without bound.
"""

from __future__ import annotations

from typing import Any, Optional

from .moods import is_insane as _is_insane

__all__ = [
    "CONSTRUCT_COFFIN_JOB_TYPE",
    "BURIAL_LABOR",
    "burial_counts",
    "next_burial_step",
    "burial_attention_item",
    "burial_snapshot_line",
]

#: Fixture job_types[73] (live-derived; re-probe live before
#: trusting — the slab 209/212 lesson).
CONSTRUCT_COFFIN_JOB_TYPE = 73
#: Fixture unit_labors: the burial hauling labor.
BURIAL_LABOR = "HAUL_BODY"
#: Cap one manager order; a mass-death fort re-orders next
#: tick once supply is re-read, never one unbounded order.
MAX_ORDER = 10


def _count(value: Any) -> Optional[int]:
    """A non-negative int count, or None when unknown/malformed.
    Bool is not an int; negative reads as unknown, never as a
    negative need that could suppress the route."""
    if isinstance(value, int) and not isinstance(value, bool) \
            and value >= 0:
        return value
    return None


def _jobs_of(jobs: Any, name: str) -> int:
    if not isinstance(jobs, list):
        return 0
    return sum(1 for j in jobs if isinstance(j, dict)
               and j.get("type") == name)


def _orders_left(orders: Any, name: str) -> int:
    """Pending manager-order amount for one job type. Malformed
    entries/amounts count 0 — an unreadable order must not
    suppress production forever."""
    if not isinstance(orders, list):
        return 0
    total = 0
    for o in orders:
        if not isinstance(o, dict):
            continue
        if o.get("job_type_name") != name \
                and o.get("job_type") != CONSTRUCT_COFFIN_JOB_TYPE:
            continue
        left = _count(o.get("amount_left"))
        if left is None:
            left = _count(o.get("amount_total"))
        total += left if left is not None else 1
    return total


def burial_counts(summary: Any) -> dict[str, Any]:
    """The burial ledger from a planner summary. Every field is
    malformed-safe; unknown counts stay None where the route
    must distinguish unknown from zero (corpse/coffin loose)."""
    s = summary if isinstance(summary, dict) else {}
    dead = _count(s.get("dead_count"))
    if dead is None:
        raw = s.get("dead")
        dead = len(raw) if isinstance(raw, list) else 0
    # RR4-4: corpse_units in the summary is REACHABLE loose
    # corpses when the probe has run (planner summary);
    # corpse_total/corpse_unreachable name the stranded
    # remainder, which no coffin can bury (slab route).
    corpses = _count(s.get("corpse_units"))
    corpses_total = _count(s.get("corpse_total"))
    corpses_unreachable = _count(s.get("corpse_unreachable"))
    loose = _count(s.get("coffin_units"))
    buildings = s.get("buildings")
    built = []
    if isinstance(buildings, list):
        built = [b for b in buildings if isinstance(b, dict)
                 and b.get("type") == "Coffin"]
    enabled = [b for b in built if b.get("burial_citizens") is True]
    unenabled = [b for b in built
                 if b.get("burial_citizens") is not True]
    queued = _jobs_of(s.get("jobs"), "ConstructCoffin")
    ordered = _orders_left(s.get("manager_orders"),
                           "ConstructCoffin")
    need = dead if corpses is None else min(dead, corpses)
    supply = (loose or 0) + len(built) + queued + ordered
    return {
        "dead": dead, "corpses": corpses,
        "corpses_total": corpses_total,
        "corpses_unreachable": corpses_unreachable,
        "need": need,
        "loose_coffins": loose, "built_coffins": len(built),
        "enabled_coffins": len(enabled),
        "unenabled_coffins": unenabled,
        "queued_coffins": queued, "ordered_coffins": ordered,
        "supply": supply,
        "shortfall": max(0, need - supply),
    }


def _labor_step(summary: dict[str, Any], counts: dict[str, Any],
                exclude_professions: Any
                ) -> Optional[dict[str, Any]]:
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, (list, tuple)):
        return None
    excluded = tuple(exclude_professions) \
        if isinstance(exclude_professions,
                      (list, tuple, set, frozenset)) else ()
    best = None
    best_id = None
    for c in citizens:
        if not isinstance(c, dict) or _is_insane(c):
            continue
        labors = c.get("labors")
        if not isinstance(labors, list):
            continue
        if BURIAL_LABOR in labors:
            return None  # a sane holder exists; hauling can run
        if c.get("profession") in excluded:
            continue
        cid = c.get("id")
        if not isinstance(cid, int) or isinstance(cid, bool):
            continue
        if best_id is None or cid < best_id:
            best, best_id = c, cid
    if best is None:
        return None
    name = best.get("name") or f"#{best_id}"
    return {
        "priority": 3, "domain": "needs",
        "decision": f"enable {BURIAL_LABOR} on {name} "
                    f"(bury the dead)",
        "reason": (f"{counts['need']} dead citizen(s) await "
                   f"burial and nobody holds {BURIAL_LABOR} — "
                   f"the burial labor hauls corpses to "
                   f"coffins; without it corpses rot and "
                   f"ghosts rise"),
        "action": "labor_toggle",
        "kwargs": {"unit": best_id, "labor": BURIAL_LABOR,
                   "on": True},
        "goal_key": "burial:labor"}


def _workshop(summary: dict[str, Any],
              subtype: str) -> Optional[dict[str, Any]]:
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return None
    for b in buildings:
        if isinstance(b, dict) and b.get("type") == "Workshop" \
                and b.get("subtype") == subtype \
                and isinstance(b.get("id"), int) \
                and not isinstance(b.get("id"), bool):
            return b
    return None


def _valid_site(site: Any) -> Optional[list[int]]:
    if isinstance(site, (list, tuple)) and len(site) == 3 \
            and all(isinstance(v, int)
                    and not isinstance(v, bool) for v in site):
        return [site[0], site[1], site[2]]
    return None


def next_burial_step(summary: Any, place_site: Any = None,
                     exclude_professions: Any = None,
                     manager: Any = None
                     ) -> Optional[dict[str, Any]]:
    """The single next burial step, or None when no dead citizen
    awaits burial or the chain is waiting on the game.

    Order: enable a built coffin for citizen burial -> burial
    labor -> place a loose coffin at a verified 1x1 site ->
    make the shortfall at a mason/carpenter -> named held log
    when no workshop/material route exists. One step per
    tick, same shape as slab.next_slab_step. ``manager`` is
    accepted for call-site compatibility; production no
    longer needs a manager (direct workshop job, live
    2026-12-12).
    """
    if not isinstance(summary, dict):
        return None
    if summary.get("has_units") is False \
            or summary.get("has_buildings") is False:
        return None  # unknown is never "no dead / no coffins"
    # No living citizen = nobody to haul/build/order: a
    # dead-only fort decides nothing (VG-15).
    living = _count(summary.get("citizens"))
    if living is None:
        cl = summary.get("citizen_list")
        living = len(cl) if isinstance(cl, list) else None
    if living == 0:
        return None
    # No SANE living citizen = nobody can work the chain (an
    # insane dwarf takes no jobs — VG-15 1d2 owns that fort;
    # queueing caskets there is futile). Only on positive
    # evidence: a citizen list where every entry is insane.
    cl = summary.get("citizen_list")
    if isinstance(cl, list) and cl and all(
            isinstance(c, dict) and _is_insane(c) for c in cl):
        return None
    counts = burial_counts(summary)
    need = counts["need"]
    if need <= 0:
        return None
    # 1. A built coffin not enabled for citizens buries nobody.
    if counts["enabled_coffins"] < need \
            and counts["unenabled_coffins"]:
        b = counts["unenabled_coffins"][0]
        bid = b.get("id")
        if isinstance(bid, int) and not isinstance(bid, bool):
            return {
                "priority": 3, "domain": "needs",
                "decision": f"enable coffin #{bid} for citizen "
                            f"burial",
                "reason": (f"{need} dead citizen(s) await "
                           f"burial; coffin #{bid} is built "
                           f"but not enabled for citizen "
                           f"burial — enabling it assigns it "
                           f"to the next in the burial queue "
                           f"(UNVERIFIED 47.x tomb fields, "
                           f"verified by re-read)"),
                "action": "set_coffin_burial",
                "kwargs": {"building_id": bid,
                           "allow_citizens": True},
                "goal_key": f"burial:enable:{bid}"}
    # 2. Burial labor, once a coffin exists or is coming: the
    #    corpse haul needs HAUL_BODY on a sane living dwarf.
    if counts["supply"] > 0:
        step = _labor_step(summary, counts, exclude_professions)
        if step is not None:
            return step
    # 3. Place a loose coffin (verified site only, never blind).
    loose = counts["loose_coffins"] or 0
    if loose > 0 and counts["built_coffins"] < need:
        site = _valid_site(place_site)
        if site is None:
            return {
                "priority": 3, "domain": "needs",
                "decision": "burial held: no verified coffin site",
                "reason": (f"{need} dead citizen(s) await "
                           f"burial and {loose} coffin(s) are "
                           f"in stock, but no verified 1x1 "
                           f"furniture site was derived this "
                           f"tick — placing blind is worse "
                           f"than waiting a tick"),
                "action": "log",
                "kwargs": {"message": "burial held: loose "
                                      "coffin, no verified "
                                      "site"},
                "goal_key": "burial:place:held"}
        return {
            "priority": 3, "domain": "needs",
            "decision": "place a coffin for burial",
            "reason": (f"{need} dead citizen(s) await burial; "
                       f"{loose} coffin(s) in stock — a coffin "
                       f"must be built as furniture and "
                       f"enabled for citizen burial before "
                       f"the corpse haul can run"),
            "action": "build_furniture",
            "kwargs": {"kind": "Coffin", "pos": site},
            "goal_key": "burial:place"}
    # 4. Produce the shortfall at a workshop (direct job).
    if counts["shortfall"] > 0:
        stone = _count(summary.get("stone"))
        wood = _count(summary.get("wood"))
        # Production is a direct workshop job, never a manager
        # order: ConstructCoffin orders complete vacuously
        # ("unknown material Coffin", no item — live
        # 2026-12-12, bare and material-named). The workshop
        # decides the material: mason+stone -> make_coffin,
        # carpenter+wood -> make_casket.
        mason = _workshop(summary, "Masons")
        carpenter = _workshop(summary, "Carpenters")
        routes = []
        if mason is not None and (stone is None or stone >= 1):
            routes.append((mason, "make_coffin", "stone coffin",
                           stone))
        if carpenter is not None and (wood is None or wood >= 1):
            routes.append((carpenter, "make_casket",
                           "wooden casket", wood))
        if not routes:
            if stone is not None and wood is not None \
                    and stone < 1 and wood < 1:
                why = "stone and wood are both 0"
            elif mason is None and carpenter is None:
                why = ("no mason's or carpenter's workshop "
                       "stands")
            else:
                why = ("the standing workshop has no material "
                       f"(stone {stone}, wood {wood})")
            return {
                "priority": 3, "domain": "needs",
                "decision": "burial held: no coffin route "
                            f"({why})",
                "reason": (f"{need} dead citizen(s) await "
                           f"burial and coffin supply is "
                           f"{counts['supply']}, but {why} — a "
                           f"coffin needs a mason + 1 stone or "
                           f"a carpenter + 1 wood (manager "
                           f"orders for ConstructCoffin "
                           f"complete vacuously, live "
                           f"2026-12-12)"),
                "action": "log",
                "kwargs": {"message": "burial held: no coffin "
                                      f"route ({why})"},
                "goal_key": "burial:order:held"}
        shop, job, label, stock = routes[0]
        amount = min(counts["shortfall"], MAX_ORDER)
        if stock is not None:
            amount = min(amount, stock)
        return {
            "priority": 3, "domain": "needs",
            "decision": f"make {amount} {label}(s) for burial",
            "reason": (f"{need} dead citizen(s) await burial "
                       f"({counts['corpses']} loose corpse(s) "
                       f"in stock count); coffin supply "
                       f"{counts['supply']} (loose "
                       f"{counts['loose_coffins']}, built "
                       f"{counts['built_coffins']}, queued "
                       f"{counts['queued_coffins']}) — "
                       f"unburied citizens rise as ghosts"),
            "action": "queue_job",
            "kwargs": {"building_id": shop["id"], "job": job,
                       "count": amount},
            "goal_key": "burial:order"}
    # Supply covers need but nothing above fired: the game is
    # hauling (or a coffin is in flight). Labor was checked.
    if counts["enabled_coffins"] >= need:
        return _labor_step(summary, counts, exclude_professions)
    return None


def burial_attention_item(summary: Any) -> Optional[dict[str, Any]]:
    """One attention item when dead citizens await burial, else
    None. Counts only — names already ride the dead line."""
    if not isinstance(summary, dict):
        return None
    counts = burial_counts(summary)
    if counts["need"] <= 0:
        return None
    return {
        "priority": 2, "kind": "unburied_dead",
        "text": (f"{counts['need']} dead citizen(s) await "
                 f"burial ({counts['corpses']} loose corpse(s), "
                 f"coffins: {counts['loose_coffins']} loose, "
                 f"{counts['built_coffins']} built, "
                 f"{counts['enabled_coffins']} burial-enabled, "
                 f"{counts['ordered_coffins']} ordered). "
                 f"Unburied citizens rise as ghosts; the "
                 f"burial rule makes/places/enables coffins "
                 f"and the {BURIAL_LABOR} labor hauls the "
                 f"corpse in."),
        "unit_id": None, "pos": None, "at_baseline": False,
        "tick": None, "briefing_kind": "unburied_dead"}


def burial_snapshot_line(summary: Any) -> str:
    """The snapshot burial line, or "" when nothing awaits
    burial. One line, counts only (token cost in PROOF.md)."""
    if not isinstance(summary, dict):
        return ""
    counts = burial_counts(summary)
    if counts["need"] <= 0 and not counts["corpses"] \
            and not counts.get("corpses_unreachable"):
        return ""
    stranded = ""
    if counts.get("corpses_unreachable"):
        stranded = (f"; {counts['corpses_unreachable']} "
                    f"corpse(s) stranded out of reach "
                    f"(cannot be hauled to a coffin — "
                    f"memorial slab route)")
    _corpse_label = ("reachable loose corpse(s)"
                     if counts.get("corpses_unreachable")
                     is not None else "loose corpse(s)")
    return (f"Burial: {counts['need']} dead citizen(s) await "
            f"burial; {counts['corpses']} {_corpse_label}"
            f"{stranded}; "
            f"coffins {counts['loose_coffins']} loose / "
            f"{counts['built_coffins']} built / "
            f"{counts['enabled_coffins']} burial-enabled / "
            f"{counts['ordered_coffins']} ordered.")
