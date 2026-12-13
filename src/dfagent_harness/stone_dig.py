"""LP-13 deeper-stone dig: the stage machine that takes the fort
from the dug-out soil room to stone one level down. Pure functions
only — no top-level harness imports, no RPC, no live game
(dig_gate lazy-imports .stress inside the function, so the module
stays importable without the harness).

Why this module exists (live fort Erushtathtat, verified by the
coordinator 2026-11-29): stone is 0; the kitchen build needs
stone >= 1 (planner.py:812-819) and the mason's workshop needs a
boulder (actions.WORKSHOP_CATALOG "mason": BOULDER), so with no
stone there is no kitchen (cooking, the food multiplier,
unreachable), no mason's (no slabs, no stone crafts), and no stone
constructions. The dug room is dug and the dig site is exhausted
(daemon._derive_dig_site returns None once the room centre reads
open) — the existing three-stage dig (down-stair at the surface,
up-stair one level down, room one level down; LP-10, FARMING.md
sequence) has run out of fort to dig. The room is soil, so stone
should be one level down: the embark has deep metal/flux (per the
LP-10 follow-up). (The code is level-relative — ``room_z`` is the
dug room's level on whatever fort it runs on. S1, live 2026-12-02:
room at z54, deep room at z53.)

The deep dig reuses the same three stages, one level down, on a
room-floor tile beside the stair column (``deep_xy``) — NOT on the
stair column itself:

    deep_stairs   down-stair at (dx, dy, room_z) — a floor tile in
                  the dug room, beside the stair
    deep_upstairs up-stair   at (dx, dy, room_z - 1) — a down-stair
                  does NOT open the tile below (LP-10)
    deep_room     dig the room at room_z - 1 (derive_room_box off
                  the (dx, dy, room_z) tile, same call as the dug
                  room)

CORRECTION 2026-11-29 (live, decision 1034): the first version
put the deep down-stair on the stair column (sx, sy, room_z). The
gate was fixed to accept a "passage" landing as standable, but
the designation itself refuses it — "not all tiles are a valid
shape for DownStair" — because the landing is the up-stair, not
a floor. A down-stair is designated through a FLOOR, so the deep
column stands on a floor tile in the room (live column probe:
(95, 96) and (96, 96) read "floor" at the room level; (95, 95)
reads "passage"). ``deep_column_tile`` picks that tile; the
daemon derives it once when the site goes deep and keeps it for
the whole deep dig.

Stage advance is by TILE CLASS, like the shallow machine (G4,
2026-12-02). The first version advanced by JOB COMPLETION — the
stage's Dig job had to be SEEN in the snapshot jobs list and
then leave it — on the theory that the stair column's class
cannot tell "down-stair designated" from "down-stair dug".
That theory was about the STAIR column, not the deep column:
at ``deep_xy`` the classes are unambiguous (a dug down-stair
reads "passage", the undug room floor reads "floor"; a dug
up-stair reads "passage", the solid tile below reads "soil" /
"stone"). And job observation deadlocks on a fast fort:
``dig_to_completion`` spawns the job and waits for completion
INSIDE one daemon tick, so the job never appears in any
snapshot's jobs list — the stage never advances and the planner
retries the already-dug tile forever (S1, live 2026-12-02,
decisions 150/152/158). The daemon therefore derives the stage
fresh every tick from one column read at ``deep_xy`` (see
daemon._deep_advance); this module stays the pure transition
table and the daemon owns the state (see
docs/integrations/INTEGRATION-G4-deep-dig-stage-stuck.md).

Each plan dict carries exactly the kwargs dig_to_completion needs
(box, mode, surface_z, entrance) plus the stage name and a reason,
so the coordinator can lift it into decide()'s §5 expansion rule.
The reasons name the ACTUAL room level (room_z), never a stale
fort's level: on S1 the reason says "the z54 room".
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "DEEP_STAGES",
    "OPEN_CLASSES",
    "is_open",
    "deep_room_box",
    "dig_gate",
    "deep_column_tile",
    "deep_dig_plan",
    "shallow_dig_plan",
    "next_dig_plan",
]

#: The deep stages, in order. The planner's goal_key for all three
#: stays "expansion:dig" (same as the surface dig) so the existing
#: backoff/loop-detector identity covers the deep dig too.
DEEP_STAGES = ("deep_stairs", "deep_upstairs", "deep_room")

#: Tile classes that count as "dug open". Same set as
#: daemon._derive_dig_site's ``_open`` (2026-11-29): a dug stair or
#: an open tile at the level, never a solid floor.
OPEN_CLASSES = frozenset((
    "floor", "passage", "air", "open space", "open sky",
    "cavern space",
))


def is_open(tile_class: Any) -> bool:
    """True when a column.lua tile class reads as dug open."""
    return isinstance(tile_class, str) and tile_class in OPEN_CLASSES


def _ints(value: Any, length: int) -> Optional[tuple[int, ...]]:
    """A tuple/list of exactly ``length`` ints (bools are not ints),
    or None. Malformed input fails closed, never raises."""
    if not isinstance(value, (list, tuple)) or len(value) != length:
        return None
    if any(not isinstance(v, int) or isinstance(v, bool)
           for v in value):
        return None
    return tuple(value)


def _dig_site(dig_site: Any) -> Optional[dict[str, Any]]:
    """Validate the daemon's dig-site dict: stairs (x, y, z),
    room (x0, y0, z, x1, y1, z), surface_z, deep_xy (x, y) — the
    room-floor tile the deep column stands on. Returns the cleaned
    parts, or None when anything is malformed — digging blind is
    worse than not digging (planner.py:114). A deep site without
    deep_xy is malformed: the stair column reads "passage" and a
    down-stair designation refuses it (live, decision 1034), so
    there is no safe fallback to the column."""
    if not isinstance(dig_site, dict):
        return None
    stairs = _ints(dig_site.get("stairs"), 3)
    room = _ints(dig_site.get("room"), 6)
    deep_xy = _ints(dig_site.get("deep_xy"), 2)
    surface_z = dig_site.get("surface_z")
    if stairs is None or room is None or deep_xy is None:
        return None
    if not isinstance(surface_z, int) or isinstance(surface_z, bool):
        return None
    if room[2] != room[5]:
        return None
    return {"stairs": stairs, "room": room, "surface_z": surface_z,
            "deep_xy": deep_xy}


def deep_column_tile(room: Any, stairs: Any, class_at: Any,
                     occupied: Any = None
                     ) -> Optional[tuple[int, int]]:
    """The deep down-stair tile: the room-floor tile nearest the
    stair column, excluding the stair tile itself.

    ``room`` is the dug room box [x0, y0, z, x1, y1, z];
    ``stairs`` is (sx, sy, sz); ``class_at`` is a callable
    (x, y, z) -> column.lua tile class (or None). Candidates are
    the room's tiles in order of increasing Manhattan distance
    from the stair. The stair tile itself is never a candidate:
    it reads "passage" (the up-stair landing) and a down-stair
    designation refuses it (found live 2026-11-29, decision
    1034: "not all tiles are a valid shape for DownStair").

    Resume before starting over (dig-ok1-stone, proven live
    2026-12-08 on the scratch fort): ``deep_xy`` is memory-only
    in the daemon, so a restart re-derives it. The old rule —
    nearest "floor" — skipped every column whose down-stair was
    already dug (it reads "passage"), reset the stage to
    deep_stairs, and carved one more soil-floor down-stair
    (ok=1, stone 0) per restart; the S2 room floor held ten
    such stairs with no deep room. So an unfinished column
    wins over a fresh floor, nearest first within each tier:
    (1) "passage" at the room level with solid tile below —
    down-stair dug, up-stair not (stage deep_upstairs);
    (2) "passage" with open tile below and solid neighbours
    below — both stairs dug, room not started (deep_room);
    (3) "floor" — a fresh column (deep_stairs). A column whose
    room is already dug (open neighbours below) is complete
    and never re-picked: tier 3 starts the next column, so a
    later stone shortage still digs. Returns None when no
    candidate qualifies, or on malformed input — the deep dig
    then does not start rather than digging blind. A class_at
    failure for one tile skips that tile, never the whole
    scan. Never raises.
    """
    room_box = _ints(room, 6)
    stair = _ints(stairs, 3)
    if room_box is None or stair is None or not callable(class_at):
        return None
    if room_box[2] != room_box[5]:
        return None
    x0, y0, z, x1, y1, _z1 = room_box
    sx, sy, _sz = stair
    # Tiles a building stands on at the room level are never
    # candidates: a farm plot's floor reads "floor", and the
    # game cancels a dig designation on a building tile (live
    # scratch 2026-12-13: deep column (96,94,54) under FarmPlot
    # #17 refused every tick, stone stuck at 0). Malformed
    # occupied entries are ignored, never fatal.
    blocked: set[tuple[int, int]] = set()
    if isinstance(occupied, (list, tuple, set, frozenset)):
        for entry in occupied:
            pair = _ints(entry, 2)
            if pair is not None:
                blocked.add((pair[0], pair[1]))
    # Fresh-floor candidates reach past the room box: once
    # every room-floor tile is a column, a farm plot, or a
    # stockpile, the site read exhausted with stone still
    # below the reserve floor (live scratch 2026-12-13:
    # stone 5u, "no derived dig site"). Dug floor beside the
    # room (shelter room, corridors) columns just as well;
    # only "floor" tiles qualify, so solid ground outside
    # the room never matches. Passage-resume tiers stay
    # inside the room box, where a passage is a deep column
    # and not some other stair.
    margin = 4
    candidates = [(x, y)
                  for x in range(x0 - margin, x1 + margin + 1)
                  for y in range(y0 - margin, y1 + margin + 1)
                  if (x, y) != (sx, sy) and (x, y) not in blocked]
    candidates.sort(key=lambda p: (abs(p[0] - sx) + abs(p[1] - sy),
                                   p[0], p[1]))
    def _cls(x: int, y: int, zz: int) -> Any:
        try:
            return class_at(x, y, zz)
        except Exception:  # noqa: BLE001 - unreadable skips the tile
            return None

    def _solid(cls: Any) -> bool:
        return isinstance(cls, str) and not is_open(cls)

    tiers: list[Optional[tuple[int, int]]] = [None, None, None,
                                              None]
    for x, y in candidates:
        cls = _cls(x, y, z)
        if cls == "floor":
            # Prefer a fresh column over undug stone: floor
            # whose tile below and its neighbours are solid.
            # Floor over the already-dug deep room yields a
            # room box overlapping dug space and ~1 boulder
            # per column (live scratch 2026-12-13: stone
            # 3u -> 6u across five columns).
            if tiers[2] is None and _solid(_cls(x, y, z - 1)) \
                    and all(_solid(_cls(x + dx, y + dy, z - 1))
                            for dx, dy in ((1, 0), (-1, 0),
                                           (0, 1), (0, -1))):
                tiers[2] = (x, y)
            elif tiers[3] is None:
                tiers[3] = (x, y)
            continue
        if cls != "passage":
            continue
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            continue
        below = _cls(x, y, z - 1)
        if _solid(below):
            if tiers[0] is None:
                tiers[0] = (x, y)
        elif is_open(below) and tiers[1] is None and all(
                _solid(_cls(x + dx, y + dy, z - 1))
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))):
            tiers[1] = (x, y)
        if tiers[0] is not None:
            break  # nearest tier-1 column; nothing beats it
    for tile in tiers:
        if tile is not None:
            return tile
    return None


def deep_room_box(room_box: Any) -> Optional[tuple[int, ...]]:
    """Shift a dug room box one level down: the dug room box
    becomes the room box one level below it. Validates the input
    (6 ints, flat: z0 == z1) and returns None when malformed. The
    daemon normally derives the deep room fresh with
    digging.derive_room_box off the (dx, dy, room_z) stair (the
    §7.2-clean rectangle beside the stair, same call as the dug
    room); this is the arithmetic check that a daemon-supplied box
    is actually one level below the room it claims to extend."""
    room = _ints(room_box, 6)
    if room is None or room[2] != room[5]:
        return None
    return (room[0], room[1], room[2] - 1,
            room[3], room[4], room[5] - 1)


def deep_dig_plan(dig_site: Any, deep_stage: Any,
                  deep_room: Any = None,
                  deep_room_centre_class: Any = None
                  ) -> Optional[dict[str, Any]]:
    """The next deep-dig plan, or None when there is none.

    ``dig_site`` is the daemon's current dig site (stairs at the
    surface, room at room_z, stage "room" — the deep dig only starts
    once that room is dug, which the caller establishes from the
    room-centre class before calling). ``deep_stage`` is the
    daemon-tracked stage (None means "start the deep dig").
    ``deep_xy`` is the room-floor tile the deep column stands on
    (daemon-derived via deep_column_tile, carried on the site
    dict) — the deep_stairs box is that tile, NOT the stair
    column: the column reads "passage" and a down-stair
    designation refuses it (live, decision 1034). ``deep_room``
    is the derive_room_box result one level below the dug room
    (needed only for the deep_room stage).
    ``deep_room_centre_class`` is the column.lua class at the deep
    room's centre: when it reads open, the deep room is dug and
    the site is exhausted (None).

    Returns {"stage", "box", "mode", "surface_z", "entrance",
    "reason"} — the dig_to_completion kwargs — or None for an
    unknown stage, a malformed site/box, a missing deep room, or
    a finished deep room. Never raises.
    """
    site = _dig_site(dig_site)
    if site is None:
        return None
    if deep_stage is None:
        deep_stage = "deep_stairs"
    if deep_stage not in DEEP_STAGES:
        return None
    sx, sy, _sz = site["stairs"]
    dx, dy = site["deep_xy"]
    room_z = site["room"][2]
    entrance = [sx, sy]
    surface_z = site["surface_z"]
    if deep_stage == "deep_stairs":
        return {
            "stage": "deep_stairs",
            "box": [dx, dy, room_z, dx, dy, room_z],
            "mode": "down-stair",
            "surface_z": surface_z,
            "entrance": entrance,
            "reason": (f"stone 0u and the z{room_z} room is dug "
                       "out — carry the stair column one level "
                       "down: down-stair on the room floor at "
                       f"({dx}, {dy}, {room_z})"),
        }
    if deep_stage == "deep_upstairs":
        return {
            "stage": "deep_upstairs",
            "box": [dx, dy, room_z - 1, dx, dy, room_z - 1],
            "mode": "up-stair",
            "surface_z": surface_z,
            "entrance": entrance,
            "reason": ("stone 0u — the deep down-stair is dug, so "
                       "carve the up-stair on the tile directly "
                       "below it (a down-stair does not open the "
                       "tile below)"),
        }
    # deep_room.
    if is_open(deep_room_centre_class):
        return None
    room = _ints(deep_room, 6)
    if room is None or room[2] != room[5] \
            or room[2] != room_z - 1:
        return None
    return {
        "stage": "deep_room",
        "box": list(room),
        "mode": "dig",
        "surface_z": surface_z,
        "entrance": entrance,
        "reason": (f"stone 0u — stair column open to z{room_z - 1}, "
                   "dig the room out below it for stone"),
    }


def shallow_dig_plan(dig_site: Any) -> Optional[dict[str, Any]]:
    """The next shallow-dig plan, or None when there is none.

    The shallow stages (LP-10, FARMING.md sequence) off the
    daemon's derived dig site: "stairs" digs the down-stair at
    the surface; "upstairs" carves the up-stair on the tile
    directly below it (a down-stair does NOT open the tile
    below); "room" digs the room out below it. The stage comes
    from ``dig_site["stage"]`` (the daemon stages it fresh every
    tick from the tile classes at the stair column); an unknown
    or missing stage means "stairs" — the gate is the backstop
    and refuses a wrong guess as a precondition, never a crash.

    Returns the same plan shape as :func:`deep_dig_plan`
    ({"stage", "box", "mode", "surface_z", "entrance",
    "reason"}) — the dig_to_completion kwargs plus the stage
    name and a reason. The box/mode/stage construction is the
    same table the planner's §5 rule uses inline: the
    agreement test in tests/test_prerequisite_chain.py pins
    the two together, so a change to one without the other
    fails the suite instead of drifting silently. A malformed
    site (no stairs/room/surface_z, or a non-flat room) is
    None — digging blind is worse than not digging.
    """
    if not isinstance(dig_site, dict):
        return None
    stairs = _ints(dig_site.get("stairs"), 3)
    room = _ints(dig_site.get("room"), 6)
    surface_z = dig_site.get("surface_z")
    if stairs is None or room is None:
        return None
    if not isinstance(surface_z, int) or isinstance(surface_z, bool):
        return None
    if room[2] != room[5]:
        return None
    sx, sy, sz = stairs
    entrance = [sx, sy]
    stage = dig_site.get("stage")
    if stage == "upstairs":
        return {
            "stage": "upstairs",
            "box": [sx, sy, sz - 1, sx, sy, sz - 1],
            "mode": "up-stair",
            "surface_z": surface_z,
            "entrance": entrance,
            "reason": ("stone 0u — the down-stair is dug, so "
                       "carve the up-stair on the tile directly "
                       "below it (a down-stair does not open the "
                       "tile below)"),
        }
    if stage == "room":
        return {
            "stage": "room",
            "box": list(room),
            "mode": "dig",
            "surface_z": surface_z,
            "entrance": entrance,
            "reason": ("stone 0u — the down-stair is dug, so dig "
                       "the 7x7 room out below it for stone and "
                       "farm space"),
        }
    return {
        "stage": "stairs",
        "box": [sx, sy, sz, sx, sy, sz],
        "mode": "down-stair",
        "surface_z": surface_z,
        "entrance": entrance,
        "reason": ("stone 0u — no mason/kitchen/still-from-stone "
                   "until the fort digs below the surface"),
    }


def next_dig_plan(dig_site: Any) -> Optional[dict[str, Any]]:
    """The next dig plan for a derived dig site, shallow or deep.

    A ``deep`` site goes through :func:`deep_dig_plan` (the
    deep fields ride on the site dict: deep_stage, deep_room,
    deep_room_centre_class); anything else goes through
    :func:`shallow_dig_plan`. Returns None when the site is
    malformed or exhausted (a finished deep room). Never raises.
    """
    if not isinstance(dig_site, dict):
        return None
    if dig_site.get("deep") is True:
        return deep_dig_plan(
            dig_site, dig_site.get("deep_stage"),
            deep_room=dig_site.get("deep_room"),
            deep_room_centre_class=dig_site.get(
                "deep_room_centre_class"))
    return shallow_dig_plan(dig_site)


def dig_gate(summary: Any, dig_site: Any) -> dict[str, Any]:
    """The shared stone-dig gate (ghost-slab-stone-zero, chain):
    whether a dig for stone can be claimed right now, and the
    §5 plan when it can. The single definition for every caller
    that digs for stone at stone 0 — planner.decide (rules 1d2
    and 4a, and §5's hold logs) and the assembler's slab-step
    suggestion — so the gate cannot drift between the decision
    and the guidance the model reads. The gates are the §5
    ones, verbatim: an able miner (stress.dig_allowed over the
    MINE holders) and a pick in play (a missing picks section
    is unknown, never a hold). Returns {"plan", "ready",
    "allowed", "no_pick", "hold_reason"}: "plan" is the
    next_dig_plan(dig_site) result when the gates pass, else
    None; "ready" is True exactly when the gates pass (an able
    miner, a pick in play) — even when no plan can be named,
    because the slab chain reads plan-None + ready-True as the
    held diagnosis ("slab:dig:held"), not silence (the merged
    ghost-slab-stone-zero shape); "allowed"/"no_pick"/
    "hold_reason" are the §5 values (allowed stays True when
    stone is not 0 or the stocks are unreadable — the gates
    only bind at stone 0).
    Never raises: a malformed summary reads as the gates
    failing (ready False, allowed False, hold reason naming
    the unreadable input), and the stress TypeError guard is
    the planner block's own (GLM T3b-2). The stress import is
    lazy so this module stays importable without the harness.
    """
    out: dict[str, Any] = {"plan": None, "ready": False,
                           "allowed": True, "no_pick": False,
                           "hold_reason": None}
    if not isinstance(summary, dict):
        out["allowed"] = False
        out["hold_reason"] = ("no miner able to dig — the "
                              "observe summary is unreadable")
        return out
    stone = summary.get("stone")
    has_stocks = summary.get("has_stocks")
    picks = summary.get("picks") or {}
    out["no_pick"] = (isinstance(picks, dict)
                      and picks.get("in_play") == 0)
    if not (has_stocks and stone == 0):
        return out
    from .stress import dig_allowed, dig_block_reason
    mine_holders = [c for c in summary.get("citizen_list") or []
                    if isinstance(c, dict)
                    and isinstance(c.get("labors"), list)
                    and "MINE" in c["labors"]]
    try:
        out["allowed"] = dig_allowed(mine_holders)
        if not out["allowed"]:
            out["hold_reason"] = dig_block_reason(mine_holders)
    except TypeError:
        out["allowed"] = False
        out["hold_reason"] = (
            "no miner able to dig — a MINE holder's stress "
            "record is unreadable; waiting on stress recovery "
            "or migrants")
    if out["allowed"] and not out["no_pick"]:
        out["plan"] = next_dig_plan(dig_site)
        out["ready"] = True
    return out
