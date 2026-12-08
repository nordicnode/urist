"""Digging: reachability + hazard checks, completion verification,
and area-derived dig sites (the digging gap).

The gap (Mikey's question 2026-11-26): dig was designation-only
verified — no proof a Dig job spawns, a dwarf digs it, and the
terrain changes; no reachability check; no hazard check; no
completion tracking; the planner designated one hardcoded down-stair
(at Athelunol coordinates, z=42 — the wrong fort and the wrong
level).

Geometry (verified live 2026-11-26 on Erushtathtat): a dwarf stands
on the FLOOR at the surface (surface_z at the fort centre); the solid
earth below is soil (one level down) then stone. A down-stair / channel is
designated on the FLOOR tile (the surface a dwarf stands on); a
regular dig / up-stair is designated on a WALL tile. Designating a
down-stair on buried soil (one level below the surface) sets the bits
but the game never turns it into a Dig job — no dwarf can reach a
buried tile — and
``act_dig.lua`` used to reject the correct floor location (it
required WALL for every mode). Both are fixed: the shape check is
per-mode now, and this module refuses unreachable / hazardous sites
before anything is designated.

Checks (all paused reads — no game time, no drink):
- ``check_dig_site``: for one tile + mode, reads the column and
  (when given) the areas. Hazard: what is below (down-stair /
  channel), above (up-stair), or in the tile itself (dig) — magma,
  aquifer, water, and a cavern breach (§7.3: a cavern-space tile
  in the dig path, unless deliberate guarded access). New-surface
  gate (§7.2): a dig that would open a new hole to open sky away
  from the planned entrance is refused, unless it IS the entrance
  or a deliberate new entrance. Reachability: a dwarf must be able
  to stand where the digging happens — on the surface (open sky
  above) or in an area connected to the Surface. Returns a verdict,
  never a bare boolean: the reason names the hazard / the missing
  access. Building (G3, 2026-12-02): when the state's buildings
  list is given, a tile a building stands on is refused — the game
  cancels the dig there ("Inappropriate dig square"); the embark
  wagon lands on the derived stair tile, so without this the
  planner retries a doomed site forever.
- ``verify_dig``: after the dig, the designation must be gone and
  every tile must read the mode's expected post-dig class (dig to
  floor, stairs/ramp to passage, channel to air — see
  EXPECTED_DIG_CLASS). A designation that is still set, or a tile
  reading anything else, is not complete.
- ``derive_dig_site``: the planner's dig site, derived from the
  areas (the Surface area + the fort centre) instead of hardcoded
  coordinates. Returns a down-stair site on the surface and a room
  box one z-level below it.
- ``dig_to_completion`` (in actions.py): the end-to-end loop —
  designate (after the checks) -> wait for a Dig job to spawn ->
  wait for completion. Verified live when drink allows; see
  tests/test_digging_live.py.

The "open sky" / "cavern space" classes are MERGED classes
(column.merge_strata): the raw column.lua classes never contain
them (raw: soil/stone/air/floor/passage/water/magma/aquifer/
plant/mineral/hidden). The cavern gate reads the merged class.
The sky gate reads BOTH: the raw stratum at z+1 must be open
(air/passage/plant) AND its merged class must be "open sky".
Neither alone is enough — raw "air" alone fires inside a cavern,
and merged "open sky" alone fires one level below the surface
(the surface floor itself merges into the open-sky run). The air
above the surface is often cut a few levels up by a boulder or a
tree, so the test does NOT require the air to reach the column
top (that stricter test never fired live, 2026-11-28).
"""

from __future__ import annotations

from typing import Any, Optional

from dfhack_rpc import DFHackClient

from . import column as column_mod
from .actions import _run_helper
from .spatial import surface_area
from .stone_dig import DEEP_STAGES

#: How far below a down-stair / channel to look for hazards (levels).
HAZARD_LOOKAHEAD = 3


def _ints(value: Any, length: int) -> Optional[tuple[int, ...]]:
    """A tuple of exactly ``length`` ints, or None (bool is not
    an int here). Malformed site data never raises."""
    if not isinstance(value, (list, tuple)) or len(value) != length:
        return None
    out: list[int] = []
    for entry in value:
        if not isinstance(entry, int) or isinstance(entry, bool):
            return None
        out.append(entry)
    return tuple(out)


def designation_for_site(dig_site: Any
                         ) -> tuple[Optional[list[int]], Optional[str],
                                    str]:
    """The designation (box, mode) the daemon's derived dig site
    calls for, or (None, None, why) when the site cannot produce
    one.

    One mapping shared by the live decider's rewrite and the HTTP
    action route: the snapshot tells the model "propose
    designate_dig with no box or mode — the harness digs this
    site", so every model-facing path that honours that sentence
    must map the SAME derived site to the SAME designation. Deep
    sites mirror stone_dig.deep_dig_plan's boxes; the stage
    machine still owns the stage.
    """
    if not isinstance(dig_site, dict):
        return None, None, "no derived dig site"
    stairs = _ints(dig_site.get("stairs"), 3)
    if stairs is None:
        return None, None, "derived dig site has no stairs"
    if dig_site.get("deep") is True:
        deep_stage = dig_site.get("deep_stage")
        if deep_stage not in DEEP_STAGES:
            return None, None, "deep dig site has no known deep_stage"
        deep_xy = _ints(dig_site.get("deep_xy"), 2)
        if deep_xy is None:
            return None, None, "deep dig site has no deep_xy"
        dx, dy = deep_xy
        if deep_stage == "deep_room":
            room = _ints(dig_site.get("deep_room"), 6)
            if room is None:
                return None, None, "deep dig site has no deep_room"
            return list(room), "dig", ""
        room = _ints(dig_site.get("room"), 6)
        if room is None:
            return None, None, "deep dig site has no room"
        room_z = room[2]
        if deep_stage == "deep_stairs":
            return [dx, dy, room_z, dx, dy, room_z], "down-stair", ""
        return [dx, dy, room_z - 1, dx, dy, room_z - 1], "up-stair", ""
    stage = dig_site.get("stage")
    if stage == "upstairs":
        return ([stairs[0], stairs[1], stairs[2] - 1,
                 stairs[0], stairs[1], stairs[2] - 1],
                "up-stair", "")
    if stage == "room":
        room = _ints(dig_site.get("room"), 6)
        if room is None:
            return None, None, "derived dig site has no room"
        return list(room), "dig", ""
    return ([stairs[0], stairs[1], stairs[2],
             stairs[0], stairs[1], stairs[2]],
            "down-stair", "")

#: WEAPON subtype of a pick (df.item_type.WEAPON subtype: the index
#: into the weapon raws). Verified live 2026-12-02 on Udibendok:
#: ``df.global.world.raws.itemdefs.weapons[7]`` is ITEM_WEAPON_PICK
#: by direct raw-index read, and the three subtype-7 items in the
#: fort describe as copper picks — while subtype 6 is
#: ITEM_WEAPON_CROSSBOW (all 13 subtype-6 items describe as
#: crossbows). The old "subtype 6 = PICK" came from printing (i-1)
#: over a 0-based ipairs walk of the weapon raws, and it made
#: probe_picks / equip_pick / spawn_pick select crossbows. The Lua
#: helpers take this as PARAMS.pick_subtype (default 7); keep the
#: two in sync — the offline test pins both.
PICK_SUBTYPE = 7

