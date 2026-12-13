"""Burrows, rooms and zones (R2-15, harness-level).

The gap register's R2-15 entry is one line: "room assignment has
no code; burrows have no DFHack create" (proof bar: the gap
register only says ``create_zone`` exists). This module is the
pure-logic half: burrow design and assignment, room assignment
and ranking, and zone management. The daemon calls it and acts
on the verdicts; the wiring lives in docs/integrations/INTEGRATION-R2-15.md (the
coordinator does it at merge time). No DFHack/RPC calls live in
this module — the Lua probes it needs are string constants the
caller runs, and their output is parsed by the pure parsers
here. Zero harness imports.

What was verified offline (2026-11-28, from the DFHack
0.47.05-r8 install shipped in ``third_party/df_47_05`` and the
DF wiki via ``dfq.py``):

Burrow creation — NO documented API exists. The ``dfhack.burrows``
module (``hack/docs/docs/dev/Lua API.txt``, "Burrows module")
exposes only operations on an EXISTING burrow: ``findByName``,
``clearUnits``, ``isAssignedUnit``, ``setAssignedUnit``,
``clearTiles``, ``listBlocks``, ``isAssignedTile``,
``setAssignedTile``, ``isAssignedBlockTile``,
``setAssignedBlockTile``. The ``burrows`` plugin adds
``renameBurrow``, ``findByName``, ``copyUnits``, ``copyTiles``
and ``setTilesByKeyword`` — still no create or delete. The
creation route is raw struct manipulation, VERIFIED live
2026-12-04 on a scratch fort (region2 clean base, 7 citizens):
``df.burrow:new()``, id from ``ui.burrows.next_id`` (incremented),
UI-copied defaults fg_color=11, bg_color=3, tile=43 ('+'),
limit_workshops=0 (an INTEGER field — assigning a bool raises
"integer expected"), insert into ``df.global.ui.burrows.list``;
tiles via ``dfhack.burrows.setAssignedTile`` (which maintains
both sides: the burrow's block_x/y/z vectors AND each map
block's ``block_burrows`` list); units via
``dfhack.burrows.setAssignedUnit`` (which populates
``unit.burrows``). The created burrow appears in the ``w`` list,
its tiles highlight in the burrow colour, and it survives
save/load (quicksave + reload, same scratch fort). The container
is ``df.global.ui.burrows.list`` — ``df.global.world.burrows``
does NOT exist (the earlier draft of this module and
docs/integrations/INTEGRATION-R2-15.md named it; both are corrected here).

Burrow struct notes from the same live probe:

* ``df.burrow`` has exactly ten fields (id, name, tile,
  fg_color, bg_color, block_x, block_y, block_z, units,
  limit_workshops). There is NO active/suspended flag on the
  struct, and none in ``df.global.ui.burrows`` either — the
  0.47.05 ``w`` screen has no suspend control. In 0.47.05 a
  burrow restricts its assigned citizens from the moment they
  are assigned. The wiki's "define suspended, activate on
  threat" pattern does not apply here; the 0.47.05 equivalent
  is assignment itself: a burrow with no citizens assigned
  restricts nobody, and the civilian alert (below) is the
  other switch. This module's ``active`` flag therefore means
  "restriction in effect (citizens assigned)", and a "safe"
  burrow defaults to defined-but-unassigned.
* ``tile`` is the burrow's symbol: 43 is '+' (the UI default).
* The burrow's block_x/y/z vectors are NOT map-block
  coordinates: for the rect (90-100, 88-98, z=175) they read
  (2489/2490, 2330/2331, 146) — an offset frame the game owns.
  Do not construct or interpret them; ``setAssignedTile``
  maintains them, and the read-back is verification only.
* A map block's ``block_burrows`` list starts with a sentinel
  head node (``item`` nil); the real entries follow via
  ``.next``, each with ``item.id`` = the burrow id.
  ``BlockBurrow.tile_bitmask`` is not ``[0]``-indexable from
  Lua ("Cannot read field tile_bitmask.0") — read tile
  membership through ``dfhack.burrows.isAssignedTile`` /
  ``isAssignedBlockTile`` instead.

Civilian alerts — VERIFIED live 2026-12-04 on the same fort.
A fresh fort already has two alert entries: id 0 "Inactive"
and id 1 "Active/Training"; ``civ_alert_idx`` is the INDEX
into the list (0 = Inactive). The entry type is anonymous
(``ui.T_alerts.T_list``) with no constructor name, but
``df.new()`` on an EXISTING entry copies it — a fresh entry is
a copy with id/name/burrows overwritten (the copy inherits the
template's burrows vector, so it must be cleared first).
Raising an alert on a burrow restricts ALL civilians to it,
regardless of individual assignments — proven behaviourally:
with the alert raised on the shelter burrow, an outside dig
went unworked for 1009 ticks while an inside dig completed
and all 7 citizens sat idle inside the rect; with the alert
lowered, the same outside tile was dug within 999 ticks and
the citizens dispersed (the fisher went back to work outside,
and the gamelog shows "cancels Fish: Forbidden area" /
"cancels Dig: Inappropriate dig square" while the alert was
up). The alert survives save/load with its burrows and with
``civ_alert_idx`` intact. See :func:`design_alert` and
``act_alert.lua``.

Burrow semantics (wiki "Burrow" page, read 2026-11-28):

* Burrows restrict JOBS and ITEMS, not movement. A dwarf
  assigned to an active burrow only accepts jobs from within
  it and will not venture outside it to collect resources —
  but an idle dwarf can stroll out, and a dwarf walks between
  two parts of a split burrow even outside it. Never present
  a burrow as a fence.
* Military orders OVERRIDE burrow assignments. Soldiers
  ordered to train or kill do so regardless of their burrow.
  A "safe" burrow therefore assigns civilians only; soldiers
  are excluded, and if squad membership is unknown the
  assignment says so instead of silently including them.
* A burrow need not be contiguous, can span z-levels, and can
  overlap other burrows.
* There is NO suspended state in 0.47.05 (see above): a burrow
  restricts its assigned citizens from the moment they are
  assigned. The safe-burrow pattern here is: define it with
  food and drink, assign NOBODY yet (``active=False``), and on
  a threat either assign the civilians or raise the civilian
  alert on it. This module's ``"safe"`` purpose is unassigned
  by default for exactly that reason.
* When designating a burrow, consider ALL the needs of the
  dwarves assigned to it: jobs and workshops, stockpiles,
  eating, drinking, socialising, worship and sleeping.
  :func:`burrow_needs_check` is that check in code, and an
  active burrow missing food or drink is a decision owed to
  the model, never silently activated (see
  :func:`assignment_risk`).

Rooms (wiki "Zone" page, read 2026-11-28):

* Bedrooms, dining rooms and offices are ROOMS designated
  from furniture (bed, table + chairs, chair / throne) —
  not zones. ``placement.py`` documents the same split: the
  live zone kinds are the ``ZONE_KINDS`` names and the room
  kind's subtypes (bedroom / dining / office) cover the rest.
* Room value ranks, verbatim from the Zone page (8 ranks,
  value thresholds 0 / 100 / 250 / 500 / 1000 / 1500 / 2500 /
  10000). A room's value comes from furniture quality,
  smoothing and engraving, and size; this module takes the
  value as input and ranks it, it never computes a value from
  furniture (the game owns that number).
* Room designation itself is UI-driven in 0.47.05. No
  DFHack room-create API was found in the r8 Lua API docs
  (``dfhack.buildings.getRoomDescription`` is read-only;
  ``containsTile(building, x, y[, room])`` reads). The write
  route for assigning a room to a dwarf is therefore
  UNVERIFIED — the live probe (``ROOM_DUMP_LUA``) must find
  it. Until then, :func:`assign_rooms` returns proposals the
  model approves; the harness never claims a room is assigned
  until the game says so.

Zones:

* ``create_zone`` exists and is verified live (``act_zone.lua``,
  ``dfhack.buildings.constructBuilding`` with
  ``type=Civzone``, ``abstract=true``, kind flag in
  ``zone_flags`` + active). The 11 live kinds are mirrored
  here as :data:`ZONE_KINDS`; the drift-guard test asserts
  they agree with ``actions.ZONE_KINDS``.
* The buildings read-back carries `zone_kind` since R2-11
  (`buildings.lua` emits it when the civzone carries a
  kind); :func:`zone_inventory` still accepts a
  caller-supplied `zones` list for kinds the read-back
  cannot name, and reports those as unknown, never guessed.

Honesty rules enforced in code, not by convention:

* Counts with no evidence are ``None`` with a reason, never
  0. A burrow with no food data is "food: unknown", not
  "food: 0".
* An assignment that would lock dwarves away from food,
  water or work is returned as a decision owed to the model
  (``assignment_risk``), never auto-executed. The harness
  proposes; the model decides.
* Unknown squad membership, unknown room value, unknown
  zone kind and unknown burrow existence are all reported
  as unknown with the raw value kept, never guessed.
* Malformed input fails loudly (``TypeError`` /
  ``ValueError``) on every public function.

Assumptions (the gap register's R2-15 entry is one line, so
the rest is the most reasonable version of it):

* A burrow plan is a dict with ``name``, ``purpose``,
  ``rects`` (a list of ``{x1, y1, z, x2, y2}`` — rects may
  be on different z-levels and may overlap, per the wiki),
  ``inside_only`` (workshops source materials from inside
  only) and ``active``. "safe" burrows default to
  defined-but-unassigned (``active=False`` — in 0.47.05
  there is no suspended state, so "inactive" means nobody
  is assigned and nothing is restricted); "work" burrows
  default to active.
* A citizen dict is the observe shape (``id``, ``name``,
  ``pos``). Squad membership is caller-supplied as a set of
  ids; when it is ``None`` the module cannot exclude soldiers
  and says so.
* A room dict carries ``id``, ``type`` (bedroom / dining /
  office), ``value`` (int or ``None``), ``owner_id``
  (citizen id or ``None``) and ``pos``. Furniture detail is
  not modelled — value is the game's number.
* A zone plan is the ``create_zone`` argument shape
  (``zone_type``, ``pos``, ``width``, ``height``).
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "ZONE_KINDS",
    "BURROW_PURPOSES",
    "ROOM_TYPES",
    "ROOM_RANKS",
    "BURROW_DUMP_LUA",
    "ROOM_DUMP_LUA",
    "design_burrow",
    "burrow_covers",
    "burrow_needs_check",
    "assign_dwarves",
    "assignment_risk",
    "design_alert",
    "room_rank",
    "assign_rooms",
    "room_needs",
    "plan_zone",
    "zone_inventory",
    "zone_needs",
    "parse_burrow_dump",
    "parse_room_dump",
    "summarize",
    "burrow_snapshot_lines",
]

#: Live zone kinds (0.47.05-r8 ``zone_flags`` names). Mirrors
#: ``actions.ZONE_KINDS``; the drift-guard test asserts they
#: agree. Bedrooms / dining rooms / offices are NOT here — they
#: are rooms, designated from furniture.
ZONE_KINDS: frozenset[str] = frozenset({
    "meeting_area", "pen_pasture", "pit_pond", "hospital",
    "animal_training", "fishing", "garbage_dump", "gather",
    "clay", "sand", "water_source",
})

#: Burrow purposes. "safe" is the shelter pattern (defined
#: but unassigned until a threat shows up — in 0.47.05 there
#: is no suspended state, so unassigned IS the off switch);
#: "work" limits a group to one area's jobs; "custom" is
#: anything else the model names.
BURROW_PURPOSES: frozenset[str] = frozenset({
    "safe", "work", "custom",
})

#: Room types, designated from furniture (bed / table+chairs /
#: chair-or-throne). Not zones.
ROOM_TYPES: frozenset[str] = frozenset({
    "bedroom", "dining", "office",
})

#: Room value ranks, verbatim from the wiki "Zone" page:
#: (threshold, bedroom name, dining name, office name).
#: A room's rank is the highest threshold its value reaches.
ROOM_RANKS: tuple[tuple[int, str, str, str], ...] = (
    (0, "Meager Quarters", "Meager Dining Room", "Meager Office"),
    (100, "Modest Quarters", "Modest Dining Room", "Modest Office"),
    (250, "Quarters", "Dining Room", "Office"),
    (500, "Decent Quarters", "Decent Dining Room", "Decent Office"),
    (1000, "Fine Quarters", "Fine Dining Room", "Splendid Office"),
    (1500, "Great Bedroom", "Great Dining Room", "Throne Room"),
    (2500, "Grand Bedroom", "Grand Dining Room",
     "Opulent Throne Room"),
    (10000, "Royal Bedroom", "Royal Dining Room",
     "Royal Throne Room"),
)

#: Needs a burrow must cover for the dwarves assigned to it
#: (wiki: "consider all the needs"). Each entry is a key the
#: caller supplies in the state dict (or None when the state
#: cannot say).
BURROW_NEEDS: tuple[str, ...] = (
    "food", "drink", "beds", "dining", "worship", "workshops",
)

# ---------------------------------------------------------------------------
# Lua probes (string constants; the caller runs them, the pure
# parsers below read the JSON they print). Every step is pcalls —
# a probe reports what exists, it never assumes it.
# ---------------------------------------------------------------------------

#: Dump every burrow (name, id, tile/unit counts) and every
#: civilian alert, and probe the create route: whether
#: ``df.burrow:new()`` exists as a constructor. This is the
#: observe-section reader (see probe_burrows.lua — the file
#: and this constant must stay byte-identical; the
#: drift-guard test enforces it). It never creates a burrow.
BURROW_DUMP_LUA = """-- probe_burrows.lua — observe reader: burrows + civilian alerts.
-- Prints JSON {ok, section, burrows={burrows=[...], alerts=[...],
-- civ_alert_idx, next_burrow_id, next_alert_id, create_probe}}.
-- The nested "burrows" value is the :func:`parse_burrow_dump`
-- input shape, and observe.collect exposes it as state["burrows"].
-- Every step is pcall-guarded; a failed read reports ok=false,
-- never a partial list presented as complete.
-- Route facts (verified live 2026-12-04, scratch fort): burrows
-- live in df.global.ui.burrows.list (df.global.world.burrows
-- does NOT exist); df.burrow fields are id/name/tile/fg_color/
-- bg_color/block_x/block_y/block_z/units/limit_workshops — no
-- suspend flag; alerts live in df.global.ui.alerts.list with
-- civ_alert_idx the INDEX of the active one (0 = "Inactive");
-- a fresh fort already has "Inactive" (id 0) and
-- "Active/Training" (id 1).
local out = {ok = true, section = 'burrows',
               burrows = {civ_alert_idx = nil,
                          next_burrow_id = nil,
                          next_alert_id = nil,
                          create_probe = {}}}
