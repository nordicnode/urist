"""LP-13 deeper-stone dig: the stage machine that takes the fort
from the dug-out z174 soil room to stone at z173. Pure functions
only — no harness imports, no RPC, no live game.

Why this module exists (live fort Erushtathtat, verified by the
coordinator 2026-11-29): stone is 0; the kitchen build needs
stone >= 1 (planner.py:812-819) and the mason's workshop needs a
boulder (actions.WORKSHOP_CATALOG "mason": BOULDER), so with no
stone there is no kitchen (cooking, the food multiplier,
unreachable), no mason's (no slabs, no stone crafts), and no stone
constructions. The z174 room is dug and the dig site is exhausted
(daemon._derive_dig_site returns None once the room centre reads
open) — the existing three-stage dig (down-stair at z175, up-stair
at z174, room at z174; LP-10, FARMING.md sequence) has run out of
fort to dig. The room is soil, so stone should be one level down:
the embark has deep metal/flux (per the LP-10 follow-up).

The deep dig reuses the same three stages, one level down, on the
same stair column (sx, sy):

    deep_stairs   down-stair at (sx, sy, 174) — the room floor
    deep_upstairs up-stair   at (sx, sy, 173) — a down-stair does
                  NOT open the tile below (LP-10)
    deep_room     dig the room at z173 (derive_room_box off the
                  (sx, sy, 174) stair, same call as the z174 room)

Stage advance is by JOB COMPLETION, not by tile class: the z174
landing tile already reads "passage" (it is the up-stair landing),
so its class cannot tell "down-stair designated" from "down-stair
dug" — the same class signal that stages the surface dig
(floor -> passage) does not exist one level down. The daemon
therefore tracks ``deep_stage`` in its cached dig-site dict and
advances it when the stage's dig job leaves the jobs list (the
same end-effect check TASK_DEFS uses: a job that disappears was
worked). This module is the pure transition table; the daemon owns
the state (see INTEGRATION.md).

Each plan dict carries exactly the kwargs dig_to_completion needs
(box, mode, surface_z, entrance) plus the stage name and a reason,
so the coordinator can lift it into decide()'s §5 expansion rule.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "DEEP_STAGES",
    "OPEN_CLASSES",
    "is_open",
    "deep_room_box",
    "deep_dig_plan",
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
    room (x0, y0, z, x1, y1, z), surface_z. Returns the cleaned
    parts, or None when anything is malformed — digging blind is
    worse than not digging (planner.py:114)."""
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
    return {"stairs": stairs, "room": room, "surface_z": surface_z}


def deep_room_box(room_box: Any) -> Optional[tuple[int, ...]]:
    """Shift a dug room box one level down: the z174 room box
    becomes the z173 room box. Validates the input (6 ints, flat:
    z0 == z1) and returns None when malformed. The daemon normally
    derives the z173 room fresh with digging.derive_room_box off
    the (sx, sy, 174) stair (the §7.2-clean rectangle beside the
    stair, same call as the z174 room); this is the arithmetic
    check that a daemon-supplied box is actually one level below
    the room it claims to extend."""
    room = _ints(room_box, 6)
    if room is None or room[2] != room[5]:
        return None
    return (room[0], room[1], room[2] - 1,
            room[3], room[4], room[5] - 1)


def deep_dig_plan(dig_site: Any, deep_stage: Any,
                  deep_room: Any = None,
                  room_173_centre_class: Any = None
                  ) -> Optional[dict[str, Any]]:
    """The next deep-dig plan, or None when there is none.

    ``dig_site`` is the daemon's current dig site (stairs at the
    surface, room at z174, stage "room" — the deep dig only starts
    once that room is dug, which the caller establishes from the
    room-centre class before calling). ``deep_stage`` is the
    daemon-tracked stage (None means "start the deep dig").
    ``deep_room`` is the derive_room_box result at z173 (needed
    only for the deep_room stage). ``room_173_centre_class`` is
    the column.lua class at the deep room's centre: when it reads
    open, the deep room is dug and the site is exhausted (None).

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
    room_z = site["room"][2]
    entrance = [sx, sy]
    surface_z = site["surface_z"]
    if deep_stage == "deep_stairs":
        return {
            "stage": "deep_stairs",
            "box": [sx, sy, room_z, sx, sy, room_z],
            "mode": "down-stair",
            "surface_z": surface_z,
            "entrance": entrance,
            "reason": ("stone 0u and the z174 room is dug out — "
                       "carry the stair column one level down: "
                       "down-stair on the room floor"),
        }
    if deep_stage == "deep_upstairs":
        return {
            "stage": "deep_upstairs",
            "box": [sx, sy, room_z - 1, sx, sy, room_z - 1],
            "mode": "up-stair",
            "surface_z": surface_z,
            "entrance": entrance,
            "reason": ("stone 0u — the deep down-stair is dug, so "
                       "carve the up-stair on the tile directly "
                       "below it (a down-stair does not open the "
                       "tile below)"),
        }
    # deep_room.
    if is_open(room_173_centre_class):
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
        "reason": ("stone 0u — stair column open to z173, dig the "
                   "room out below it for stone"),
    }