#: The marker phrase for a dig that failed because no miner claimed
#: the job (actions.dig_to_completion fails fast on it). The
#: planner's _cause_still_holds recognises this exact phrase, so a
#: blocked dig unblocks when a miner holds a pick again — keep the
#: two in sync.
NO_PICK_CLAIM_REASON = "no miner holds a pick"

#: The marker phrase for a dig that failed because no miner claimed
#: the job ALTHOUGH a citizen holds a pick. The claim is slow, not
#: impossible: live on Udibendok 2026-12-02, a pick-holding miner
#: took ~15-25k ticks to claim a posted down-stair while busy
#: farming, and the 30 s claim watch fired first — twice (loop
#: decision 3047, and a direct call the same hour, both with the
#: census reading held_by_citizen: 1 while the reason still said
#: "no miner holds a pick"). The two phrases must stay distinct:
#: the no-pick phrase blocks the dig until a pick is held, while
#: this one must NOT block — the dig is retried next tick. The
#: planner's _cause_still_holds recognises this exact phrase — keep
#: the two in sync.
PICK_HELD_UNCLAIMED_REASON = (
    "a citizen holds a pick but no miner claimed the job")

#: The marker phrase for a dig that failed because the game
#: CANCELLED the job after it was claimed (G3, S1 2026-12-02):
#: the job and its designation are both gone while the terrain is
#: unchanged — a never-claimed job keeps both, so this triple is
#: the cancel signature, not a slow claim. Live: Fikod claimed
#: Carve Downward Staircase jobs 107/232/289 at (95, 95, 55) and
#: the game cancelled each ("Inappropriate dig square") because
#: the embark wagon stands on the tile. The planner's
#: _cause_still_holds recognises this exact phrase — keep the two
#: in sync. It must never contain either claim-watch phrase above:
#: a cancelled dig is blocked while a building overlaps the site,
#: while a slow claim is never blocked.
DIG_CANCELLED_REASON = "cancelled by the game"


def pick_census(weapons: Any) -> dict[str, int]:
    """Count picks in a probe_picks.lua ``weapons`` value.

    Returns ``{"in_play", "on_ground", "held_by_citizen",
    "forbidden"}`` over IN_PLAY picks only — an off-site pick is
    not the fort's. ``on_ground`` counts unforbidden picks lying
    on the ground; ``held_by_citizen`` counts picks in a citizen's
    inventory; ``forbidden`` counts forbidden picks (a forbidden
    pick is not fetchable, so it is never also on_ground/held).
    Records of any other subtype (a wrong-subtype list from an old
    helper — the subtype-6 crossbow list) are skipped, never
    counted as picks. A malformed value (not a list/dict, records
    not dicts) counts as no picks: a bad probe reads as "unknown",
    never as "plenty". The Lua JSON encoder returns arrays as
    string-keyed dicts, so both shapes are accepted.
    """
    counts = {"in_play": 0, "on_ground": 0, "held_by_citizen": 0,
              "forbidden": 0}
    if isinstance(weapons, dict):
        records = list(weapons.values())
    elif isinstance(weapons, list):
        records = weapons
    else:
        return counts
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if rec.get("subtype") != PICK_SUBTYPE:
            continue
        if rec.get("in_play") is not True:
            continue
        counts["in_play"] += 1
        if rec.get("forbid") is True:
            counts["forbidden"] += 1
        elif rec.get("holder_citizen") is True:
            counts["held_by_citizen"] += 1
        elif rec.get("on_ground") is True:
            counts["on_ground"] += 1
    return counts

#: CLI dig mode -> the column class a tile must read AFTER the dig
#: completes (column.lua's classifier: FLOOR shape -> 'floor',
#: RAMP / STAIR_* shapes -> 'passage', open space -> 'air'). The
#: expected post-dig class is mode-dependent (external review C4,
#: 2026-11-27): a plain dig mines a wall out and leaves a FLOOR
#: tile, a stair carves a passage, a channel opens the tile to
#: air, a ramp carves a passage. The old code checked the negative
#: (tile not in a bad set), which accepted anything else — water,
#: magma, and the never-matching display label
#: 'hidden (unrevealed)' (column.lua emits the raw class 'hidden'
#: when the tile block is nil; the merged name only exists in
#: column.py _merge_strata, which verify_dig never calls).
EXPECTED_DIG_CLASS: dict[str, frozenset[str]] = {
    "dig": frozenset({"floor"}),
    "down-stair": frozenset({"passage"}),
    "up-stair": frozenset({"passage"}),
    "up-down-stair": frozenset({"passage"}),
    "channel": frozenset({"air"}),
    "ramp": frozenset({"passage"}),
}

#: Post-dig tiletype shapes per mode (see verify_dig): the shape a
#: tile reads AFTER the carve. The column class cannot tell the
#: stair shapes apart (STAIR_UP / STAIR_DOWN / STAIR_UPDOWN all
#: read "passage"), so the carve is confirmed by shape, not class
#: — a down-stair on STAIR_UP is the stairwell extension, whose
#: carve turns the tile into STAIR_UPDOWN. The channel shape
#: RAMP_TOP is empirical (live 2026-12-05: a channelled surface
#: floor tile read RAMP_TOP / air); the class check (air) stays
#: the guard for channel, the shape only names an already-open
#: tile. A mode with several post shapes needs all of them: a
#: down-stair on STAIR_DOWN is already dug, and so is one on
#: STAIR_UPDOWN — but STAIR_UP is not (it still needs the carve).
EXPECTED_DIG_SHAPE: dict[str, frozenset[str]] = {
    "dig": frozenset({"FLOOR"}),
    "down-stair": frozenset({"STAIR_DOWN", "STAIR_UPDOWN"}),
    "up-stair": frozenset({"STAIR_UP", "STAIR_UPDOWN"}),
    "up-down-stair": frozenset({"STAIR_UPDOWN"}),
    "channel": frozenset({"RAMP_TOP"}),
    "ramp": frozenset({"RAMP"}),
}

#: Tiletype shapes each mode may be designated on — the Python
#: mirror of act_dig.lua's ``allowed`` table (keyed there by the
#: Lua mode name; DIG_MODES in actions.py maps the CLI mode to it).
#: The table is the shape gate for the race retry: a tile whose
#: current shape is not in its mode's set cannot be designated,
#: whether it was never valid (a re-run on an already-dug box) or
#: raced out from under the call (mined between verification and
#: designation). Live 2026-12-06, designate-dig-bad-tile-flake:
#: act_dig.lua refused a fully-dug Default box (all FLOOR) with
#: "not all tiles are a valid shape for Default" while
#: check_dig_box passed it — the Lua table, not the shape at
#: verification time, is what decides designatability. Keep this
#: in sync with act_dig.lua; test_actions pins the two tables
#: against each other so a drift fails the suite, not the fort.
ALLOWED_DIG_SHAPES: dict[str, frozenset[str]] = {
    "dig": frozenset({"WALL"}),
    "channel": frozenset({"FLOOR"}),
    "ramp": frozenset({"WALL", "FLOOR"}),
    "up-stair": frozenset({"WALL"}),
    "down-stair": frozenset({"FLOOR", "STAIR_UP"}),
    "up-down-stair": frozenset({"WALL", "FLOOR"}),
}

