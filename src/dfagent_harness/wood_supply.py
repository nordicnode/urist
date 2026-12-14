"""Wood supply chain: reserve floor, felling, hauling, stockpile.

Pure functions only — no RPC, no live game. The planner calls
:func:`wood_supply_steps` from decide() and from the safety net
(model ticks), lifting the returned decision dicts verbatim, the
same shape as ``stress_relief.craft_step``. The daemon calls
:func:`score_chop_field` on its cached tree field to derive the
chop box the steps designate.

Live grounding (scratch copy of the live save, tick 364643,
17 citizens, 2026-12-13): wood 1u, empty barrels 0, drink 26u,
1 Carpenters, 3 beds, food stockpile only (no wood pile),
2 CUTWOOD holders, every citizen HAUL_WOOD. The old planner
proposed a wood craft (craft relief, stone 0 so wood) and a bed
— burning the last log two ways — and NO felling step at all:
``designate_chop`` existed as an action but no rule ever emitted
it, so wood only ever arrived when the model thought of it
(brew-warn proof ended at 1u; live decision 813 capped barrels
at "8 wood in stock"). Barrels, beds, doors and the shelter
wall-seal all compete for the same logs, and nothing maintained
a reserve.
"""

from __future__ import annotations

from typing import Any, Optional

from .moods import is_insane as _is_insane

__all__ = [
    "WOOD_FLOOR",
    "LOGS_PER_TREE",
    "FELL_BACKLOG_CAP",
    "wood_stockpile_state",
    "wood_supply_steps",
    "score_chop_field",
]

#: The wood reserve floor. One barrel-supply batch needs
#: BARREL_SUPPLY_PER_STILL (5) logs for barrels (capped at
#: BARREL_SUPPLY_CAP 10 across Stills), a bed batch is 3,
#: a shelter door 1, the shelter wall-seal 1, and a bucket/bin
#: pair 2 — 10 logs is one round of every survival consumer
#: without any of them starving the others. Below the floor the
#: supply steps run at survival priority (needs P2, the food
#: stockpile / warn-brew band); at or above it they are silent
#: and non-survival consumers (craft relief, charcoal) may burn
#: the surplus.
WOOD_FLOOR = 10

#: Logs one felled tree is counted as, for deficit maths
#: (in-flight FellTree jobs and how many trees a chop box must
#: cover). Conservative: a mature tree yields several logs, so
#: counting 3 under-designates rather than clear-cutting; the
#: next tick re-derives against the real stock. Live yield is
#: measured in proof/wood-supply/PROOF.md.
LOGS_PER_TREE = 3

#: FellTree backlog cap, the gather gate's shape: while this
#: many felling jobs are already queued, no new designation
#: joins them — the queue drains first.
FELL_BACKLOG_CAP = 10