-- Lists must be dfh_arr() (json.lua: anything else encodes as
-- a JSON object with "1"/"2" keys, not an array).
out.burrows.burrows = dfh_arr()
out.burrows.alerts = dfh_arr()
local ok, err = pcall(function()
  local ub = df.global.ui.burrows
  local al = df.global.ui.alerts
  out.burrows.next_burrow_id = ub.next_id
  out.burrows.next_alert_id = al.next_id
  out.burrows.civ_alert_idx = al.civ_alert_idx
  for i = 0, #ub.list - 1 do
    local b = ub.list[i]
    local tiles = 0
    -- Bounding box of assigned tiles (shelter-sealing audit):
    -- tile count alone cannot tell a surface Shelter burrow
    -- from the underground room burrow, and the planner read
    -- any Shelter burrow as "shelter complete".
    local bx0, by0, bz0, bx1, by1, bz1
    local ok2 = pcall(function()
      for _, blk in ipairs(dfhack.burrows.listBlocks(b)) do
        for x = 0, 15 do for y = 0, 15 do
          if dfhack.burrows.isAssignedBlockTile(b, blk, x, y) then
            tiles = tiles + 1
            local wx, wy, wz = blk.map_pos.x + x,
              blk.map_pos.y + y, blk.map_pos.z
            if bx0 == nil or wx < bx0 then bx0 = wx end
            if by0 == nil or wy < by0 then by0 = wy end
            if bz0 == nil or wz < bz0 then bz0 = wz end
            if bx1 == nil or wx > bx1 then bx1 = wx end
            if by1 == nil or wy > by1 then by1 = wy end
            if bz1 == nil or wz > bz1 then bz1 = wz end
          end
        end end
      end
    end)
    local units = dfh_arr()
    pcall(function()
      for j = 0, #b.units - 1 do units[#units + 1] = b.units[j] end
    end)
    out.burrows.burrows[#out.burrows.burrows + 1] = {
      id = b.id, name = tostring(b.name),
      fg_color = b.fg_color, bg_color = b.bg_color,
      tile = b.tile, limit_workshops = b.limit_workshops,
      tiles = (ok2 and tiles or nil), units = units,
      bbox = (ok2 and bx0 ~= nil)
        and dfh_arr({bx0, by0, bz0, bx1, by1, bz1}) or nil,
    }
  end
  for i = 0, #al.list - 1 do
    local a = al.list[i]
    local bids = dfh_arr()
    pcall(function()
      for j = 0, #a.burrows - 1 do bids[#bids + 1] = a.burrows[j] end
    end)
    out.burrows.alerts[#out.burrows.alerts + 1] = {
      id = a.id, name = tostring(a.name), burrows = bids,
    }
  end
  -- Create-route probe: does df.burrow:new() exist? Do not insert.
  local ctor = pcall(function()
    local probe = df.burrow:new()
    out.burrows.create_probe.constructor_exists = true
    out.burrows.create_probe.has_name_field = (probe.name ~= nil)
  end)
  if not ctor then
    out.burrows.create_probe.constructor_exists = false
  end
end)
if not ok then
  out = {ok = false, section = 'burrows', error = tostring(err)}