#: Modes whose carve the column class cannot see: every stair
#: shape reads "passage", so only the shape confirms the carve.
_STAIR_MODES: frozenset[str] = frozenset({
    "down-stair", "up-stair", "up-down-stair"})

#: Strata classes that are a hazard to dig into / under. "cavern
#: space" is a MERGED class (column.merge_strata), not a raw one —
#: the raw column never contains it (see the module docstring).
HAZARD_CLASSES = ("magma", "aquifer", "water", "cavern space")


def _stratum_at(col: dict[str, Any], z: int) -> Optional[dict[str, Any]]:
    """The raw stratum covering z (or None when the column has a gap
    there — the column is empty above the map top)."""
    for s in col.get("strata") or []:
        if s.get("z0", 0) <= z <= s.get("z1", 0):
            return s
    return None


def _class_at(col: dict[str, Any], z: int) -> Optional[str]:
    s = _stratum_at(col, z)
    return s.get("class") if s else None


def tile_class_at(client: DFHackClient, x: int, y: int, z: int
                  ) -> Optional[str]:
    """The tile class at one tile (paused read), or None when the
    column cannot be read. One column read covers every z at
    (x, y), so callers needing two levels at the same (x, y) make
    one call, not two. The class is the gate's own vocabulary
    ("floor", "soil", "passage", "stone", ...) — the derivation
    stages the dig on it (stairs while the stair tile is a floor,
    the room once it is a passage) instead of duplicating tile
    knowledge."""
    try:
        col = column_mod.read_column(client, x, y)
    except Exception:  # noqa: BLE001 - unreadable is "unknown"
        return None
    return _class_at(col, z)


def column_classes_at(client: DFHackClient, x: int, y: int,
                      zs: list[int]) -> dict[int, Optional[str]]:
    """The tile classes at several z levels of one column, from a
    single paused read. Unknown levels (unreadable column) map to
    None — the caller treats None as "unknown", never as a class."""
    try:
        col = column_mod.read_column(client, x, y)
    except Exception:  # noqa: BLE001 - unreadable is "unknown"
        return {z: None for z in zs}
    return {z: _class_at(col, z) for z in zs}


def _hazard_at(col: dict[str, Any], z: int,
               mclass: Optional[str] = None,
               allow_cavern: bool = False) -> Optional[str]:
    """The hazard at one level, in plain words, or None.

    Raw hazards (magma / aquifer / water) come from the raw class
    at z. The cavern breach (§7.3) comes from the MERGED class at
    z (``mclass``): a "cavern space" tile in the dig path is
    refused, unless ``allow_cavern`` — the deliberate, guarded
    cavern access the planner flags per dig, never a standing
    permission. The raw column never contains "cavern space", so
    without the merged class the gate could never fire.
    """
    cls = _class_at(col, z)
    if cls in ("magma",):
        return f"magma at z{z} — digging here hits lava"
    if cls in ("aquifer",):
        return f"aquifer rock at z{z} — digging here floods the fort"
    if cls in ("water",):
        return f"water at z{z} — digging here floods the fort"
    if mclass == "cavern space" and not allow_cavern:
        return (f"cavern space at z{z} — digging here breaks into "
                "a cavern; forgotten beasts and worse come through "
                "an open cavern")
    return None


def _merged_class_at(col: dict[str, Any], z: int,
                     surface_z: Optional[int]) -> Optional[str]:
    """The MERGED class at one level (column.merge_strata), or
    None. ``surface_z`` is the embark level; when it is None the
    local ground (column.ground_level) stands in for it, so the
    cavern / sky labels still work on a direct call with no
    surface_z. Without a surface the merge labels every open run
    "open space" and the cavern gate cannot fire — safe, since
    there is no ground to dig into either."""
    strata = col.get("strata") or []
    sz = surface_z
    if sz is None:
        sz = column_mod.ground_level(strata)
    runs = column_mod.merge_strata(strata, sz)
    for r in runs:
        if r.get("z0", 0) <= z <= r.get("z1", 0):
            return r.get("class")
    return None


def _sky_above(col: dict[str, Any], z: int,
               surface_z: Optional[int] = None) -> bool:
    """True when a dig at z would open a new hole to open sky.

    Two conditions, both needed. (1) The RAW stratum directly
    above (z+1) is open (air/passage/plant) — a solid floor there
    is the surface cap over an underground dig, not sky, so a dig
    one level below the surface does not trip this. (2) The
    MERGED class at z+1 is "open sky" — the open space above
    reaches the sky, not a cavern or a dug room (a cavern is air
    too, and a dug room's air is open space). Neither alone is
    enough: raw "air" alone fires inside a cavern, and merged
    "open sky" alone fires one level below the surface (the
    surface floor itself merges into the open-sky run). The air
    above the surface is often interrupted a few levels up by a
    boulder or a tree (a stone/passage stratum), so the test does
    NOT require the air to reach the column top — that stricter
    test never fired live (2026-11-28: the air at (110,111,176)
    is cut by stone at z177). A stairwell (passage) above counts
    as open here only when the merged class above it is open sky;
    joining an existing stairwell underground is open space, not
    open sky, so it does not trip this."""
    above = _stratum_at(col, z + 1)
    if above is None:
        return False
    if above.get("class") not in ("air", "passage", "plant"):
        return False
    return _merged_class_at(col, z + 1, surface_z) == "open sky"


def _open_above(col: dict[str, Any], z: int) -> bool:
    """True when the level above z is open space — air, passage,
    open space, cavern space, or open sky. A FLOOR above is NOT
    open: it is a slab (a second story, or the surface floor over
    a dug room), so the tile below is not on the surface and its
    reachability must be proven by the areas check instead. The
    old code counted 'floor' as open, so every buried floor under
    another floor was declared 'surface / reachable' with no
    verification at all (found live 2026-11-27 on the scratch
    fort's farm-room floor at (82,82,49))."""
    cls = _class_at(col, z + 1)
    return cls in ("air", "passage", "open space",
                   "cavern space", "open sky")


def _building_covering(buildings: Any, x: int, y: int,
                       z: int) -> Optional[dict[str, Any]]:
    """The building whose rect covers (x, y, z), or None.

    The state's buildings list carries x1/y1/x2/y2/z (+ type/id)
    per entry; a malformed entry never counts as a cover. ``None``
    (or not a list) means "unknown" — no cover, never a refusal:
    the gate only fires on buildings it can see. The game cancels
    a dig designation on a tile a building stands on (G3: the
    embark wagon on the derived stair tile, "Inappropriate dig
    square"), so a covered tile is refused before anything is
    designated."""
    if not isinstance(buildings, list):
        return None
    for b in buildings:
        if not isinstance(b, dict):
            continue
        try:
            x1, y1, x2, y2, bz = (b["x1"], b["y1"], b["x2"],
                                  b["y2"], b["z"])
        except (KeyError, TypeError):
            continue
        if any(isinstance(v, bool) or not isinstance(v, int)
               for v in (x1, y1, x2, y2, bz)):
            continue
        if bz == z and x1 <= x <= x2 and y1 <= y <= y2:
            return b
    return None


