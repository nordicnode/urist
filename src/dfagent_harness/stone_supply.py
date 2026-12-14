"""Stone supply chain: reserve floor, digging, hauling, stockpile.

Pure functions only — no RPC, no live game. The planner calls
:func:`stone_supply_steps` from decide() and from the safety net
(model ticks), lifting the returned decision dicts verbatim, the
wood_supply shape. The dig itself is the existing §5 plan
(stone_dig.next_dig_plan: shallow stairs/room, then the deep
column), so the supply rule and the slab/prerequisite chains
dig the same site the same way.

Live grounding (decisions 899-901, 2026-12-13): stone stock 0
blocking mason/smelter/forge/wood-furnace builds while the
model improvised a dig; brew blocked on 0 empty barrels with
109 brewable plants (the wood/barrel chain binding in
parallel). The old planner dug only at stone exactly 0, at
expansion P5, suppressed on any drink decision, and only on
rule ticks — decide() never runs on a model tick and the
safety net carried no dig, so stone refilled only when the
model thought of it or a build failed into the prerequisite
chain. Nothing maintained a reserve: every consumer (mason
workshop, kitchen, wood furnace, smelter, forge, slab,
mechanisms, shelter wall, craft relief) drew the same stock
to zero, and the next build stalled at 0 again. No stone
stockpile rule existed (mined boulders lay in the dig room)
and nobody ensured HAUL_STONE; MINE was toggled only by
decide() rule 1c.

Usable-stone definition (stocks.lua, stocks-forbidden-audit):
stone_units counts usable BOULDER + ROUGH + BLOCKS (not
forbidden, not construction material, not in a forbidden
container). That is the floor's input — a forbidden boulder
does not read as reserve the mason cannot fetch.
"""

from __future__ import annotations

from typing import Any, Optional

from .stone_dig import next_dig_plan
from .wood_supply import _holders, _is_int, _labor_step, _valid_box

__all__ = [
    "STONE_FLOOR",
    "DIG_JOB_TYPES",
    "stone_stockpile_state",
    "stone_supply_steps",
]

#: The stone reserve floor. One round of every survival
#: consumer: mason workshop 1, kitchen 1, wood furnace 1,
#: smelter 1, forge 1, a memorial slab 1, mechanisms for a
#: well/lever pair 2, the shelter wall-seal 1, and 3 spare
#: for blocks/crafts — 12 boulders. Below the floor the supply
#: steps run at survival priority (needs P2, the wood-supply
#: band); at or above it they are silent and discretionary
#: consumers (craft relief) may burn only the surplus. A 7x7
#: room dug in stone yields roughly a floor's worth of
#: boulders, so one dig stage refills the reserve.
STONE_FLOOR = 12

#: Job types a dig designation spawns (actions.DIG_JOB_TYPES
#: values). In-flight dig jobs are stone already on its way:
#: each dug tile drops a boulder about a quarter of the time,
#: so the dig step stands down while stone + dig_jobs/4
#: already covers the floor — the FellTree-deficit shape.
DIG_JOB_TYPES = frozenset((
    "Dig", "DigChannel", "CarveRamp", "CarveUpwardStaircase",
    "CarveDownwardStaircase", "CarveUpDownStaircase",
))


def stone_stockpile_state(buildings: Any) -> Optional[bool]:
    """Does the fort have a STONE stockpile? True / False / None.

    The wood_stockpile_state contract for the stone category:
    True when a Stockpile's ``stockpile_categories`` includes
    "stone", False when the list is known and no pile accepts
    stone, None when unknown. Malformed entries are skipped,
    never raise.
    """
    if not isinstance(buildings, list):
        return None
    unknown = False
    for b in buildings:
        if not isinstance(b, dict) or b.get("type") != "Stockpile":
            continue
        cats = b.get("stockpile_categories")
        if not isinstance(cats, list):
            unknown = True
            continue
        if any(isinstance(c, str) and c == "stone" for c in cats):
            return True
    return None if unknown else False