end
dfh_print(out)
"""

#: Dump rooms: for every bed / table / chair building, the
#: room description the game reports (empty string when the
#: furniture has no room). Also probes whether a rooms vector
#: is visible on the world object at all.
ROOM_DUMP_LUA = """-- room_dump.lua — dump furniture rooms + probe room storage.
-- Prints JSON. Every step is pcall-guarded.
local out = {ok = true, rooms = {}, probe = {}}
local ok, err = pcall(function()
  local okw, wr = pcall(function() return df.global.world.rooms end)
  out.probe.world_rooms = okw and (wr ~= nil)
  for _, b in ipairs(df.global.world.buildings.all) do
    local t = df.building_type[b:getType()]
    if t == 'Bed' or t == 'Table' or t == 'Chair' then
      local desc = ''
      pcall(function()
        desc = dfhack.buildings.getRoomDescription(b) or ''
      end)
      out.rooms[#out.rooms + 1] = {
        building_id = b.id, type = t,
        pos = {b.centerx, b.centery, b.z},
        description = desc,
      }
    end
  end
end)
if not ok then out = {ok = false, error = tostring(err)} end
dfh_print(out)
"""


# ---------------------------------------------------------------------------
# Validation helpers (malformed input fails loudly, everywhere).
# ---------------------------------------------------------------------------

def _require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{what}: want a dict, got "
                        f"{type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{what}: want a list, got "
                        f"{type(value).__name__}")
    return value


def _require_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what}: want an int, got "
                        f"{type(value).__name__}")
    return value


def _require_str(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what}: want a str, got "
                        f"{type(value).__name__}")
    return value


def _require_pos(value: Any, what: str) -> tuple[int, int, int]:
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in value)):
        raise TypeError(f"{what}: want 3 ints, got {value!r}")
    return (value[0], value[1], value[2])


def _validate_rect(rect: Any, what: str) -> dict[str, int]:
    rect = _require_dict(rect, what)
    for key in ("x1", "y1", "z", "x2", "y2"):
        if key not in rect:
            raise ValueError(f"{what}: missing key {key!r}")
        _require_int(rect[key], f"{what}.{key}")
    if rect["x1"] > rect["x2"] or rect["y1"] > rect["y2"]:
        raise ValueError(f"{what}: inverted rect {rect!r} "
                         f"(want x1<=x2, y1<=y2)")
    return {"x1": rect["x1"], "y1": rect["y1"], "z": rect["z"],
            "x2": rect["x2"], "y2": rect["y2"]}


def _citizen_id(citizen: Any, what: str) -> int:
    citizen = _require_dict(citizen, what)
    if "id" not in citizen:
        raise ValueError(f"{what}: citizen has no 'id'")
    return _require_int(citizen["id"], f"{what}.id")


# ---------------------------------------------------------------------------
# Burrow design
# ---------------------------------------------------------------------------

def design_burrow(name: Any, rects: Any, purpose: Any,
                  *, inside_only: bool = False,
                  active: Optional[bool] = None) -> dict[str, Any]:
    """Design a burrow: a name, one or more rects, a purpose.

    Rects may be on different z-levels and may overlap (the wiki
    attests both). A "safe" burrow defaults to defined-but-
    unassigned (``active=False``): in 0.47.05 there is no
    suspended state, so a burrow with nobody assigned restricts
    nobody — assignment (or the civilian alert) is the switch
    that turns restriction on. A "work" burrow defaults to
    active. ``inside_only`` means workshops inside the burrow
    source materials from inside only. Returns the plan dict;
    it creates nothing in the game.
    """
    name = _require_str(name, "name")
    if not name.strip():
        raise ValueError("name: must not be blank")
    purpose = _require_str(purpose, "purpose")
    if purpose not in BURROW_PURPOSES:
        raise ValueError(f"purpose: unknown {purpose!r} (choose "
                         f"from {', '.join(sorted(BURROW_PURPOSES))})")
    rects = _require_list(rects, "rects")
    if not rects:
        raise ValueError("rects: at least one rect is required")
    clean = [_validate_rect(r, f"rects[{i}]")
             for i, r in enumerate(rects)]
    if not isinstance(inside_only, bool):
        raise TypeError("inside_only: want a bool, got "
                        f"{type(inside_only).__name__}")
    if active is None:
        active = purpose != "safe"
    if not isinstance(active, bool):
        raise TypeError(f"active: want a bool, got "
                        f"{type(active).__name__}")
    return {"name": name, "purpose": purpose, "rects": clean,
            "inside_only": inside_only, "active": active}


def burrow_covers(plan: Any, pos: Any) -> bool:
    """Whether tile ``pos`` (3 ints) lies inside any rect of the
    burrow plan. A burrow does not need to be contiguous, so a
    tile between two rects is NOT covered."""
    plan = _require_dict(plan, "plan")
    rects = plan.get("rects")
    rects = _require_list(rects, "plan.rects")
    pos = _require_pos(pos, "pos")
    x, y, z = pos
    for rect in rects:
        rect = _validate_rect(rect, "plan.rects[]")
        if (rect["z"] == z and rect["x1"] <= x <= rect["x2"]
                and rect["y1"] <= y <= rect["y2"]):
            return True
    return False


def burrow_needs_check(plan: Any, state: Any) -> dict[str, Any]:
    """Check whether the burrow covers the needs of the dwarves
    assigned to it (wiki: "consider all the needs").

    ``state`` is an observe-shaped dict; the caller supplies
    whatever it knows under these keys (each a bool, or absent
    when unknown): ``food`` (a food stockpile inside the
    burrow), ``drink`` (drink stockpile or well inside),
    ``beds`` (beds inside), ``dining`` (tables + chairs
    inside), ``worship`` (temple / meeting area inside),
    ``workshops`` (workshops inside, only required for a
    "work" burrow). Unknown needs are ``None`` with a reason,
    never 0 / False — a burrow with no food data is "food:
    unknown", not "food: 0". Returns ``{"ok", "missing",
    "unknown", "detail"}``; ``ok`` is False when anything is
    missing, None when anything is unknown and nothing is
    missing.
    """
    plan = _require_dict(plan, "plan")
    purpose = plan.get("purpose")
    if purpose not in BURROW_PURPOSES:
        raise ValueError(f"plan.purpose: unknown {purpose!r}")
    state = _require_dict(state, "state")
    required = list(BURROW_NEEDS)
    if purpose != "work":
        required.remove("workshops")
    detail: dict[str, Any] = {}
    missing: list[str] = []
    unknown: list[str] = []
    for need in required:
        value = state.get(need)
        if value is None:
            unknown.append(need)
            detail[need] = {"covered": None,
                            "reason": "no data supplied"}
        elif not isinstance(value, bool):
            raise TypeError(f"state.{need}: want a bool or None, "
                            f"got {type(value).__name__}")
        elif value:
            detail[need] = {"covered": True}
        else:
            missing.append(need)
            detail[need] = {"covered": False}
    ok: Optional[bool]
    if missing:
        ok = False
    elif unknown:
        ok = None
    else:
        ok = True
    return {"ok": ok, "missing": missing, "unknown": unknown,
            "detail": detail}


# ---------------------------------------------------------------------------
# Burrow assignment
# ---------------------------------------------------------------------------

def assign_dwarves(plan: Any, citizens: Any,
                   squad_member_ids: Any = None) -> dict[str, Any]:
    """Assign citizens to a burrow plan.

    "safe" purpose: every civilian (not in a military squad)
    is assigned; soldiers are excluded because military orders
    override burrow assignments. "work" / "custom" purpose:
    every citizen given is assigned (the caller names the
    group). ``squad_member_ids`` is the caller-supplied set of
    soldier ids; when it is None the module CANNOT exclude
    soldiers and says so (``soldiers_excluded`` is None with a
    reason) instead of silently assigning them. Returns
    ``{"assignments", "excluded_soldiers", "soldiers_excluded",
    "note"}``; each assignment is ``{"citizen_id", "name",
    "assigned", "reason"}``.
    """
    plan = _require_dict(plan, "plan")
    purpose = plan.get("purpose")
    if purpose not in BURROW_PURPOSES:
        raise ValueError(f"plan.purpose: unknown {purpose!r}")
    citizens = _require_list(citizens, "citizens")
    if squad_member_ids is not None:
        if not isinstance(squad_member_ids, (set, frozenset, list)):
            raise TypeError("squad_member_ids: want a set/list of "
                            f"ints or None, got "
                            f"{type(squad_member_ids).__name__}")
        soldiers = set()
        for raw in squad_member_ids:
            soldiers.add(_require_int(raw, "squad_member_ids[]"))
    else:
        soldiers = None
    assignments: list[dict[str, Any]] = []
    excluded: list[int] = []
    for i, citizen in enumerate(citizens):
        cid = _citizen_id(citizen, f"citizens[{i}]")
        name = citizen.get("name")
        if name is not None:
            _require_str(name, f"citizens[{i}].name")
        if purpose == "safe" and soldiers is not None \
                and cid in soldiers:
            excluded.append(cid)
            assignments.append({"citizen_id": cid, "name": name,
                                "assigned": False,
                                "reason": "soldier: military "
                                "orders override burrows"})
        else:
            assignments.append({"citizen_id": cid, "name": name,
                                "assigned": True,
                                "reason": "assigned to burrow "
                                f"{plan.get('name')!r}"})
    if purpose == "safe" and soldiers is None:
        soldiers_excluded: Optional[bool] = None
        note = ("squad membership unknown: soldiers may be "
                "among the assigned — verify before activating")
    else:
        soldiers_excluded = True
        note = (f"{len(excluded)} soldier(s) excluded"
                if purpose == "safe" else "no exclusion applied")
    return {"assignments": assignments,
            "excluded_soldiers": excluded,
            "soldiers_excluded": soldiers_excluded,
            "note": note}


def assignment_risk(assignment: Any, plan: Any,
                    needs: Any) -> dict[str, Any]:
    """Judge whether activating this assignment is safe.

    ``needs`` is the :func:`burrow_needs_check` result for the
    plan. An active burrow missing food or drink, or with
    soldiers not excluded, is a decision owed to the model:
    the result is ``{"safe": False, "decision_owed": ...}``
    naming exactly what is missing. An unassigned burrow is
    safe to define (in 0.47.05 there is no suspended state —
    nobody assigned means nobody restricted). Unknown needs
    (``ok`` None) make the verdict ``None`` with the unknowns
    listed — the model must supply the data before activating,
    it must not guess. The harness never auto-activates on this
    verdict; the model decides.
    """
    assignment = _require_dict(assignment, "assignment")
    plan = _require_dict(plan, "plan")
    needs = _require_dict(needs, "needs")
    if "ok" not in needs or "missing" not in needs \
            or "unknown" not in needs:
        raise ValueError("needs: want a burrow_needs_check result "
                         "(ok / missing / unknown)")
    active = plan.get("active")
    if not isinstance(active, bool):
        raise TypeError("plan.active: want a bool, got "
                        f"{type(active).__name__}")
    assigned = [a for a in
                _require_list(assignment.get("assignments"),
                              "assignment.assignments")
                if isinstance(a, dict) and a.get("assigned")]
    if not active:
        return {"safe": True, "decision_owed": None,
                "reason": "burrow is defined but unassigned: "
                "defining it restricts nobody until citizens "
                "are assigned or the civilian alert is raised",
                "assigned_count": len(assigned)}
    problems: list[str] = []
    if assignment.get("soldiers_excluded") is None:
        problems.append("squad membership unknown: soldiers may "
                        "be assigned")
    for need in _require_list(needs["missing"], "needs.missing"):
        problems.append(f"burrow has no {need}")
    unknown = _require_list(needs["unknown"], "needs.unknown")
    if problems:
        return {"safe": False,
                "decision_owed": "; ".join(problems),
                "reason": "activating would lock "
                f"{len(assigned)} dwarf(s) away from: "
                + "; ".join(problems),
                "assigned_count": len(assigned)}
    if unknown:
        return {"safe": None,
                "decision_owed": "unknown needs: "
                + ", ".join(str(u) for u in unknown),
                "reason": "cannot judge safety until the "
                "unknown needs are supplied",
                "assigned_count": len(assigned)}
    return {"safe": True, "decision_owed": None,
            "reason": "burrow covers food, drink and the "
            "assigned dwarves' needs",
            "assigned_count": len(assigned)}


def design_alert(burrow_name: Any, *,
                 alert_name: Any = "Shelter Alert") -> dict[str, Any]:
    """Design a civilian alert: the alert entry that restricts
    ALL civilians to ``burrow_name`` while it is raised.

    Raising an alert is the 0.47.05 shelter switch (there is no
    suspended state): the entry is created on first raise by
    copying the "Inactive" template, its burrows are exactly
    this burrow, and ``civ_alert_idx`` points at it. Lowering
    returns to "Inactive" (index 0). The alert name defaults
    to "Shelter Alert" — the same default the ``set_civilian_
    alert`` action uses, so one alert entry is reused across
    raises instead of a fresh entry per raise. Returns the
    plan dict; it raises nothing in the game.
    """
    burrow_name = _require_str(burrow_name, "burrow_name")
    if not burrow_name.strip():
        raise ValueError("burrow_name: must not be blank")
    alert_name = _require_str(alert_name, "alert_name")
    if not alert_name.strip():
        raise ValueError("alert_name: must not be blank")
    return {"alert_name": alert_name, "burrow_name": burrow_name}


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------

def room_rank(room_type: Any, value: Any) -> dict[str, Any]:
    """Rank a room by its value (the game's number).

    Returns ``{"rank", "threshold", "value"}`` with the rank
    name from the wiki Zone page table (Meager / Modest /
    Quarters / Decent / Fine / Great / Grand / Royal). A
    ``None`` value means the game has not reported one: the
    rank is ``None`` with a reason, never a guessed rank.
    """
    room_type = _require_str(room_type, "room_type")
    if room_type not in ROOM_TYPES:
        raise ValueError(f"room_type: unknown {room_type!r} "
                         f"(choose from {', '.join(sorted(ROOM_TYPES))})")
    if value is None:
        return {"rank": None, "threshold": None, "value": None,
                "reason": "room value not reported by the game"}
    value = _require_int(value, "value")
    if value < 0:
        raise ValueError(f"value: want >= 0, got {value}")
    column = {"bedroom": 1, "dining": 2, "office": 3}[room_type]
    best = ROOM_RANKS[0]
    for row in ROOM_RANKS:
        if value >= row[0]:
            best = row
        else:
            break
    return {"rank": best[column], "threshold": best[0],
            "value": value}


def assign_rooms(rooms: Any, citizens: Any,
                 priority: Any = None) -> dict[str, Any]:
    """Assign rooms to citizens. Returns proposals, not facts:
    the room-designation write route is UNVERIFIED (see the
    module docstring), so the harness never claims a room is
    assigned until the game says so.

    Rules: one bedroom per dwarf (a dwarf with a bedroom
    already keeps it); unassigned bedrooms go to dwarves
    without one, best room first; dining rooms and offices are
    communal / official rooms and are reported, not assigned
    per dwarf. ``priority`` is an optional list of citizen
    ids, first = best bedroom; without it, assignment is by
    citizen id order and the result says so. Returns
    ``{"proposals", "unassigned_citizens", "spare_rooms",
    "note"}``; each proposal is ``{"citizen_id", "name",
    "room_id", "room_type", "room_value", "room_rank",
    "reason"}``.
    """
    rooms = _require_list(rooms, "rooms")
    citizens = _require_list(citizens, "citizens")
    if priority is not None:
        priority = _require_list(priority, "priority")
        for raw in priority:
            _require_int(raw, "priority[]")
    clean_rooms: list[dict[str, Any]] = []
    for i, room in enumerate(rooms):
        room = _require_dict(room, f"rooms[{i}]")
        rtype = room.get("type")
        if rtype not in ROOM_TYPES:
            raise ValueError(f"rooms[{i}].type: unknown {rtype!r}")
        if "id" not in room:
            raise ValueError(f"rooms[{i}]: missing 'id'")
        rid = _require_int(room["id"], f"rooms[{i}].id")
        value = room.get("value")
        if value is not None:
            _require_int(value, f"rooms[{i}].value")
        owner = room.get("owner_id")
        if owner is not None:
            _require_int(owner, f"rooms[{i}].owner_id")
        clean_rooms.append({"id": rid, "type": rtype,
                            "value": value, "owner_id": owner,
                            "pos": room.get("pos")})
    citizen_ids: list[int] = []
    names: dict[int, Any] = {}
    for i, citizen in enumerate(citizens):
        cid = _citizen_id(citizen, f"citizens[{i}]")
        citizen_ids.append(cid)
        name = citizen.get("name")
        if name is not None:
            _require_str(name, f"citizens[{i}].name")
        names[cid] = name
    owned_bedrooms = {r["owner_id"] for r in clean_rooms
                      if r["type"] == "bedroom"
                      and r["owner_id"] is not None}
    needy = [cid for cid in citizen_ids if cid not in owned_bedrooms]
    if priority is not None:
        order = [cid for cid in priority if cid in needy]
        order += [cid for cid in needy if cid not in order]
    else:
        order = sorted(needy)
    free_bedrooms = [r for r in clean_rooms
                     if r["type"] == "bedroom"
                     and r["owner_id"] is None]
    # Best room first: known values desc, unknown values last.
    free_bedrooms.sort(key=lambda r: (
        r["value"] is None,
        -(r["value"] if r["value"] is not None else 0)))
    proposals: list[dict[str, Any]] = []
    for cid, room in zip(order, free_bedrooms):
        rank = room_rank("bedroom", room["value"])
        proposals.append({"citizen_id": cid, "name": names[cid],
                          "room_id": room["id"],
                          "room_type": "bedroom",
                          "room_value": room["value"],
                          "room_rank": rank["rank"],
                          "reason": "proposal: best free bedroom "
                          "for this dwarf"})
    assigned_ids = {p["citizen_id"] for p in proposals}
    unassigned = [cid for cid in needy if cid not in assigned_ids]
    spare = [r["id"] for r in free_bedrooms[len(proposals):]]
    communal = [r for r in clean_rooms if r["type"] != "bedroom"]
    note = (f"{len(proposals)} bedroom proposal(s), "
            f"{len(unassigned)} dwarf(s) still without one, "
            f"{len(spare)} spare bedroom(s), "
            f"{len(communal)} communal room(s) reported")
    if priority is None:
        note += "; no priority given, assigned by citizen id order"
    return {"proposals": proposals,
            "unassigned_citizens": unassigned,
            "spare_rooms": spare,
            "communal_rooms": [{"id": r["id"], "type": r["type"],
                                "value": r["value"]}
                               for r in communal],
            "note": note}


def room_needs(rooms: Any, citizens: Any,
               officials: Any = None) -> dict[str, Any]:
    """Have/need for rooms: bedrooms needed (citizens without
    one), whether a dining hall exists, and offices needed for
    officials. ``officials`` is the caller-supplied list of
    citizen ids holding an office (noble / administrator);
    when it is None the office need is ``None`` with a reason
    — the module does not guess who holds office from the
    observe state, which carries no office field.
    """
    rooms = _require_list(rooms, "rooms")
    citizens = _require_list(citizens, "citizens")
    if officials is not None:
        officials = _require_list(officials, "officials")
        for raw in officials:
            _require_int(raw, "officials[]")
    bedrooms = 0
    owned: set[int] = set()
    dining = False
    offices = 0
    for i, room in enumerate(rooms):
        room = _require_dict(room, f"rooms[{i}]")
        rtype = room.get("type")
        if rtype not in ROOM_TYPES:
            raise ValueError(f"rooms[{i}].type: unknown {rtype!r}")
        if rtype == "bedroom":
            bedrooms += 1
            owner = room.get("owner_id")
            if owner is not None:
                _require_int(owner, f"rooms[{i}].owner_id")
                owned.add(owner)
        elif rtype == "dining":
            dining = True
        else:
            offices += 1
    n_citizens = len(citizens)
    for i, citizen in enumerate(citizens):
        _citizen_id(citizen, f"citizens[{i}]")
    bedrooms_needed = max(0, n_citizens - bedrooms)
    if officials is None:
        offices_needed: Optional[int] = None
        offices_reason = ("office holders unknown: the observe "
                          "state carries no office field")
    else:
        # Offices are rooms, not per-dwarf ownership: count
        # office rooms against officials.
        offices_needed = max(0, len(officials) - offices)
        offices_reason = (f"{len(officials)} official(s), "
                          f"{offices} office room(s)")
    return {"bedrooms": bedrooms,
            "bedrooms_needed": bedrooms_needed,
            "citizens_without_bedroom": max(
                0, n_citizens - len(owned)),
            "dining_hall": dining,
            "offices": offices,
            "offices_needed": offices_needed,
            "offices_reason": offices_reason}


# ---------------------------------------------------------------------------
# Zones
# ---------------------------------------------------------------------------

def plan_zone(zone_type: Any, pos: Any, width: int = 5,
              height: int = 5) -> dict[str, Any]:
    """Plan an activity zone: the ``create_zone`` argument
    shape. Validates the kind against the 11 live
    ``ZONE_KINDS`` and the size against the ``create_zone``
    bounds (1..31 each way). Returns the plan dict; it
    creates nothing in the game."""
    zone_type = _require_str(zone_type, "zone_type")
    if zone_type not in ZONE_KINDS:
        raise ValueError(f"zone_type: unknown {zone_type!r} "
                         f"(choose from {', '.join(sorted(ZONE_KINDS))})")
    pos = _require_pos(pos, "pos")
    width = _require_int(width, "width")
    height = _require_int(height, "height")
    if not 1 <= width <= 31 or not 1 <= height <= 31:
        raise ValueError(f"size: want 1..31 each way, got "
                         f"{width}x{height}")
    return {"zone_type": zone_type, "pos": list(pos),
            "width": width, "height": height}


def zone_inventory(buildings: Any,
                   zones: Any = None) -> dict[str, Any]:
    """Count zones by kind from the buildings list.

    The buildings read-back carries NO zone kind today
    (``buildings.lua`` emits type/subtype only), so a Civzone
    entry without a caller-supplied ``zones`` list lands in
    the ``"unknown"`` bucket — never guessed. ``zones`` is
    the caller-supplied list of ``{"building_id", "kind"}``
    dicts (the shape the coordinator's Lua extension will
    emit). Returns ``{"by_kind", "unknown", "total",
    "note"}``.
    """
    buildings = _require_list(buildings, "buildings")
    known: dict[int, str] = {}
    if zones is not None:
        zones = _require_list(zones, "zones")
        for i, zone in enumerate(zones):
            zone = _require_dict(zone, f"zones[{i}]")
            if "building_id" not in zone or "kind" not in zone:
                raise ValueError(f"zones[{i}]: want "
                                 f"'building_id' and 'kind'")
            bid = _require_int(zone["building_id"],
                               f"zones[{i}].building_id")
            kind = _require_str(zone["kind"], f"zones[{i}].kind")
            if kind not in ZONE_KINDS:
                raise ValueError(f"zones[{i}].kind: unknown "
                                 f"{kind!r}")
            known[bid] = kind
    by_kind: dict[str, int] = {}
    unknown = 0
    total = 0
    for i, building in enumerate(buildings):
        building = _require_dict(building, f"buildings[{i}]")
        if building.get("type") != "Civzone":
            continue
        total += 1
        bid = building.get("id")
        if bid is not None:
            _require_int(bid, f"buildings[{i}].id")
        kind = known.get(bid) if bid is not None else None
        if kind is None:
            unknown += 1
        else:
            by_kind[kind] = by_kind.get(kind, 0) + 1
    note = (f"{total} zone(s), {unknown} of unknown kind"
            if unknown else f"{total} zone(s), all kinds known")
    if zones is None and total:
        note += ("; zone kinds need the buildings.lua zone_kind "
                 "field (see docs/integrations/INTEGRATION-R2-15.md)")
    return {"by_kind": by_kind, "unknown": unknown,
            "total": total, "note": note}


def zone_needs(state: Any) -> dict[str, Any]:
    """Have/need per zone purpose from the observe-shaped
    state. ``state`` keys (each a bool, int, or absent when
    unknown): ``patients`` (wounded/sick citizens — a hospital
    zone is needed when > 0), ``animals`` (tame animals — a
    pen/pasture is needed when > 0), ``zones`` (the
    :func:`zone_inventory` result, or absent). Every zone kind
    is reported as ``{"have": bool|None, "needed": bool|None,
    "reason": str}``; unknown inputs give ``None`` with a
    reason, never a guessed need.
    """
    state = _require_dict(state, "state")
    patients = state.get("patients")
    if patients is not None:
        patients = _require_int(patients, "state.patients")
        if patients < 0:
            raise ValueError("state.patients: want >= 0, "
                             f"got {patients}")
    animals = state.get("animals")
    if animals is not None:
        animals = _require_int(animals, "state.animals")
        if animals < 0:
            raise ValueError("state.animals: want >= 0, "
                             f"got {animals}")
    inventory = state.get("zones")
    have: dict[str, bool] = {}
    if inventory is not None:
        inventory = _require_dict(inventory, "state.zones")
        by_kind = inventory.get("by_kind")
        if by_kind is not None:
            by_kind = _require_dict(by_kind, "state.zones.by_kind")
            for kind, count in by_kind.items():
                have[kind] = _require_int(
                    count, f"state.zones.by_kind.{kind}") > 0
    out: dict[str, Any] = {}
    for kind in sorted(ZONE_KINDS):
        has = have.get(kind)
        if kind == "hospital":
            needed: Optional[bool] = (patients > 0
                                      if patients is not None
                                      else None)
            reason = ("patients present" if needed else
                      "no patients" if needed is False else
                      "patient count unknown")
        elif kind == "pen_pasture":
            needed = (animals > 0 if animals is not None else None)
            reason = ("animals present" if needed else
                      "no animals" if needed is False else
                      "animal count unknown")
        elif kind == "meeting_area":
            needed = True
            reason = "civilians need somewhere to socialise"
        else:
            needed = None
            reason = "no trigger in the observe state"
        out[kind] = {"have": has, "needed": needed,
                     "reason": reason}
    return out


# ---------------------------------------------------------------------------
# Dump parsers
# ---------------------------------------------------------------------------

def parse_burrow_dump(dump: Any) -> dict[str, Any]:
    """Parse the ``BURROW_DUMP_LUA`` / ``probe_burrows.lua``
    output. Returns ``{"ok", "burrows", "alerts",
    "civ_alert_idx", "next_burrow_id", "next_alert_id",
    "create_probe", "error"}``; a failed dump returns
    ``ok=False`` with the error, never a partial burrow list
    presented as complete. Each burrow carries its id, name,
    UI colours/symbol (``fg_color`` / ``bg_color`` / ``tile``),
    ``limit_workshops``, tile count and assigned unit ids;
    each alert carries its id, name and burrow ids. The
    ``units`` field is a list of unit ids (the live probe's
    shape); an int count (the old draft's shape) is accepted
    and reported as ``units_count`` with ``units`` None. The
    input may be the raw probe output (top-level ``ok``) or
    the nested observe-section value (no ``ok`` key — treated
    as ok when the burrows list is present)."""
    dump = _require_dict(dump, "dump")
    if "ok" in dump and not dump["ok"]:
        return {"ok": False, "burrows": [], "alerts": [],
                "civ_alert_idx": None, "next_burrow_id": None,
                "next_alert_id": None, "create_probe": {},
                "error": dump.get("error")}
    burrows = _require_list(dump.get("burrows"), "dump.burrows")
    clean: list[dict[str, Any]] = []
    for i, burrow in enumerate(burrows):
        burrow = _require_dict(burrow, f"dump.burrows[{i}]")
        if "id" not in burrow or "name" not in burrow:
            raise ValueError(f"dump.burrows[{i}]: want 'id' "
                             f"and 'name'")
        tiles = burrow.get("tiles")
        if tiles is not None:
            _require_int(tiles, f"dump.burrows[{i}].tiles")
        units = burrow.get("units")
        units_list: Optional[list[int]] = None
        units_count: Optional[int] = None
        if units is not None:
            if isinstance(units, list):
                units_list = [
                    _require_int(u, f"dump.burrows[{i}].units[]")
                    for u in units]
                units_count = len(units_list)
            else:
                units_count = _require_int(
                    units, f"dump.burrows[{i}].units")
        extra: dict[str, Any] = {}
        for key in ("fg_color", "bg_color", "tile",
                    "limit_workshops"):
            value = burrow.get(key)
            if value is not None:
                extra[key] = _require_int(
                    value, f"dump.burrows[{i}].{key}")
        clean.append({"id": _require_int(burrow["id"],
                                         f"dump.burrows[{i}].id"),
                      "name": _require_str(burrow["name"],
                                           f"dump.burrows[{i}].name"),
                      "tiles": tiles,
                      "units": units_list,
                      "units_count": units_count,
                      **extra})
    alerts = dump.get("alerts")
    clean_alerts: list[dict[str, Any]] = []
    if alerts is not None:
        alerts = _require_list(alerts, "dump.alerts")
        for i, alert in enumerate(alerts):
            alert = _require_dict(alert, f"dump.alerts[{i}]")
            if "id" not in alert or "name" not in alert:
                raise ValueError(f"dump.alerts[{i}]: want 'id' "
                                 f"and 'name'")
            burrow_ids = alert.get("burrows")
            ids: list[int] = []
            if burrow_ids is not None:
                ids = [_require_int(
                    raw, f"dump.alerts[{i}].burrows[]")
                    for raw in _require_list(
                        burrow_ids, f"dump.alerts[{i}].burrows")]
            clean_alerts.append({
                "id": _require_int(alert["id"],
                                   f"dump.alerts[{i}].id"),
                "name": _require_str(alert["name"],
                                     f"dump.alerts[{i}].name"),
                "burrows": ids})
    civ_alert_idx = dump.get("civ_alert_idx")
    if civ_alert_idx is not None:
        _require_int(civ_alert_idx, "dump.civ_alert_idx")
    next_burrow_id = dump.get("next_burrow_id")
    if next_burrow_id is not None:
        _require_int(next_burrow_id, "dump.next_burrow_id")
    next_alert_id = dump.get("next_alert_id")
    if next_alert_id is not None:
        _require_int(next_alert_id, "dump.next_alert_id")
    probe = dump.get("create_probe")
    if probe is None:
        probe = {}
    else:
        probe = _require_dict(probe, "dump.create_probe")
    return {"ok": True, "burrows": clean,
            "alerts": clean_alerts,
            "civ_alert_idx": civ_alert_idx,
            "next_burrow_id": next_burrow_id,
            "next_alert_id": next_alert_id,
            "create_probe": probe, "error": None}


def parse_room_dump(dump: Any) -> dict[str, Any]:
    """Parse the ``ROOM_DUMP_LUA`` output. Returns ``{"ok",
    "rooms", "world_rooms", "error"}``; each room carries the
    furniture building id, its type, its pos, and the game's
    description (empty string when the furniture has no room).
    """
    dump = _require_dict(dump, "dump")
    if not dump.get("ok", False):
        return {"ok": False, "rooms": [], "world_rooms": None,
                "error": dump.get("error")}
    rooms = _require_list(dump.get("rooms"), "dump.rooms")
    clean: list[dict[str, Any]] = []
    for i, room in enumerate(rooms):
        room = _require_dict(room, f"dump.rooms[{i}]")
        for key in ("building_id", "type", "pos", "description"):
            if key not in room:
                raise ValueError(f"dump.rooms[{i}]: missing "
                                 f"{key!r}")
        clean.append({"building_id": _require_int(
            room["building_id"], f"dump.rooms[{i}].building_id"),
            "type": _require_str(room["type"],
                                 f"dump.rooms[{i}].type"),
            "pos": _require_pos(room["pos"],
                                f"dump.rooms[{i}].pos"),
            "description": _require_str(
                room["description"],
                f"dump.rooms[{i}].description")})
    probe = dump.get("probe")
    world_rooms: Optional[bool] = None
    if probe is not None:
        probe = _require_dict(probe, "dump.probe")
        world_rooms = probe.get("world_rooms")
        if world_rooms is not None and not isinstance(world_rooms,
                                                      bool):
            raise TypeError("dump.probe.world_rooms: want a bool "
                            "or None")
    return {"ok": True, "rooms": clean,
            "world_rooms": world_rooms, "error": None}


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------

def summarize(state: Any) -> dict[str, Any]:
    """One-call brief over burrows, rooms and zones for a state
    dict. ``state`` keys (all optional): ``burrows`` (the
    :func:`parse_burrow_dump` result), ``rooms`` (room dicts),
    ``citizens`` (observe-shaped citizens), ``buildings``,
    ``zones`` (zone inventory input), ``patients``,
    ``animals``. Anything absent is ``None`` with a reason —
    the observe state carries no burrows / rooms / zones
    today, so a summary that claimed counts from nothing
    would be a lie."""
    state = _require_dict(state, "state")
    out: dict[str, Any] = {}
    burrows = state.get("burrows")
    if burrows is None:
        out["burrows"] = {"count": None,
                          "reason": "no burrow data in the state"}
    else:
        burrows = _require_dict(burrows, "state.burrows")
        lst = _require_list(burrows.get("burrows"),
                            "state.burrows.burrows")
        out["burrows"] = {"count": len(lst),
                          "names": [b.get("name") for b in lst]}
    rooms = state.get("rooms")
    citizens = state.get("citizens")
    if rooms is None or citizens is None:
        out["rooms"] = {"bedrooms": None,
                        "reason": "no room or citizen data in "
                        "the state"}
    else:
        needs = room_needs(rooms, citizens)
        out["rooms"] = {"bedrooms": needs["bedrooms"],
                        "bedrooms_needed": needs["bedrooms_needed"],
                        "dining_hall": needs["dining_hall"]}
    buildings = state.get("buildings")
    zones = state.get("zones")
    if buildings is None:
        out["zones"] = {"total": None,
                        "reason": "no building data in the state"}
    else:
        out["zones"] = zone_inventory(buildings, zones)
    parts: list[str] = []
    b = out["burrows"]
    parts.append("burrows: " + (str(b["count"]) if b["count"] is not None
                                else "unknown"))
    r = out["rooms"]
    parts.append("bedrooms: " + (str(r["bedrooms"]) if r.get("bedrooms")
                                 is not None else "unknown"))
    z = out["zones"]
    parts.append("zones: " + (str(z["total"]) if z.get("total")
                              is not None else "unknown"))
    out["brief"] = "; ".join(parts)
    return out


def burrow_snapshot_lines(state: Any) -> list[str]:
    """Snapshot lines for the assembler: burrows + civilian
    alert, from the observe state.

    ``state`` is the observe-shaped dict; ``state["burrows"]``
    is the :func:`parse_burrow_dump` result. No section means
    a ValueError (the assembler renders it unavailable); no
    burrows means "none defined yet". One line per burrow
    (capped at 3, then "and N more"), plus one line for the
    civilian alert: "none (Inactive)" when the index is 0 or
    the entry is named Inactive, otherwise RAISED with the
    burrow names it covers. Never more than 5 lines (3 burrow
    lines + "and N more" + alert).
    """
    state = _require_dict(state, "state")
    parsed = state.get("burrows")
    if parsed is None:
        raise ValueError("no burrows section in the observe "
                         "state")
    parsed = _require_dict(parsed, "state.burrows")
    burrows = _require_list(parsed.get("burrows"),
                            "state.burrows.burrows")
    lines: list[str] = []
    if not burrows:
        lines.append("Burrows: none defined yet.")
    else:
        for burrow in burrows[:3]:
            burrow = _require_dict(burrow, "burrow")
            name = _require_str(burrow.get("name"), "burrow.name")
            count = burrow.get("units_count")
            if count is None:
                units = burrow.get("units")
                count = (len(units) if isinstance(units, list)
                         else None)
            tiles = burrow.get("tiles")
            lines.append(
                f"{name}: {count if count is not None else '?'} "
                f"citizen(s), {tiles if tiles is not None else '?'} "
                f"tile(s)")
        if len(burrows) > 3:
            lines.append(f"... and {len(burrows) - 3} more burrow(s)")
    alerts = parsed.get("alerts")
    idx = parsed.get("civ_alert_idx")
    if isinstance(alerts, list) and isinstance(idx, int):
        entry = alerts[idx] if 0 <= idx < len(alerts) else None
        if entry is None:
            lines.append("Civilian alert: unknown index "
                         f"{idx} — state not understood")
        elif idx == 0 or str(entry.get("name")) == "Inactive":
            lines.append("Civilian alert: none (Inactive).")
        else:
            by_id = {b.get("id"): b.get("name") for b in burrows
                     if isinstance(b, dict)}
            names = [str(by_id.get(bid, f"burrow #{bid}"))
                     for bid in entry.get("burrows") or []]
            lines.append(
                f"Civilian alert: RAISED on "
                f"{', '.join(names) if names else 'no burrow'} "
                f"— all civilians restricted to it.")
    return lines