def _nearest_uncovered_tile(bbox: dict[str, Any], cx: int, cy: int,
                            z: int, buildings: Any
                            ) -> Optional[tuple[int, int]]:
    """The building-free tile in the bbox nearest (cx, cy, z).

    Chebyshev rings out from the centre; ties inside a ring go by
    Euclidean distance, then x, then y (deterministic: the same
    buildings give the same tile every tick). None when every tile
    in the bbox is covered."""
    x0 = bbox.get("x0", 0)
    y0 = bbox.get("y0", 0)
    x1 = bbox.get("x1", 191)
    y1 = bbox.get("y1", 191)
    max_ring = max(x1 - x0, y1 - y0)
    for r in range(max_ring + 1):
        cands: list[tuple[int, int, int]] = []
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                x, y = cx + dx, cy + dy
                if not (x0 <= x <= x1 and y0 <= y <= y1):
                    continue
                if _building_covering(buildings, x, y, z) is None:
                    cands.append((dx * dx + dy * dy, x, y))
        if cands:
            cands.sort()
            return (cands[0][1], cands[0][2])
    return None


def check_dig_site(client: DFHackClient, x: int, y: int, z: int,
                   mode: str,
                   areas: Optional[dict[str, Any]] = None,
                   surface_z: Optional[int] = None,
                   entrance: Optional[Any] = None,
                   allow_new_entrance: bool = False,
                   allow_cavern: bool = False,
                   buildings: Optional[Any] = None) -> dict[str, Any]:
    """Check one dig site before anything is designated.

    ``mode`` is a DIG_MODES key ('dig', 'channel', 'ramp',
    'up-stair', 'down-stair', 'up-down-stair'). Reads the column at
    (x, y) (paused read). Returns {"ok", "reachable", "hazards",
    "reason", "detail"} where "ok" is True only when the site is
    reachable AND has no hazard in the dig path. "reachable" is
    None when it cannot be determined (no areas and not on the
    surface) — the caller decides whether to proceed.

    ``entrance`` is the planned entrance position, (x, y) — the
    daemon's derived dig site, injected by the daemon, never by
    the model (a model-supplied entrance would bypass the gate).
    A dig that would open a new hole to open sky (§7.2) is refused
    unless it IS the entrance or ``allow_new_entrance`` — the
    deliberate new entrance / skylight the planner flags per dig.
    With no entrance known the gate fails closed: every surface
    dig is refused until the daemon derives one. ``allow_cavern``
    is the deliberate, guarded cavern access (§7.3), per dig.
    ``buildings`` is the state's buildings list (rects with
    type/id): a tile a building stands on is refused — the game
    cancels the dig there ("Inappropriate dig square"). None
    means the check has no building data and does not refuse on
    that ground (the claim watch is then the backstop).

    Tree trunk (2026-12-05, horizontal-surface-dig-vanishing):
    a tile whose class is "tree" (a TreeTrunk* tiletype, WALL
    shape, TREE material) is refused for every mode — the game
    never turns a dig designation there into a Dig job (it drops
    the designation and queues a FellTree chop job instead), so
    the gate refuses it naming the tree. The §7.2 / §7.3 checks
    below are untouched: a non-tree tile reaches them exactly
    as before.
    """
    try:
        col = column_mod.read_column(client, x, y)
    except Exception as exc:  # noqa: BLE001 - column failure is "unknown"
        return {"ok": False, "reachable": None, "hazards": [],
                "reason": f"column read failed: {exc}", "detail": {}}
    # G3: a building on the tile — the game cancels the dig
    # ("Inappropriate dig square"). The embark wagon lands on the
    # derived stair tile, so this fires on the fort centre of a
    # fresh fort until the wagon is deconstructed or the site
    # moves. A missing buildings list is "unknown", never a
    # refusal: the gate only fires on buildings it can see.
    covering = _building_covering(buildings, x, y, z)
    if covering is not None:
        btype = covering.get("type")
        btype = btype if isinstance(btype, str) and btype else "building"
        bid = covering.get("id")
        bname = (f"{btype} #{bid}" if isinstance(bid, int)
                 and not isinstance(bid, bool) else btype)
        return {"ok": False, "reachable": False,
                "hazards": [f"tile (x{x}, y{y}, z{z}) is occupied "
                            f"by {bname}"],
                "reason": (f"tile (x{x}, y{y}, z{z}) is occupied "
                           f"by {bname} — the game cancels a dig "
                           "designation on a tile a building stands "
                           "on"),
                "detail": {"tile_class": _class_at(col, z),
                           "building": {"type": btype, "id": bid
                                        if isinstance(bid, int)
                                        and not isinstance(bid, bool)
                                        else None}}}
    # The planned entrance, normalised to (x, y); anything
    # malformed is no entrance at all (fail closed).
    ent: Optional[tuple[int, int]] = None
    if entrance is not None:
        try:
            ent = (int(entrance[0]), int(entrance[1]))
        except (TypeError, IndexError, ValueError):
            ent = None
    hazards: list[str] = []
    detail: dict[str, Any] = {"tile_class": _class_at(col, z)}
    # Tree trunk, not stone (horizontal-surface-dig-vanishing,
    # 2026-12-05, live on Udibendok): a tree trunk reads as WALL
    # shape, so the column used to call it "stone" and the gate
    # passed a dig on it — and the game dropped the designation
    # within a tick of unpausing, queuing a FellTree chop job at
    # the tile instead (no Dig job, no cancel announcement; 7
    # instances, while the underground horizontal dig at
    # (8,87,49) carved normally). Refuse at the gate, naming the
    # tree, before the hazards / §7.2 sections — a non-tree tile
    # reaches them exactly as before.
    if detail["tile_class"] == "tree":
        reason = (f"tile (x{x}, y{y}, z{z}) is a tree trunk, not "
                  "stone — a dig designation on it never becomes "
                  "a Dig job (the game drops it and queues a "
                  "FellTree chop job instead); chop it for wood "
                  "with designate_chop, or dig stone underground")
        return {"ok": False, "reachable": False,
                "hazards": [reason],
                "reason": reason, "detail": detail}
    # -- hazards: what the dig hits ----------------------------------
    if mode in ("down-stair", "channel", "up-down-stair"):
        # Digging down: the levels below the tile. A channel removes
        # the floor AND the tile below; a down-stair opens the tile
        # below. Look HAZARD_LOOKAHEAD levels down.
        depth = 2 if mode == "channel" else HAZARD_LOOKAHEAD
        for dz in range(1, depth + 1):
            h = _hazard_at(
                col, z - dz,
                mclass=_merged_class_at(col, z - dz, surface_z),
                allow_cavern=allow_cavern)
            if h:
                hazards.append(
                    f"digging down from (x{x}, y{y}, z{z}): {h}")
    elif mode == "up-stair":
        # Digging up: the level above.
        h = _hazard_at(
            col, z + 1,
            mclass=_merged_class_at(col, z + 1, surface_z),
            allow_cavern=allow_cavern)
        if h:
            hazards.append(f"digging up from (x{x}, y{y}, z{z}): {h}")
    else:  # dig / ramp: the tile itself
        h = _hazard_at(
            col, z, mclass=_merged_class_at(col, z, surface_z),
            allow_cavern=allow_cavern)
        if h:
            hazards.append(f"digging (x{x}, y{y}, z{z}): {h}")
    # -- new-surface gate (§7.2): a dig that opens a hole to open --
    # -- sky away from the planned entrance is refused. Every --
    # -- opening is a front the fort is not defending. --
    if not allow_new_entrance and _sky_above(col, z, surface_z) and (
            ent is None or ent != (x, y)):
        if ent is None:
            hazards.append(
                "this would open a new entrance to the surface — "
                "no planned entrance is known; dig at the derived "
                "dig site instead")
        else:
            hazards.append(
                "this would open a new entrance to the surface — "
                f"the fort has an entrance already at (x{ent[0]}, "
                f"y{ent[1]})")
    # -- reachability: can a dwarf stand where the digging happens --
    reachable: Optional[bool] = None
    if mode in ("down-stair", "channel", "up-down-stair"):
        # The dwarf stands ON the tile at z (it must be a FLOOR,
        # or a PASSAGE — a stair/ramp is a surface a dwarf can
        # stand on — and digs down). A buried WALL (soil/stone
        # with no floor) has no dwarf able to dig it — that is
        # the designation that never spawns a job. The passage
        # case is how a stairwell is extended: the deep down-stair
        # (LP-13) stands on the up-stair landing at the room level,
        # which reads "passage", not "floor" — refusing it strands
        # the fort at stone 0 (found live 2026-11-29: decision 1005
        # refused exactly there). Once on a floor/passage, it must
        # be on the surface (open sky above) or inside a reachable
        # area (a dug room).
        if _class_at(col, z) in ("floor", "passage"):
            # Open sky above means the tile is on the surface — but
            # only at or above the embark level (2026-11-27,
            # external review Table 5 row 6: the surface_z
            # parameter was never used at all). Below surface_z, an
            # open space above is a dug room or a cavern, and the
            # tile's reachability must be proven by the areas check
            # instead — the old code called every such tile
            # "surface / reachable" with no verification. Hills
            # rise above the embark level, so the test is z >=
            # surface_z, not z == surface_z; a valley floor below
            # it falls through to the areas check (conservative when
            # areas are unknown, correct when they are known).
            # With no surface_z given, the old heuristic stands.
            if _open_above(col, z) and (surface_z is None
                                        or z >= surface_z):
                reachable = True
                detail["access"] = "surface (open sky above)"
            elif areas is not None:
                reachable = _in_reachable_area(areas, x, y, z)
                detail["access"] = ("in a reachable area" if reachable
                                    else "not in a reachable area")
        else:
            reachable = False
            detail["access"] = (f"tile at z{z} is "
                                f"{_class_at(col, z)}, not a floor "
                                f"or passage — "
                                f"no dwarf can stand on it to dig down")
    elif mode == "up-stair":
        # The dwarf stands below (z-1, open) and digs up — OR
        # stands on the stair above (z+1, passage) and carves
        # down into the rock below it. The second path is the
        # stairwell-extension case (clothing-weave-reachability,
        # proved live 2026-12-05: an up-stair at (96,99,49) was
        # carved while the only standable adjacent tile was the
        # down-stair at (96,99,50) directly above it — the rock
        # at z=48 below was solid, so no dwarf could have stood
        # below to dig up). Without it the check refuses every
        # up-stair in a stairwell column and the extension rule
        # can never fire through dig_to_completion.
        cls_below = _class_at(col, z - 1)
        if cls_below in ("air", "floor", "passage", "open space",
                         "cavern space", "open sky"):
            reachable = True
            detail["access"] = "open space below"
        elif _class_at(col, z + 1) == "passage":
            reachable = True
            detail["access"] = "stair above (carve down from it)"
        elif areas is not None:
            reachable = _in_reachable_area(areas, x, y, z - 1)
            detail["access"] = ("open space below, in a reachable "
                                "area" if reachable else
                                "no open space below")
    else:  # dig / ramp: the dwarf stands beside the wall, same z.
        reachable = None  # needs the neighbours; see check_dig_box
        detail["access"] = "needs a neighbouring open tile (see box)"
    ok = not hazards and reachable is not False
    if hazards:
        reason = "; ".join(hazards)
    elif reachable is False:
        reason = (f"no dwarf can reach (x{x}, y{y}, z{z}) to dig a "
                  f"{mode} — {detail.get('access', 'no access')}")
    elif reachable is None:
        reason = (f"reachability unknown for (x{x}, y{y}, z{z}) "
                  f"({mode}) — no areas data and not on the surface")
    else:
        reason = (f"(x{x}, y{y}, z{z}) {mode}: reachable, no hazard "
                  f"({detail.get('access')})")
    return {"ok": ok, "reachable": reachable, "hazards": hazards,
            "reason": reason, "detail": detail}