def _has_able_worker(summary: dict[str, Any]) -> bool:
    """A sane citizen at stress category >= 2 exists.

    Labor toggles gate on it (LP-21: a fort with no able
    worker gets no dig and no labor toggle — toggling
    HAUL_STONE onto a highly-stressed dwarf beside an insane
    one is a doomed order, and a MINE holder below category 2
    cannot dig anyway, dig_allowed's bar). Malformed records
    fail closed, never raise.
    """
    from .moods import is_insane
    from .stress import classify
    for c in summary.get("citizen_list") or []:
        if not isinstance(c, dict) or is_insane(c):
            continue
        try:
            _level, category, _words = classify(c)
        except TypeError:
            continue
        if category >= 2:
            return True
    return False


def _dig_gate(summary: dict[str, Any]) -> tuple[bool, Optional[str]]:
    """(allowed, hold_reason): an able miner and a pick in play.

    The §5 gates (stone_dig.dig_gate) without its stone==0
    precondition — the supply rule binds below the floor, not
    only at zero. A missing picks section is unknown, never a
    hold. Malformed miner records fail closed with the reason
    named, never raise.
    """
    picks = summary.get("picks")
    if isinstance(picks, dict) and picks.get("in_play") == 0:
        return False, (
            "no pick in the fort — no miner can dig until the "
            "fort has one: forge a pick at a metalsmith's forge "
            "(needs metal bars and an anvil) or trade for one "
            "at the depot")
    from .stress import dig_allowed, dig_block_reason
    mine_holders = [c for c in summary.get("citizen_list") or []
                    if isinstance(c, dict)
                    and isinstance(c.get("labors"), list)
                    and "MINE" in c["labors"]]
    try:
        if dig_allowed(mine_holders):
            return True, None
        return False, dig_block_reason(mine_holders)
    except TypeError:
        return False, (
            "no miner able to dig — a MINE holder's stress "
            "record is unreadable; waiting on stress recovery "
            "or migrants")


def _stairs_only_plan(dig_site: Any) -> Optional[dict[str, Any]]:
    """The down/up-stair plan for a site without a room box.

    The old §5 dig needed only the stair tile for the stairs
    and upstairs stages (the room box binds only at the room
    stage); next_dig_plan validates the whole site and returns
    None without a room. A daemon site always carries the
    room, but a stairs-only site must still dig its stair —
    refusing it would hold the dig on a shape §5 dug fine.
    Malformed input is None, never a guessed box.
    """
    if not isinstance(dig_site, dict) \
            or dig_site.get("deep") is True:
        return None
    stairs = dig_site.get("stairs")
    if not (isinstance(stairs, (list, tuple))
            and len(stairs) == 3
            and all(_is_int(v) for v in stairs)):
        return None
    sx, sy, sz = stairs
    surface_z = dig_site.get("surface_z")
    if not _is_int(surface_z):
        surface_z = sz
    if dig_site.get("stage") == "upstairs":
        return {"stage": "upstairs",
                "box": [sx, sy, sz - 1, sx, sy, sz - 1],
                "mode": "up-stair", "surface_z": surface_z,
                "entrance": [sx, sy],
                "reason": ("the down-stair is dug, so carve "
                           "the up-stair on the tile directly "
                           "below it (a down-stair does not "
                           "open the tile below)")}
    if dig_site.get("stage") == "room":
        room = dig_site.get("room")
        if not (isinstance(room, (list, tuple))
                and len(room) == 6
                and all(_is_int(v) for v in room)
                and room[2] == room[5]):
            return None
        return {"stage": "room", "box": list(room),
                "mode": "dig",
                "surface_z": (surface_z
                              if _is_int(dig_site.get(
                                  "surface_z")) else None),
                "entrance": [sx, sy],
                "reason": ("the down-stair is dug, so dig "
                           "the 7x7 room out below it for "
                           "stone and farm space")}
    return {"stage": "stairs",
            "box": [sx, sy, sz, sx, sy, sz],
            "mode": "down-stair", "surface_z": surface_z,
            "entrance": [sx, sy],
            "reason": ("no mason/kitchen/still-from-stone "
                       "until the fort digs below the "
                       "surface")}