_NONWORKING = ("Dwarven Child", "Dwarven Baby")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def wood_stockpile_state(buildings: Any) -> Optional[bool]:
    """Does the fort have a WOOD stockpile? True / False / None.

    The food_stockpile_state contract for the wood category:
    True when a Stockpile's ``stockpile_categories`` includes
    "wood" (the shelter 1x1 wall-material pile counts — logs
    hauled there are still in stock), False when the list is
    known and no pile accepts wood, None when unknown (no list,
    or a pile entry predating the categories field). Malformed
    entries are skipped, never raise.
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
        if any(isinstance(c, str) and c == "wood" for c in cats):
            return True
    return None if unknown else False


def _holders(citizens: Any, labor: str) -> int:
    """Sane citizens holding ``labor`` (insane counts as none)."""
    if not isinstance(citizens, list):
        return 0
    return sum(
        1 for c in citizens
        if isinstance(c, dict) and not _is_insane(c)
        and isinstance(c.get("labors"), list)
        and labor in c["labors"])


def _labor_step(summary: dict[str, Any], labor: str, want: int,
                why: str, supply: str = "wood supply"
                ) -> Optional[dict[str, Any]]:
    """One labor_toggle step toward ``want`` holders, or None.

    Candidate order is the planner's labor rules': stress-aware
    ranking (category 0 and insane excluded), never children or
    babies, fail closed on a citizen without a labors list.
    """
    citizens = summary.get("citizen_list")
    if not isinstance(citizens, list):
        return None
    if _holders(citizens, labor) >= want:
        return None
    candidates = [
        c for c in citizens
        if isinstance(c, dict) and _is_int(c.get("id"))
        and isinstance(c.get("labors"), list)
        and labor not in c["labors"]
        and c.get("profession") not in _NONWORKING]
    if not candidates:
        return None
    try:
        from .stress import rank_candidates
        candidates = rank_candidates(candidates)
    except Exception:  # noqa: BLE001 - malformed record: no toggle
        return None
    if not candidates:
        return None
    chosen = candidates[0]
    name = chosen.get("name") or f"#{chosen['id']}"
    return {
        "priority": 2, "domain": "needs",
        "decision": f"enable {labor} on {name} ({supply})",
        "reason": (f"{why} and only "
                   f"{_holders(citizens, labor)} citizen(s) hold "
                   f"{labor} (want {want}) — {name} lacks it"),
        "action": "labor_toggle",
        "kwargs": {"unit": chosen["id"], "labor": labor,
                   "on": True},
        "goal_key": f"labor:{labor}:{chosen['id']}"}


def _valid_box(box: Any) -> Optional[tuple[int, ...]]:
    if (isinstance(box, (list, tuple)) and len(box) == 6
            and all(_is_int(v) for v in box)):
        return tuple(box)
    return None


def wood_supply_steps(summary: Any, chop_box: Any,
                      wood_box: Any,
                      food_box: Any = None,
                      claimed_stockpile_pos: Any = ()
                      ) -> list[dict[str, Any]]:
    """The wood-supply steps for one tick, or [].

    Fires only below WOOD_FLOOR with a known wood level and
    living citizens. Steps run in PARALLEL (the warn-brew
    shape): a CUTWOOD toggle when woodcutters are short, a
    designate_chop on the daemon-derived tree box when the
    in-flight FellTree jobs do not already cover the deficit,
    a wood stockpile when none exists (so felled logs are
    hauled in instead of lying where they fall), and a
    HAUL_WOOD toggle when nobody can haul. A missing chop box
    is a held log naming the block, never silence and never a
    guessed box; a missing stockpile site is silence here (the
    pile is storage, not supply — the logs are usable on the
    ground, and the held-log shape would spam every tick the
    site derivation is cold). The stockpile step never takes
    the food pile's box while the food pile is still missing,
    and never a pos another decision this tick claimed.
    """
    if not isinstance(summary, dict):
        return []
    wood = summary.get("wood")
    if not _is_int(wood):
        return []
    below_floor = wood < WOOD_FLOOR
    if not below_floor \
            and summary.get("wood_stockpile") is not False:
        return []
    if summary.get("has_stocks") is False:
        return []
    citizens = summary.get("citizens")
    if summary.get("has_units") and not (
            _is_int(citizens) and citizens > 0):
        return []
    deficit = WOOD_FLOOR - wood
    why = (f"wood {wood}u, below the {WOOD_FLOOR}u reserve "
           f"floor (barrels/beds/door/shelter wall all draw on "
           f"the same logs)" if below_floor else
           f"wood {wood}u in stock")
    # RR4-4: summary wood is reachable; name the stranded
    # remainder so felling against a rich headline is legible.
    _stranded = summary.get("wood_unreachable")
    if _is_int(_stranded) and _stranded > 0:
        why += (f"; {_stranded}u more stranded out of reach "
                f"(not usable stock)")
    steps: list[dict[str, Any]] = []

    jobs = summary.get("jobs")
    fell = sum(1 for j in jobs
               if isinstance(j, dict)
               and j.get("type") == "FellTree") \
        if isinstance(jobs, list) else 0
    # Woodcutters: one standing want; a second once a real
    # felling backlog exists (one feller working a queue of
    # 3+ trees is the bottleneck, the herbalist-backlog
    # shape). One toggle per tick.
    want_cutters = 2 if fell >= 3 else 1
    step = (_labor_step(summary, "CUTWOOD", want_cutters, why)
            if below_floor else None)
    if step is not None:
        steps.append(step)

    # Felling: in-flight FellTree jobs cover the deficit at
    # LOGS_PER_TREE each; designate only the shortfall, and
    # never into a full backlog.
    if below_floor and fell < FELL_BACKLOG_CAP \
            and wood + fell * LOGS_PER_TREE < WOOD_FLOOR:
        box = _valid_box(chop_box)
        if box is not None:
            steps.append({
                "priority": 2, "domain": "needs",
                "decision": "fell trees for wood",
                "reason": (f"{why}; {fell} FellTree job(s) "
                           f"queued cover ~"
                           f"{fell * LOGS_PER_TREE}u of the "
                           f"{deficit}u deficit — designate "
                           f"the nearest trees at {list(box)}"),
                "action": "designate_chop",
                "kwargs": {"box": list(box)},
                "goal_key": "wood:chop"})
        elif wood < 3:
            # Held log only when wood cannot cover one barrel
            # batch: below the floor but at/above 3 the next
            # derivation may still name trees, and a log every
            # tick would spam the journal (the safety net
            # already drops held logs on model ticks).
            held = (f"{why} and no chop box was derived (no "
                    f"unmarked trees found, or the tree probe "
                    f"failed) — felling is held until the "
                    f"derivation names trees; barrels/beds "
                    f"will stall on wood meanwhile")
            steps.append({
                "priority": 2, "domain": "needs",
                "decision": "wood felling held (no trees)",
                "reason": held, "action": "log",
                "kwargs": {"message": held},
                "goal_key": "wood:chop:held"})

    # Storage: a wood pile gets logs hauled to one place near
    # the carpenter instead of scattered at the felling site.
    # Standing infrastructure like the food pile, NOT gated on
    # the floor: live scratch 2026-12-13 the first pile attempt
    # failed site-not-free (a unit on the site), wood then rose
    # past the floor on felled logs, and a floor-gated pile
    # step would never have retried.
    if summary.get("wood_stockpile") is False:
        box = _valid_box(wood_box)
        food = _valid_box(food_box)
        claimed = {tuple(p) for p in claimed_stockpile_pos
                   if isinstance(p, (list, tuple))
                   and len(p) == 3 and all(_is_int(v) for v in p)} \
            if isinstance(claimed_stockpile_pos,
                          (list, tuple, set, frozenset)) else set()
        if box is not None and not (
                summary.get("food_stockpile") is False
                and food is not None and box == food) \
                and (box[0], box[1], box[2]) not in claimed:
            steps.append({
                "priority": 2, "domain": "needs",
                "decision": "create a wood stockpile",
                "reason": (f"{why} and no wood stockpile "
                           f"exists — felled logs lie where "
                           f"they fall and the carpenter "
                           f"fetches each one from the felling "
                           f"site; a wood pile near the fort "
                           f"gets them hauled in"),
                "action": "create_stockpile",
                "kwargs": {"category": "wood",
                           "pos": [box[0], box[1], box[2]],
                           "width": box[3] - box[0] + 1,
                           "height": box[4] - box[1] + 1},
                "goal_key": "wood:stockpile"})

    # Hauling: only when literally nobody holds HAUL_WOOD —
    # the embark default has it on everyone, so this is the
    # stripped-labor recovery, not a standing want.
    if below_floor and _holders(
            summary.get("citizen_list"), "HAUL_WOOD") == 0:
        step = _labor_step(summary, "HAUL_WOOD", 1, why)
        if step is not None:
            steps.append(step)
    return steps


def score_chop_field(
        field: Any, levels: Any,
        centre: Optional[tuple[int, int]],
        jobbed: Any, deficit: int
        ) -> tuple[Optional[tuple[int, ...]], list[str]]:
    """Score a tree field into a chop box.

    ``field`` is probe_trees.lua's parsed field: (x, y, z,
    flags) tuples, flags bit 1 = marked. ``jobbed`` is the set
    of tiles with a queued FellTree job (applied fresh, the
    gather derivation's shape — the game clears the mark when
    the job spawns, so the flag alone cannot mean "already
    designated"). The box is the tight bbox of a greedy nearest
    cluster of unmarked, unjobbed trees covering the deficit
    at LOGS_PER_TREE each: start at the tree nearest the fort
    centre, repeatedly add the tree nearest the cluster. A
    tight bbox marks only the trees it must (an 11x11 rect in
    dense forest would clear-cut far past the deficit), and
    any extra tree the bbox happens to include is counted —
    the cluster stops growing once the bbox itself covers the
    need. Returns (box, per-level diag outcomes); box is None
    when no unmarked tree exists on any candidate level.
    Malformed input degrades to (None, []), never raises.
    """
    if not isinstance(field, (list, tuple)) \
            or not isinstance(levels, (list, tuple)) \
            or not _is_int(deficit) or deficit <= 0:
        return None, []
    jobbed_set = {tuple(p) for p in jobbed
                  if isinstance(p, (list, tuple)) and len(p) == 3
                  and all(_is_int(v) for v in p)} \
        if isinstance(jobbed, (list, tuple, set, frozenset)) \
        else set()
    need_trees = -(-deficit // LOGS_PER_TREE)
    cx, cy = centre if (isinstance(centre, (list, tuple))
                        and len(centre) == 2
                        and all(_is_int(v) for v in centre)) \
        else (96, 96)
    outcomes: list[str] = []
    best: Optional[tuple[tuple[int, int], tuple[int, ...]]] = None
    for z in levels:
        if not _is_int(z):
            continue
        trees: list[tuple[int, int]] = []
        total = 0
        for entry in field:
            if not (isinstance(entry, (list, tuple))
                    and len(entry) == 4
                    and all(_is_int(v) for v in entry)):
                continue
            x, y, ez, flags = entry
            if ez != z:
                continue
            total += 1
            if flags & 1 or (x, y, z) in jobbed_set:
                continue
            trees.append((x, y))
        outcomes.append(
            f"z{z}: ok=True total={total} "
            f"unmarked={len(trees)} need_trees={need_trees}")
        if not trees:
            continue
        # Greedy nearest cluster from the tree nearest centre.
        pool = sorted(set(trees),
                      key=lambda p: ((p[0] - cx) ** 2
                                     + (p[1] - cy) ** 2, p))
        cluster = [pool.pop(0)]
        while len(cluster) < need_trees and pool:
            def _dist(p: tuple[int, int]) -> tuple[int, tuple]:
                return (min((p[0] - q[0]) ** 2
                            + (p[1] - q[1]) ** 2
                            for q in cluster), p)
            nxt = min(pool, key=_dist)
            pool.remove(nxt)
            cluster.append(nxt)
            # Trees the bbox already covers count toward the
            # need — stop when it covers enough on its own.
            x0 = min(p[0] for p in cluster)
            x1 = max(p[0] for p in cluster)
            y0 = min(p[1] for p in cluster)
            y1 = max(p[1] for p in cluster)
            covered = sum(1 for p in set(trees)
                          if x0 <= p[0] <= x1
                          and y0 <= p[1] <= y1)
            if covered >= need_trees:
                break
        x0 = min(p[0] for p in cluster)
        x1 = max(p[0] for p in cluster)
        y0 = min(p[1] for p in cluster)
        y1 = max(p[1] for p in cluster)
        dist2 = (cluster[0][0] - cx) ** 2 \
            + (cluster[0][1] - cy) ** 2
        key = (dist2, (x1 - x0 + 1) * (y1 - y0 + 1))
        box = (x0, y0, z, x1, y1, z)
        if best is None or key < best[0]:
            best = (key, box)
    return (best[1] if best is not None else None), outcomes