def _in_reachable_area(areas: dict[str, Any], x: int, y: int,
                       z: int) -> bool:
    """True when (x, y, z) is inside the Surface area's bbox, or
    inside an area connected to it through the graph. The areas are
    bbox-granularity (the flood-fill region is not stored per-block),
    so this is an approximation — the Dig job wait is the proof that
    a dwarf can actually get there."""
    area_list = areas.get("areas") or []
    # The Surface area, or the fort's main region when there is
    # none (spatial.surface_area): on a fort whose surface and
    # fort are one connected region there is no kind=="surface"
    # area, and reachability is read against that region instead.
    # The inside-a-surface early return below is unchanged: any
    # surface area still counts, not only the first. When surface
    # areas exist the last one is the graph target, as before —
    # the fallback only fires when there are none, so a
    # multi-surface fort (region5 has seven) reads exactly as
    # it did.
    surface = None
    target = None
    for a in area_list:
        if a.get("kind") == "surface":
            surface = a
        b = a.get("bbox") or {}
        inside = (b.get("x0", 0) <= x <= b.get("x1", -1)
                  and b.get("y0", 0) <= y <= b.get("y1", -1)
                  and b.get("z0", 0) <= z <= b.get("z1", -1))
        if inside:
            if a.get("kind") == "surface":
                return True
            target = a
    if surface is None:
        surface = surface_area(areas)
    if target is None or surface is None:
        return False
    # Connected to the Surface through the graph?
    graph = areas.get("graph") or {}
    seen = {target.get("id")}
    frontier = [target.get("id")]
    while frontier:
        cur = frontier.pop()
        if cur == surface.get("id"):
            return True
        for nxt in graph.get(cur) or []:
            if nxt not in seen:
                seen.add(nxt)
                frontier.append(nxt)
    return False