def stone_supply_steps(summary: Any, dig_site: Any,
                       stone_box: Any,
                       food_box: Any = None,
                       wood_box: Any = None,
                       claimed_stockpile_pos: Any = (),
                       shelter_digging: bool = False
                       ) -> list[dict[str, Any]]:
    """The stone-supply steps for one tick, or [].

    Fires only below STONE_FLOOR with a known stone level and
    living citizens (the stockpile step is standing
    infrastructure and also fires at/above the floor while no
    stone pile exists — the wood-pile retry lesson). Steps run
    in PARALLEL: a MINE toggle toward two holders while a dig
    site is derived, the §5 dig plan (dig_to_completion) when
    the gates pass and in-flight dig jobs do not already cover
    the deficit, a stone stockpile when none exists (mined
    boulders hauled to one pile instead of lying in the dig
    room), and a HAUL_STONE toggle when nobody can haul. The
    dig stands down while the shelter route is digging (its
    stair/room must not gain a walk-around beside the doorway
    — the §5 stand-down). A dig that cannot run below the
    floor is a held log naming the block (live scratch: a
    silently exhausted site at stone 5u left the reserve
    unfilled with nothing in the journal naming why). The stockpile step never takes the
    food/wood pile's box while that pile is still missing, and
    never a pos another decision this tick claimed.
    """
    if not isinstance(summary, dict):
        return []
    stone = summary.get("stone")
    if not _is_int(stone):
        return []
    below_floor = stone < STONE_FLOOR
    if not below_floor \
            and summary.get("stone_stockpile") is not False:
        return []
    if summary.get("has_stocks") is False:
        return []
    citizens = summary.get("citizens")
    if summary.get("has_units") and not (
            _is_int(citizens) and citizens > 0):
        return []
    why = (f"stone {stone}u, below the {STONE_FLOOR}u reserve "
           f"floor (mason/kitchen/wood furnace/smelter/forge/"
           f"slab/mechanisms/shelter wall all draw on the same "
           f"boulders)" if below_floor else
           f"stone {stone}u in stock")
    _stranded = summary.get("stone_unreachable")
    if _is_int(_stranded) and _stranded > 0:
        why += (f"; {_stranded}u more stranded out of reach "
                f"(not usable stock)")
    steps: list[dict[str, Any]] = []

    # Miners: want two holders while a dig is planned (rule
    # 1c's live lesson — one miner is a single point of
    # failure). One toggle per tick.
    able = _has_able_worker(summary) if below_floor else False
    if below_floor and able and dig_site is not None:
        step = _labor_step(summary, "MINE", 2, why,
                           supply="stone supply")
        if step is not None:
            steps.append(step)

    # Digging: the §5 plan, gated on an able miner + a pick,
    # stood down while the shelter route digs or in-flight dig
    # jobs already cover the deficit (~1 boulder per 4 tiles).
    if below_floor and not shelter_digging:
        jobs = summary.get("jobs")
        dig_jobs = sum(1 for j in jobs
                       if isinstance(j, dict)
                       and j.get("type") in DIG_JOB_TYPES) \
            if isinstance(jobs, list) else 0
        if stone + dig_jobs // 4 < STONE_FLOOR:
            allowed, hold = _dig_gate(summary)
            plan = next_dig_plan(dig_site) if allowed else None
            if allowed and plan is None:
                plan = _stairs_only_plan(dig_site)
            if plan is not None:
                plan_reason = plan["reason"]
                for prefix in ("stone 0u — ", "stone 0u and "):
                    if plan_reason.startswith(prefix):
                        plan_reason = plan_reason[len(prefix):]
                        break
                steps.append({
                    "priority": 2, "domain": "needs",
                    "decision": "dig for stone",
                    "reason": (f"{why}; {dig_jobs} dig job(s) "
                               f"queued — {plan_reason}"),
                    "action": "dig_to_completion",
                    "kwargs": {
                        "box": plan["box"],
                        "mode": plan["mode"],
                        "surface_z": plan["surface_z"],
                        "entrance": plan["entrance"],
                        "buildings": summary.get("buildings"),
                    },
                    "goal_key": "expansion:dig"})
            else:
                # Held at any below-floor stone, not only the
                # critical band: a silently exhausted dig site
                # at stone 5u left the reserve unfilled with
                # nothing in the journal naming why (live
                # scratch 2026-12-13).
                held = (f"{why} and the dig cannot run — "
                        f"{hold or 'no stone-bearing dig site '
                        'could be named'}; mason/smelter/forge/"
                        f"wood furnace builds stall on stone "
                        f"meanwhile")
                steps.append({
                    "priority": 2, "domain": "needs",
                    "decision": "stone dig held",
                    "reason": held, "action": "log",
                    "kwargs": {"message": held},
                    "goal_key": "expansion:dig:held"})

    # Storage: standing infrastructure like the wood pile, not
    # floor-gated — a failed first attempt (unit on the site)
    # must retry after stone rises past the floor.
    if summary.get("stone_stockpile") is False:
        # Candidate boxes in derivation order (best first):
        # the first that is not the food/wood pile's box (while
        # that pile is missing) and not claimed this tick.
        # Live scratch 2026-12-13: the third verified site was
        # the fort centre (96,93,55), occupied by units every
        # tick, while the first verified site stood free and
        # the food/wood piles already existed — pinning stone
        # to site three failed site-not-free four ticks running.
        candidates = stone_box if isinstance(
            stone_box, (list, tuple)) and stone_box and all(
            isinstance(b, (list, tuple)) for b in stone_box) \
            else [stone_box]
        food = _valid_box(food_box)
        wood = _valid_box(wood_box)
        claimed = {tuple(p) for p in claimed_stockpile_pos
                   if isinstance(p, (list, tuple))
                   and len(p) == 3 and all(_is_int(v) for v in p)} \
            if isinstance(claimed_stockpile_pos,
                          (list, tuple, set, frozenset)) else set()
        for cand in candidates:
            valid = _valid_box(cand)
            if valid is None:
                continue
            if summary.get("food_stockpile") is False \
                    and food is not None and valid == food:
                continue
            if summary.get("wood_stockpile") is False \
                    and wood is not None and valid == wood:
                continue
            if (valid[0], valid[1], valid[2]) in claimed:
                continue
            box = valid
            break
        else:
            box = None
        if box is not None:
            steps.append({
                "priority": 2, "domain": "needs",
                "decision": "create a stone stockpile",
                "reason": (f"{why} and no stone stockpile "
                           f"exists — mined boulders lie in "
                           f"the dig room and the mason "
                           f"fetches each one from underground; "
                           f"a stone pile near the fort gets "
                           f"them hauled in"),
                "action": "create_stockpile",
                "kwargs": {"category": "stone",
                           "pos": [box[0], box[1], box[2]],
                           "width": box[3] - box[0] + 1,
                           "height": box[4] - box[1] + 1},
                "goal_key": "stone:stockpile"})

    # Hauling: only when literally nobody holds HAUL_STONE —
    # the stripped-labor recovery, not a standing want. One
    # labor toggle per tick (the planner's labor discipline):
    # a MINE toggle this tick defers the haul toggle.
    if below_floor and able and not any(
            s["action"] == "labor_toggle" for s in steps) \
            and _holders(
            summary.get("citizen_list"), "HAUL_STONE") == 0:
        step = _labor_step(summary, "HAUL_STONE", 1, why,
                           supply="stone supply")
        if step is not None:
            steps.append(step)
    return steps