def check_dig_box(client: DFHackClient,
                  box: tuple[int, ...], mode: str,
                  areas: Optional[dict[str, Any]] = None,
                  surface_z: Optional[int] = None,
                  entrance: Optional[Any] = None,
                  allow_new_entrance: bool = False,
                  allow_cavern: bool = False,
                  buildings: Optional[Any] = None
                  ) -> dict[str, Any]:
    """Check every tile in a dig box (for the horizontal modes the
    reachability needs a neighbouring open tile at the same z, so
    the box check reads the neighbours too). Returns the same shape
    as check_dig_site, with the first failing tile named.
    ``entrance`` / ``allow_new_entrance`` / ``allow_cavern`` /
    ``buildings`` are passed through to check_dig_site per tile
    (see its docstring).
    """
    x0, y0, z0, x1, y1, z1 = box
    if z0 != z1:
        # A dig box is one layer (H8, 2026-11-27): the Lua helpers
        # only touch z0, so a multi-z box would check every layer
        # here and designate only one. Refuse at the boundary.
        return {"ok": False, "reachable": None, "hazards": [],
                "reason": (f"box {list(box)} spans z{z0}..z{z1}: dig "
                           "boxes are one layer (z0 must equal z1)"),
                "detail": {}}
    all_hazards: list[str] = []
    seen_unknown = False
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            for z in range(z0, z1 + 1):
                one = check_dig_site(client, x, y, z, mode,
                                     areas=areas, surface_z=surface_z,
                                     entrance=entrance,
                                     allow_new_entrance=(
                                         allow_new_entrance),
                                     allow_cavern=allow_cavern,
                                     buildings=buildings)
                all_hazards.extend(one["hazards"])
                if one["reachable"] is None:
                    seen_unknown = True
                if not one["ok"]:
                    return {"ok": False,
                            "reachable": one["reachable"],
                            "hazards": all_hazards,
                            "reason": one["reason"],
                            "detail": {"tile": [x, y, z],
                                       **one["detail"]}}
    # Horizontal modes: at least one tile in the box must have an
    # open neighbour at the same z (a dwarf stands beside the wall).
    if mode in ("dig", "ramp"):
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                for z in range(z0, z1 + 1):
                    if _has_open_neighbour(client, x, y, z):
                        return {"ok": True, "reachable": True,
                                "hazards": all_hazards,
                                "reason": (f"box {list(box)} {mode}: "
                                           "reachable, no hazard"),
                                "detail": {}}
        # Fallback (R2-14): the column model cannot see that a
        # stair tile is standable (it reads as 'soil') nor that a
        # shallow-flooded floor is standable (it reads as
        # 'water') — both blocked a real drain whose miners
        # could plainly stand there. One batch shape probe over
        # the box's perimeter neighbours; a probe failure reads
        # as no standable neighbour (fail closed, as above).
        if _box_has_standable_neighbour(client, box):
            return {"ok": True, "reachable": True,
                    "hazards": all_hazards,
                    "reason": (f"box {list(box)} {mode}: reachable "
                               f"(standable neighbour by tiletype "
                               f"shape), no hazard"),
                    "detail": {}}
        return {"ok": False, "reachable": False,
                "hazards": all_hazards,
                "reason": (f"no dwarf can reach box {list(box)} to "
                           f"dig {mode} — no open tile beside it at "
                           f"the same level"),
                "detail": {}}
    if seen_unknown:
        # A tile whose reachability could not be determined (no
        # areas, not on the surface) must not be reported as
        # verified-reachable — the old code returned a literal
        # True here (2026-11-27, external review H5). The dig
        # still proceeds (ok=True): the job wait is the proof.
        return {"ok": True, "reachable": None, "hazards": all_hazards,
                "reason": (f"box {list(box)} {mode}: reachability "
                           "unknown — no areas data and not on the "
                           "surface"),
                "detail": {}}
    return {"ok": True, "reachable": True, "hazards": all_hazards,
            "reason": f"box {list(box)} {mode}: reachable, no hazard",
            "detail": {}}


def _has_open_neighbour(client: DFHackClient, x: int, y: int,
                        z: int) -> bool:
    """True when a neighbouring tile at the same z is open space a
    dwarf can stand in (for horizontal digs)."""
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        try:
            col = column_mod.read_column(client, x + dx, y + dy)
        except Exception:  # noqa: BLE001 - a failed column is "no"
            continue
        if _class_at(col, z) in ("air", "floor", "passage",
                                 "open space", "cavern space",
                                 "open sky"):
            return True
    return False


#: Tiletype shapes a dwarf can stand on (for the box-level
#: reachability fallback below): a floor, a ramp, or a stair in
#: either direction. The column model cannot see these — a stair
#: tile reads as 'soil' and a shallow-flooded floor reads as
#: 'water' — so a dig beside a stair or beside wadeable water
#: was refused as unreachable even though a dwarf can stand
#: there (proven live, R2-14 drain). Depth is the tile's water
#: depth (flow_size 0-7); only wadeable water counts — a floor
#: under drowning-depth water is not standable.
_STANDABLE_SHAPES: frozenset[str] = frozenset({
    "FLOOR", "RAMP", "STAIR_UP", "STAIR_DOWN", "STAIR_UPDOWN"})
_WADEABLE_DEPTH = 4  # == flood.DROWNING_DEPTH (a dwarf drowns at 4+)


def tile_shapes(client: DFHackClient,
                tiles: list[tuple[int, int, int]]
                ) -> dict[tuple[int, int, int],
                          tuple[str, int]]:
    """Tiletype shapes + water depths for tiles (one batch Lua
    probe). Returns {(x, y, z): (shape, depth)}; a tile the probe
    could not read is absent (fail closed — the caller treats a
    missing tile as not standable, never as open). A probe failure
    returns {} (same fail-closed rule), never raises.
    """
    if not tiles:
        return {}
    try:
        out = _run_helper(
            client, "probe_tile_shapes.lua",
            {"tiles": [[x, y, z] for x, y, z in tiles]})
    except Exception:  # noqa: BLE001 - unreadable is "no shapes"
        return {}
    if not isinstance(out, dict) or not out.get("ok", False):
        return {}
    shapes: dict[tuple[int, int, int], tuple[str, int]] = {}
    for t in out.get("tiles") or []:
        if not isinstance(t, dict):
            continue
        try:
            x, y, z = t["x"], t["y"], t["z"]
            shape, depth = t["shape"], t["depth"]
        except (KeyError, TypeError):
            continue
        if not all(isinstance(v, int) and not isinstance(v, bool)
                   for v in (x, y, z)):
            continue
        if not isinstance(shape, str) \
                or not isinstance(depth, int) \
                or isinstance(depth, bool):
            continue
        shapes[(x, y, z)] = (shape, depth)
    return shapes


def _box_has_standable_neighbour(
        client: DFHackClient, box: tuple[int, ...]) -> bool:
    """True when a tile beside the box (same z) is standable by
    tiletype shape — the fallback for _has_open_neighbour's column
    model, which cannot see stairs ('soil') or shallow-flooded
    floors ('water'). One batch probe over the box's perimeter
    neighbours; a probe failure reads as no standable neighbour
    (fail closed, exactly as the column check does).
    """
    x0, y0, z0, x1, y1, z1 = box
    neighbours: set[tuple[int, int, int]] = set()
    in_box = set()
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            in_box.add((x, y, z0))
    for (x, y, z) in in_box:
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (x + dx, y + dy, z)
            if n not in in_box:
                neighbours.add(n)
    shapes = tile_shapes(client, sorted(neighbours))
    for shape, depth in shapes.values():
        if shape in _STANDABLE_SHAPES and depth < _WADEABLE_DEPTH:
            return True
    return False


def verify_dig(client: DFHackClient, box: tuple[int, ...],
               mode: str, accept_water: bool = False,
               before: Optional[dict[tuple[int, int, int],
                                     Optional[str]]] = None
               ) -> dict[str, Any]:
    """Verify a dig completed: the designation must be gone AND
    every tile in the box must read the mode's expected post-dig
    class (see EXPECTED_DIG_CLASS). A designation still set, or a
    tile still solid — or reading anything other than the expected
    class (water, magma, hidden, a floor where a stair should be)
    — is not complete. Returns {"complete", "designations_left",
    "terrain_ok", "reason"}. Raises ValueError on an unknown mode:
    a mode with no expected class must fail loudly, never silently
    pass (mode 'clear' never reaches here — it has no job type and
    dig_to_completion rejects it first).

    ``accept_water`` (default False) additionally accepts a tile
    reading "water" as dug. Only a caller whose expected outcome
    IS water over the dug floor passes it: the flood drain's
    tunnel fills as it is dug, so a dug tile reading "water" is
    the drain working, not a breach (proven live on the scratch
    fort: the 81-tile tunnel read FLOOR by shape with water over
    it, and the strict check timed out at 120 s on a fully dug
    tunnel). Every other dig keeps the strict rule — a dug tile
    that hit water is a flood, not a completed dig. Magma is
    never accepted: water only, never magma.

    ``before`` (optional) maps each tile (x, y, z) to the tiletype
    SHAPE observed before the designation was laid (from
    ``tile_shapes`` — "FLOOR", "WALL", "STAIR_UP", ...). When
    supplied, a tile whose before-shape is already one of the
    mode's post-dig shapes (see EXPECTED_DIG_SHAPE) fails: nothing
    was carved there — the tile was already dug before this dig
    started, so a designation that merely vanished (a cancelled
    job, a re-emitted plan on a stale tile) must not verify as a
    completed dig (2026-12-05 false positive: a down-stair
    designated on an existing stair tile verified complete with
    no carve, and masked a G3 cancel as a completed dig). The
    shape, not the column class, is the before-state: the class
    cannot tell STAIR_UP from STAIR_DOWN (both read "passage"),
    and DownStair on STAIR_UP is the legitimate stairwell
    extension — its carve turns the tile into STAIR_UPDOWN, which
    the class never shows. A before-shape of None (the tile could
    not be read) is unknown, never a failure. For the stair modes
    the AFTER-shape is checked too: the tile must read a post-dig
    shape now, not merely the expected class — a cancelled
    extension leaves the tile STAIR_UP, which reads "passage" and
    would otherwise still verify. The stair flip lags the job
    disappearing (proven live 2026-12-05, twice: the extension
    returned ok in 1.5 s with the shape still STAIR_UP, and the
    flip to STAIR_UPDOWN landed within 10 s of unpaused time), so
    callers that poll must not treat a not-yet-flipped stair as a
    cancel — see dig_to_completion's flip grace. Without
    ``before`` the check reads current shape only, as before — a
    bare call can confirm the shape, not the carve.
    """
    x0, y0, z0, x1, y1, z1 = box
    expected = EXPECTED_DIG_CLASS.get(mode)
    if accept_water and expected is not None:
        expected = expected | {"water"}
    if expected is None:
        raise ValueError(
            f"verify_dig: unknown dig mode {mode!r} "
            f"(want one of {sorted(EXPECTED_DIG_CLASS)})")
    if z0 != z1:
        # A dig box is one layer (H8, 2026-11-27): the probe only
        # reads z0, so a multi-z box could never verify honestly.
        raise ValueError(
            f"verify_dig: box {list(box)} spans z{z0}..z{z1} — dig "
            f"boxes are one layer (z0 must equal z1)")
    probe = _run_helper(
        client, "probe_dig.lua",
        {"x0": x0, "y0": y0, "z0": z0, "x1": x1, "y1": y1, "z1": z1})
    left = probe.get("dig_total", -1) if probe.get("ok") else -1
    # Terrain: every tile in the box must read the mode's expected
    # post-dig class. A dug wall BECOMES a floor tile (mode dig),
    # a carved stair reads 'passage', a channelled tile reads
    # 'air' — the old negative check ("not in a bad set") accepted
    # water, magma and the never-matching 'hidden (unrevealed)'
    # label, and listed 'floor' as undug for every mode, so a
    # horizontal dig could never verify (the room dig on the
    # region5 fort, 2026-11-27, "failed" after 600 s with its
    # designations gone and its tiles reading 'floor').
    want = " or ".join(sorted(expected))
    # The after-shapes (stair modes only): the column class cannot
    # see a stair carve, so the tile's shape now is the evidence.
    # One batch probe for the box; a tile the probe could not read
    # is absent — fail closed, never assume the carve.
    after_shapes: dict[tuple[int, int, int], Optional[str]] = {}
    if before is not None and mode in _STAIR_MODES:
        for _t, (_sh, _d) in tile_shapes(
                client, [(x, y, z0) for x in range(x0, x1 + 1)
                         for y in range(y0, y1 + 1)]).items():
            after_shapes[_t] = _sh
    terrain_ok = True
    bad: list[str] = []
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            for z in range(z0, z1 + 1):
                try:
                    col = column_mod.read_column(client, x, y)
                except Exception:  # noqa: BLE001
                    terrain_ok = False
                    bad.append(f"({x}, {y}, {z}): column failed")
                    continue
                cls = _class_at(col, z)
                if cls not in expected:
                    terrain_ok = False
                    bad.append(f"(x{x}, y{y}, z{z}) still "
                               f"{cls or 'no column'}, want {want}")
                elif before is not None:
                    # The carve must be observed, not assumed: a
                    # tile whose shape before the designation was
                    # already one of the mode's post-dig shapes was
                    # already dug — a designation that merely
                    # vanished (a cancelled job, a re-emitted plan
                    # on a stale tile) must not verify as a
                    # completed dig (2026-12-05 false positive: a
                    # down-stair on an existing stair tile verified
                    # complete with no carve, masking a G3 cancel).
                    # The SHAPE is the before-state, not the column
                    # class: STAIR_UP and STAIR_DOWN both read
                    # "passage", and DownStair on STAIR_UP is the
                    # legitimate stairwell extension, not an
                    # already-dug tile. A before-shape of None
                    # (unreadable tile) is unknown, never a
                    # failure. For the stair modes the shape NOW
                    # must also be a post-dig shape: a cancelled
                    # extension leaves the tile STAIR_UP, which
                    # reads "passage" and would otherwise still
                    # verify.
                    prev = before.get((x, y, z))
                    post = EXPECTED_DIG_SHAPE[mode]
                    if prev is not None and prev in post:
                        terrain_ok = False
                        bad.append(f"(x{x}, y{y}, z{z}) already "
                                   f"{prev} before the dig — no "
                                   f"carve observed")
                    elif mode in _STAIR_MODES:
                        now = after_shapes.get((x, y, z))
                        want_shapes = " or ".join(sorted(post))
                        if now is None:
                            terrain_ok = False
                            bad.append(f"(x{x}, y{y}, z{z}) shape "
                                       f"unreadable, want "
                                       f"{want_shapes}")
                        elif now not in post:
                            terrain_ok = False
                            bad.append(f"(x{x}, y{y}, z{z}) still "
                                       f"{now}, want {want_shapes}")
    complete = (left == 0 and terrain_ok)
    if complete:
        reason = f"box {list(box)} {mode}: dug (designation gone, " \
                 f"terrain changed)"
    elif left != 0:
        reason = (f"box {list(box)} {mode}: not complete — "
                  f"{left} designation(s) still set")
    else:
        reason = (f"box {list(box)} {mode}: designation gone but "
                  f"terrain unchanged — {'; '.join(bad[:3])}")
    result: dict[str, Any] = {
        "complete": complete, "designations_left": left,
        "terrain_ok": terrain_ok, "reason": reason}
    if before is not None and mode in _STAIR_MODES:
        # String keys ("x,y,z"), never tuple keys: this dict is
        # embedded verbatim in dig_to_completion's result detail,
        # which the HTTP route serializes with plain json.dumps —
        # tuple keys raised TypeError there and the client got
        # RPC_ERROR instead of the dig result (live 2026-12-07 and
        # re-proven 2026-12-08 on the scratch fort, down-stair at
        # (92,96,64)). The only consumer reads .values().
        result["shapes"] = {
            f"{x},{y},{z0}": after_shapes.get((x, y, z0))
            for x in range(x0, x1 + 1)
            for y in range(y0, y1 + 1)}
    return result


def derive_room_box(client: DFHackClient,
                    stairs: tuple[int, int, int],
                    surface_z: int,
                    entrance: Optional[tuple[int, int]] = None,
                    size: int = 7,
                    min_side: int = 3) -> Optional[tuple[int, ...]]:
    """The diggable room under the stair: the largest rectangle of
    tiles (in the size×size area centred on the stairs, one level
    below it) that the §7.2 gate passes for a horizontal dig, with
    each side at least min_side (3: a farm plot fits). The rectangle
    must NOT contain the stairs tile and must touch it on a side:
    the room is dug in strips flanking the stair column (FARMING.md
    — verified live 2026-11-27), because the site check needs an
    open tile BESIDE the box at the same level, and the stair
    landing only counts when it is outside the box. A rectangle
    containing the stair fails that check even when every tile in
    it passes §7.2.

    The pass map comes from check_dig_site per tile (mode "dig") —
    the gate itself, so the derivation can never disagree with it
    (a tree on the surface above a tile trips §7.2 for that tile,
    so scattered refusals shrink the room instead of blocking it).
    Returns (x0, y0, z, x1, y1, z) or None when no rectangle of
    min_side fits. One column read per tile (~50 reads): callers
    cache the result — the map only changes when tiles are dug.
    Largest wins; ties go to the lowest x0, then lowest y0."""
    sx, sy, sz = stairs
    z = sz - 1
    half = size // 2
    x_lo, x_hi = max(0, sx - half), min(191, sx + half)
    y_lo, y_hi = max(0, sy - half), min(191, sy + half)
    # Pass map, one gate check per tile.
    ok: dict[tuple[int, int], bool] = {}
    for x in range(x_lo, x_hi + 1):
        for y in range(y_lo, y_hi + 1):
            one = check_dig_site(client, x, y, z, mode="dig",
                                 surface_z=surface_z,
                                 entrance=entrance)
            ok[(x, y)] = bool(one.get("ok", False))
    # Prefix sums over the map for O(1) rectangle checks.
    xs = list(range(x_lo, x_hi + 1))
    ys = list(range(y_lo, y_hi + 1))
    pref: dict[tuple[int, int], int] = {}
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            v = 1 if ok[(x, y)] else 0
            pref[(i, j)] = (v + pref.get((i - 1, j), 0)
                            + pref.get((i, j - 1), 0)
                            - pref.get((i - 1, j - 1), 0))

    def _all_pass(x0: int, y0: int, x1: int, y1: int) -> bool:
        i0, j0 = x0 - x_lo, y0 - y_lo
        i1, j1 = x1 - x_lo, y1 - y_lo
        total = (pref[(i1, j1)] - pref.get((i0 - 1, j1), 0)
                 - pref.get((i1, j0 - 1), 0)
                 + pref.get((i0 - 1, j0 - 1), 0))
        return total == (x1 - x0 + 1) * (y1 - y0 + 1)

    def _touches_stair(x0: int, y0: int, x1: int, y1: int) -> bool:
        # Adjacent on a side (not containing it, not diagonal-only):
        # some tile of the rectangle is orthogonally next to the
        # stairs tile.
        return ((x0 <= sx <= x1 and (y0 == sy + 1 or y1 == sy - 1))
                or (y0 <= sy <= y1 and (x0 == sx + 1 or x1 == sx - 1)))

    best: Optional[tuple[int, int, int, int]] = None
    best_key: Optional[tuple[int, int, int]] = None
    for x0 in range(x_lo, x_hi + 1):
        for x1 in range(x0 + min_side - 1, x_hi + 1):
            for y0 in range(y_lo, y_hi + 1):
                for y1 in range(y0 + min_side - 1, y_hi + 1):
                    if not (x0 <= sx <= x1 and y0 <= sy <= y1) \
                            and _touches_stair(x0, y0, x1, y1) \
                            and _all_pass(x0, y0, x1, y1):
                        area = (x1 - x0 + 1) * (y1 - y0 + 1)
                        key = (area, -x0, -y0)
                        if best_key is None or key > best_key:
                            best_key = key
                            best = (x0, y0, x1, y1)
    if best is None:
        return None
    x0, y0, x1, y1 = best
    return (x0, y0, z, x1, y1, z)


def derive_dig_site(areas: dict[str, Any],
                    fort_centre: tuple[int, int],
                    surface_z: int,
                    buildings: Optional[Any] = None) -> dict[str, Any]:
    """Derive the planner's dig site from the areas (never hardcoded
    coordinates): a down-stair on the Surface inside / nearest the
    fort centre, and a room box one z-level below it. Returns
    {"stairs": (x, y, z), "room": (x0, y0, z0, x1, y1, z1),
    "surface_z": <the embark level, so the dig action's site check
    can tell surface from cavern/dug space>, "reason"}. The room is
    7x7 around the stairs. Raises ValueError when there are no
    areas to derive from, or when every tile near the centre
    is covered by a building. ``buildings`` is the state's buildings
    list: the stair goes on the nearest tile no building covers —
    the clamped centre is the embark centre, where the wagon lands,
    and the game cancels a dig on the wagon tile ("Inappropriate
    dig square", G3), so deriving the wagon tile retries a doomed
    site forever. None means no building data: the old centre
    stands. The Surface area is spatial.surface_area: on a fort
    whose surface and fort are one connected region there is no
    kind=="surface" area, and the fort's main region stands in —
    without that fallback the dig site would die with the label
    fix on S2 (area_0001 labelled stockpile)."""
    surface = surface_area(areas)
    if surface is None:
        raise ValueError("no areas — cannot derive a dig site")
    # The Surface's bbox is its extent; pick the tile in it nearest
    # the fort centre (clamped into the bbox), at the surface z.
    b = surface.get("bbox") or {}
    tx = min(max(fort_centre[0], b.get("x0", 0)), b.get("x1", 191))
    ty = min(max(fort_centre[1], b.get("y0", 0)), b.get("y1", 191))
    moved = False
    if isinstance(buildings, list) and buildings:
        nearest = _nearest_uncovered_tile(b, tx, ty, surface_z,
                                          buildings)
        if nearest is None:
            raise ValueError(
                "no building-free tile on the Surface near the "
                "fort centre — cannot derive a dig site")
        moved = nearest != (tx, ty)
        tx, ty = nearest
    stairs = (tx, ty, surface_z)
    room = (tx - 3, ty - 3, surface_z - 1,
            tx + 3, ty + 3, surface_z - 1)
    reason = (f"down-stair at (x{tx}, y{ty}, z{surface_z}) "
              f"on the Surface near the fort centre "
              f"(x{fort_centre[0]}, y{fort_centre[1]}), "
              f"room 7x7 one level below")
    if moved:
        reason += ("; the tile nearest the centre is under a "
                   "building, so the stair moved off it")
    return {"stairs": stairs, "room": room, "surface_z": surface_z,
            "reason": reason}
