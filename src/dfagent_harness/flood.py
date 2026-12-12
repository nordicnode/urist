"""Flood detection and response (R2-14, harness-level).

Prevention exists; detection and response do not. ``digging.py``
warns "aquifer rock at z{z} — digging here floods the fort" and
"water at z{z} — digging here floods the fort"; ``column.py`` warns
the same. Every "flood" hit in the code before this module is
flood-FILL (the region algorithm), not a fort flooding. No flood
event kind, no flood attention item. This module is the detection
and response half. Pure logic over observe-state dicts and water
tile lists; no DFHack/RPC calls, no clock, no harness imports.
The daemon calls it and acts on the verdicts; the wiring lives in
INTEGRATION.md (the coordinator does it at merge time).

The spec is docs/ADVANCED_MECHANICS.md §6. Everything below is
grounded in that doc. Anything the doc leaves open, or that only
a live game can settle, is marked UNVERIFIED in the output that
carries it — never asserted as fact.

What the module consumes — the shapes are the observe state's own:

* water tiles: ``{"x", "y", "z", "depth", "liquid"}`` where
  ``depth`` is ``TileDesignation.flow_size`` (0–7) and ``liquid``
  is ``"water"`` (``liquid_type`` false) or ``"magma"``
  (``liquid_type`` true). The source is the embedded
  ``FORT_WATER_SCAN_LUA`` probe (same reads as ``survey.lua``:
  ``flow_size`` + ``liquid_type`` per tile, bounded to a fort
  bbox), parsed by ``parse_fort_water_scan``. The survey's
  per-block water aggregates are too coarse for this: detection
  needs per-tile positions. Nothing reads water in fort areas
  per tick today, and there is no "water where it shouldn't be"
  detector — that is what ``detect_flood`` is.
* fort areas: a list of rects ``{"x1", "y1", "x2", "y2", "z"}``
  (the buildings.lua rect shape) covering the fort's lived and
  worked areas — rooms, corridors, workshops, stockpiles. The
  daemon derives them from the buildings list + zones, and the
  water scan is bounded to the bbox they union to — so every
  scanned cluster is already inside the fort's volume and the
  detector does NOT re-filter clusters by rect: the rects bound
  the search, they do not decide the flood. Without them the
  module cannot tell a flood from normal water, so
  ``detect_flood`` refuses (``ok: False``) instead of guessing.
  A fort-area rect is a BOUNDING box (the spatial areas merge
  all connected open space into one region, so one rect can span
  the whole map) — being inside a rect only says the water is
  in the fort's open space, never that it threatens a lived
  room. The LIVED test below is what makes a flood a flood.
* the lived-room test: a water cluster counts as a flood only
  when it touches a real lived room — a tile inside a building
  rect (workshop, stockpile, furniture, zone), a tile a citizen
  stands in or next to, or a tile in a lived spatial region
  (``lived_blocks``: the block indices of the non-surface areas
  holding buildings or citizens, from ``spatial.derive_areas``)
  that is TILE-connected to a lived room. Block membership alone
  is NOT connectivity, and the lived-block clause is gated on a
  tile-level flood-fill verdict (``connectivity``): the fill
  walks from the cluster through open (non-wall) tiles, level
  and downhill only — unpressurized water never climbs to a
  higher z (the S2 pocket's RAMP_TOP tiles sit directly above
  the water with the level above dry for in-game months) — and
  is lived only when it reaches a building tile or a citizen
  tile.
  PROVEN live on S2 2026-12-04: 12 RAMP tiles, depth 5-6, at
  (67,124,z65) + (70,124,z65), in a dug pocket completely
  surrounded by solid WALL — the old rect-only test fired P1 on
  every scan for water that threatened nothing, because
  area_0001 spans the whole map; and the block-membership test
  that replaced it fired P1 too, because pocket block 9448 sits
  in ``lived_blocks`` (n=565, exactly area_0001's blocks): the
  region flood-fill joins blocks by adjacency and scan.lua
  marks a block open when ANY tile is walkable, so the sealed
  pocket block joins the stockpile region. A cluster that
  touches none of those is an ISOLATED pocket (a dug pocket
  walled off in solid rock, undug aquifer water): it is reported
  in ``isolated_clusters`` and named in the summary and the
  snapshot, but it is never a flood, never P1, fires no event
  and plans no response. When no lived evidence is supplied at
  all (no state, no ``lived_blocks``) the test cannot run, so
  the cluster is reported as a flood and the result says so
  (``lived_evidence: False``) — an unknown is never silently
  reported as isolated. The same fail-safe applies to the
  connectivity verdict itself: no resolver, a resolver that
  raises, or a verdict of None (the fill hit its visited cap)
  all keep the cluster a flood — only an explicit False
  (the fill exhausted without reaching a lived tile) isolates
  it. Surface areas are excluded from ``lived_blocks`` (their
  open tiles include the great outdoors — the brook — so a
  surface region can never make water "lived" by connectivity
  alone): on a fort whose main region is labelled surface
  (region5/Udibendok 2026-12-04: area_0001 holds all 12
  buildings and all 15 citizens yet ``lived_blocks`` is empty),
  corridor water is isolated until it reaches a room or a
  dwarf — the building-touch and citizen clauses carry
  detection there.
* normal water: a list of rects like the fort areas, each with
  an optional ``"kind"`` (``"well"``, ``"brook"``, ``"reservoir"``,
  ``"cistern"``) — water that legitimately sits inside the fort
  areas. Water inside a normal-water rect is never a flood.
* the observe state (optional): ``state["units"]`` citizens with
  ``pos`` [x, y, z] (units.lua) and ``state["buildings"]["list"]``
  with ``type`` + rects (buildings.lua). Used only for the
  at-risk assessment. When no state is supplied, at-risk counts
  are ``None`` — never 0. A count of 0 is a claim; ``None`` is
  "not measured".
* survey water bodies (prevention only): the survey's water
  aggregates ``{"z", "tiles", "max_depth"}`` per block, or a list
  of water tiles outside the fort. Aquifer z-levels from the
  survey (``aquifer_by_z``), never inferred from tile data.

Rules the module enforces (the doc's, not mine):

* A flood is a scanned water cluster that touches a lived room
  (the test above). Water inside a normal-water rect is never a
  flood, however deep. A cluster that touches no lived room is
  isolated, not a flood. Magma touching a lived room is always
  a flood (severity critical) — detection is liquid-agnostic;
  the response is not.
* Depth is ``flow_size`` 0–7. Depth >= ``DROWNING_DEPTH`` (4) is
  treated as drowning risk for a dwarf standing in the tile.
  (Wiki rule; UNVERIFIED live — no drowning has been, or should
  be, observed to prove it. The threshold is a named constant
  so a live observation can correct it in one place.)
* Severity: ``critical`` — a dwarf in a tile at drowning depth,
  or magma touching a lived room; ``danger`` — water at drowning
  depth touching a lived room, or a dwarf in flooded tiles at
  any depth, or a cluster that is rising; ``watch`` — shallow
  water touching a lived room, no dwarf at risk, not rising;
  ``none`` — no water touching a lived room at all.
* The response follows the doc's composed flood-response task,
  in the doc's order, as §0 recipe steps (``{"task", "action",
  "verify"}``): identify the source, wall it off or close the
  floodgate, drain it, rescue drowning dwarves. Each step says
  whether it is executable today or decision-owed, with the
  reason. A step that would seal the fort in, or send a dwarf
  into a flooded area, is returned as a decision owed to the
  model, never auto-executed.
* The drain route is the doc's tension, stated plainly:
  ``digging.py`` ``HAZARD_CLASSES`` refuses digs into/through
  water ("digging here floods the fort"). A deliberate drain
  channel toward water is exactly what that check refuses, so
  the drain uses its own check (``drain_check``: channel away
  from the fort, toward a safe outlet), not ``check_dig_box``
  as-is. A drain path that fails ``drain_check`` is refused
  with the fix named, never dug anyway.
* Map-edge outlets are undiggable by game rule — PROVEN live
  2026-12-04 on scratch (region5 flooded save), all four edges
  at reachable fort-level sites, Dig and stair: the west edge
  (x=0) never creates a Dig job for a tile with a dry, open,
  reachable neighbour (the designation sits for 120 s, no job,
  no gamelog cancel), and a stair job there is created then
  cancelled as "Inappropriate dig square"; the north (y=0),
  south (y=max-1) and east (x=max-1) edges, each reached by a
  dug tunnel at z=49, have their Dig jobs claimed then cancelled
  as "Inappropriate dig square" (at south/east the job is
  created and cancelled between ~2.5 s polls, the gamelog
  proving it existed) and their stair jobs likewise. No edge
  is diggable anywhere. The drain therefore NEVER ends on a
  map-edge tile: ``plan_drain_channel`` truncates the path to a
  sump one tile inside the edge (the last diggable tile) and
  says so (``"sump": True``), and ``drain_check`` refuses any
  path that still ends on the edge. A sump is a real
  mitigation, not a silent redefinition: the west tunnel proved
  live that water flows out of the rooms into a dead-end tunnel
  (8 wet tiles along it) — it holds water out of the rooms but
  cannot empty off the map while the source stays open, and
  the response plan's drain step says exactly that.
  ``drain_check``'s ``fort_areas`` input must be precise lived
  rects (building rects), NOT spatial area bboxes: an area bbox
  spans the whole map, so the outlet-clearance rule (outlet >= 3
  tiles from a fort area) can never pass on such a fort — PROVEN
  on S2 2026-12-04, every map-edge outlet refused. The daemon
  passes building rects to the drain. Detection itself no longer
  filters clusters by rect at all: the scan is bounded to the
  fort bbox the rects union to, and the lived test classifies
  every scanned cluster.
* Floodgates, hatches and grates are built by the harness
  (``act_furniture.lua``, 1×1 Construct job, needs the item to
  exist). Operating one needs a linked lever, and there is NO
  DFHack "link lever" API (ADVANCED_MECHANICS §6: ``advfort.lua``
  ``fake_linking`` is self-described fake; ``lever.rb``
  ``PullLever`` pulls but does not link). So "close the
  floodgate" is always a decision-owed step until the lever
  route is resolved live — the module never claims a floodgate
  can be closed today. (A lever deep-dive is a separate track;
  this module does not try to solve it.)
* There is NO wall-build action in the harness (``actions.py``
  has build_workshop / build_farm_plot / build_furniture, no
  wall). "Wall off the source" is proposed as a construction
  the coordinator must add, never claimed executable.
* There is NO burrow-create in DFHack (ADVANCED_MECHANICS §7:
  direct struct construction is the route, unbuilt). So
  evacuation is proposed as a move/evacuate step the model
  decides, never executed by this module.
* The floodgate/hatch/grate state (``gate_flags``) is not read
  by the harness today (buildings.lua emits no gate state), so
  a floodgate's open/closed state is ``"unknown"`` until the
  read-back lands. The module never claims a floodgate is open
  or closed.
* Recovery is honest the same way the history module is:
  counts with no evidence are ``None``, never 0; a recovery
  assessment without a fresh water scan says water-remaining
  is unknown, never "drained".
* General hazard pattern (the doc's words, not a one-off flood
  hack): detection clusters any liquid and the response shape
  is the same for any liquid; the water drain step is the only
  liquid-specific part. For magma the drain step is refused
  ("magma is not drained by channel — seal it off only") and
  the response is isolate + evacuate.

Refusal semantics: a detection or plan that cannot be made
honestly is returned as a refusal (``ok: False`` with a reason
and a fix), never auto-executed and never silently skipped.
Malformed input raises ValueError — loudly, at the point of
the bad call, never a silent skip.

UNVERIFIED (live proof must settle these before any of them is
trusted as fact):

* ``DROWNING_DEPTH`` = 4 (wiki rule; no live drowning observed).
* The ``FORT_WATER_SCAN_LUA`` probe has never run against a
  live game: its bbox cost, its output shape, and whether a
  fort-bbox scan stays fast enough to run on the designations
  cadence are all unproven. (survey.lua's lesson applies: a
  per-tile designation read is ~30 us and a full-map per-tile
  read wedged DF for 180 s+ — the probe is bbox-bounded by
  design and must never be run full-map.)
* Floodgate open/closed state (``gate_flags``) is not read by
  the harness; the read-back fields do not exist yet.
* The drain channel has been dug live as a Default tunnel
  (R2-14 wiring, 2026-12-04: 84 tiles to the west edge, water
  flowed into it) — but how fast a sump drains a flooded area,
  and whether it ever empties the rooms while the source stays
  open, is unproven: the rooms stayed flooded with the source
  open, so the sump is a holding mitigation, not a cure.
* No flood has ever been observed live on the fort, so the
  severity tiers, the rise-rate thresholds and the source
  heuristics are reasoned, not measured.
* ``drain-aquifer.lua`` is NOT used (it strips aquifer flags
  map-wide, irreversible) and ``liquids.paint`` is unprobed
  with undocumented argument semantics — neither is a drain
  route, and this module never calls them.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "DROWNING_DEPTH",
    "FLOW_MAX",
    "LIQUIDS",
    "SEVERITIES",
    "FORT_WATER_SCAN_LUA",
    "FLOOD_CONNECTIVITY_LUA",
    "parse_flood_connectivity",
    "parse_fort_water_scan",
    "cluster_water_tiles",
    "detect_flood",
    "diff_scans",
    "identify_source",
    "drain_check",
    "plan_drain_channel",
    "plan_response",
    "plan_prevention",
    "assess_recovery",
    "flood_snapshot_lines",
    "flood_event",
]

#: Depth (flow_size) at which water is treated as a drowning risk
#: for a dwarf standing in the tile. Wiki rule; UNVERIFIED live.
DROWNING_DEPTH = 4

#: flow_size range: TileDesignation bits 0-2.
FLOW_MAX = 7

#: Liquids the detector knows. ``liquid_type`` false = water,
#: true = magma (survey.lua).
LIQUIDS = ("water", "magma")

#: Severity tiers, least to worst.
SEVERITIES = ("none", "watch", "danger", "critical")

#: A rising cluster with at least this many tiles and drowning-depth
#: water is "rising fast" (critical). This is a cluster-size gate,
#: not a between-scans growth count — ``diff_scans`` reports growth
#: separately as ``new_tiles``.
FAST_RISE_TILES = 10

#: A drain channel is refused when its outlet is closer than this
#: many tiles to a fort area (water must go AWAY from the fort).
DRAIN_OUTLET_CLEARANCE = 3

#: A dwarf within this many tiles (Chebyshev, same z) of a flooded
#: tile counts as adjacent to the flood (at risk if the water
#: spreads one tile).
ADJACENT_TILES = 1


# ---------------------------------------------------------------------------
# Embedded Lua probe: fort-area water scan
# ---------------------------------------------------------------------------

#: Bounded water scan over a fort bbox. Same reads as survey.lua
#: (``flow_size`` + ``liquid_type`` per non-solid tile) but bounded
#: to the bbox the caller passes, so it stays cheap. NEVER run
#: full-map: a per-tile designation read is ~30 us and a full-map
#: per-tile read wedged DF for 180 s+ (survey.lua). PARAMS:
#: ``x1, y1, z1, x2, y2, z2`` (tile coords, inclusive).
#: Prints one JSON object: ``{"ok": true, "water": {"tiles": [...],
#: "scan_seconds": ...}}`` where each tile is
#: ``{"x", "y", "z", "depth", "liquid"}``. Run only on the
#: designations cadence (on-demand / when a dig warning fires /
#: periodic slow poll), never per tick.
FORT_WATER_SCAN_LUA = r"""
-- FORT_WATER_SCAN_LUA — water tiles inside a fort bbox (R2-14).
-- PARAMS: x1, y1, z1, x2, y2, z2 (tile coords, inclusive).
-- Same reads as survey.lua: designation.flow_size (0-7 depth) and
-- liquid_type (false = water, true = magma), non-solid tiles only.
-- Bounded to the bbox by design: a full-map per-tile read wedged DF
-- for 180 s+ (survey.lua). Never run without a bbox.
local ok, err = pcall(function()
  local x1 = PARAMS.x1
  local y1 = PARAMS.y1
  local z1 = PARAMS.z1
  local x2 = PARAMS.x2
  local y2 = PARAMS.y2
  local z2 = PARAMS.z2
  local t0 = os.clock()
  local tiles = dfh_arr()
  -- Same tile_info cache as survey.lua: the attrs + enum +
  -- tostring chain is ~50 us; uncached it would dominate the scan.
  local info_cache = {}
  local function tile_info(tt)
    local info = info_cache[tt]
    if info then return info end
    local attrs = df.tiletype.attrs[tt]
    local mat = tostring(df.tiletype_material[attrs.material])
    local shape = tostring(df.tiletype_shape[attrs.shape])
    info = {mat = mat,
            solid = (shape == 'WALL' or shape == 'FORTIFICATION')}
    info_cache[tt] = info
    return info
  end
  -- Iterate ONLY the blocks the bbox overlaps (flood-probe-
  -- latency): the old loop walked every block on the map
  -- (ipairs over map_blocks, ~16k blocks on a tall embark) to
  -- find the few hundred the bbox covers. getTileBlock is the
  -- repo-proven block lookup (column.lua, act_dig.lua); a nil
  -- block is unallocated rock — no tiles, exactly as a block
  -- absent from map_blocks read before. Cheap check first per
  -- tile: flow_size before tiletype/tile_info, so a dry tile
  -- costs one designation read and no info-cache lookup; the
  -- solid test still runs on every wet tile, so the emitted
  -- set is identical (wet solid tiles excluded, as before).
  for bz = z1, z2 do
    for bx = x1 // 16, x2 // 16 do
      for by = y1 // 16, y2 // 16 do
        local blk = dfhack.maps.getTileBlock(bx * 16, by * 16, bz)
        if blk ~= nil then
          local lx1 = math.max(x1 - bx * 16, 0)
          local lx2 = math.min(x2 - bx * 16, 15)
          local ly1 = math.max(y1 - by * 16, 0)
          local ly2 = math.min(y2 - by * 16, 15)
          for x = lx1, lx2 do
            for y = ly1, ly2 do
              local d = blk.designation[x][y]
              if d.flow_size > 0 then
                local info = tile_info(blk.tiletype[x][y])
                if not info.solid then
                  tiles[#tiles + 1] = {
                    x = bx * 16 + x, y = by * 16 + y, z = bz,
                    depth = d.flow_size,
                    liquid = d.liquid_type and 'magma' or 'water',
                  }
                end
              end
            end
          end
        end
      end
    end
  end
  result = {
    ok = true,
    water = {
      tiles = tiles,
      scan_seconds = os.clock() - t0,
    },
  }
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
"""

#: Tile-level connectivity probe (2026-12-04, the lived-block fix):
#: flood-fill from a water cluster through open tiles and say
#: whether the water can reach a lived room. PARAMS: ``starts``
#: (list of [x, y, z] cluster tiles), ``rects`` (list of
#: ``{x1, y1, x2, y2, z}`` building rects), ``citizens`` (list of
#: [x, y, z] citizen positions), ``max_visited`` (int, the fill
#: budget — a fill that exhausts it reports unknown, never a
#: guess). Prints one JSON object: ``{"ok": true, "connectivity":
#: {"connected": bool|null, "reached": "building"|"citizen"|null,
#: "visited": n, "capped": bool}}``. ``connected`` is true when
#: the fill reaches a building-rect tile or a tile within
#: Chebyshev-1 of a citizen (same z — the same citizen rule the
#: detector uses); false when the fill exhausts without reaching
#: one (the water is sealed off from every lived room); null
#: when the fill hit ``max_visited`` (unknown — the caller
#: fail-safes to a flood). The fill moves LEVEL and DOWNHILL
#: ONLY (same z, or z-1) — unpressurized water never climbs to a
#: higher z, so the upward step is excluded deliberately: the S2
#: pocket (12 RAMP tiles at z65, RAMP_TOP directly above each)
#: has sat for in-game months with the level above dry (a water
#: scan over z66 finds 0 tiles), so climbing the ramps would be
#: a false connection. Solidity is the water scan's own: a tile
#: is open when its tiletype shape is neither WALL nor
#: FORTIFICATION. The downward step keeps that solidity (a
#: downward step into a floor tile is the one place the model
#: over-approximates — it can only err toward "flood", never
#: toward a silent "isolated"). Only run for a cluster whose
#: lived verdict rests on the lived-block clause alone (no
#: building touch, no citizen near) — a sealed pocket's fill
#: visits ~its own tiles and stops, so the common case is cheap;
#: a corridor flood's fill stops at the first building tile it
#: reaches.
FLOOD_CONNECTIVITY_LUA = r"""
-- FLOOD_CONNECTIVITY_LUA — tile-level flood connectivity (R2-14).
-- PARAMS: starts ([x,y,z] cluster tiles), rects ({x1,y1,x2,y2,z}
-- building rects), citizens ([x,y,z] citizen positions),
-- max_visited (fill budget, default 100000).
-- BFS from the starts through non-solid tiles, moving LEVEL and
-- DOWNHILL ONLY (same z, or z-1) — unpressurized water never
-- climbs to a higher z. The upward step is excluded deliberately:
-- the S2 pocket (12 RAMP tiles at z65, RAMP_TOP directly above)
-- has sat for in-game months with the level above dry (a water
-- scan over z66 finds 0 tiles), so climbing the ramps would be
-- a false connection. Returns connected=true on reaching a
-- building-rect tile or a tile within Chebyshev-1 of a citizen
-- (same z), false when the fill exhausts, null when max_visited
-- is hit (unknown).
local ok, err = pcall(function()
  local starts = PARAMS.starts or {}
  local rects = PARAMS.rects or {}
  local citizens = PARAMS.citizens or {}
  local max_visited = PARAMS.max_visited or 100000
  local m = df.global.world.map
  local x_max = m.x_count * 16
  local y_max = m.y_count * 16
  local z_max = m.z_count
  -- Block lookup (flood-probe-latency): lazy per-block cache
  -- via getTileBlock (repo-proven, column.lua) instead of
  -- indexing every block on the map up front — a sealed
  -- pocket's fill visits ~its own tiles, so it now pays for
  -- ~one block lookup, not ~16k map_blocks iterations. A nil
  -- block (unallocated) caches as false and reads solid,
  -- exactly as a block missing from the old index did.
  local blocks = {}
  local function block_at(x, y, z)
    local key = (x // 16) + (y // 16) * 1000 + z * 1000000
    local blk = blocks[key]
    if blk == nil then
      blk = dfhack.maps.getTileBlock(x, y, z) or false
      blocks[key] = blk
    end
    return blk
  end
  local info_cache = {}
  local function is_solid(x, y, z)
    if x < 0 or y < 0 or z < 0
      or x >= x_max or y >= y_max or z >= z_max then
      return true
    end
    local blk = block_at(x, y, z)
    if blk == false then return true end
    local tt = blk.tiletype[x % 16][y % 16]
    local info = info_cache[tt]
    if info == nil then
      local attrs = df.tiletype.attrs[tt]
      local shape = tostring(df.tiletype_shape[attrs.shape])
      info = (shape == 'WALL' or shape == 'FORTIFICATION')
      info_cache[tt] = info
    end
    return info
  end
  -- Target tiles: every building-rect tile is a target by rect
  -- membership (checked per visited tile — rects are few);
  -- citizens contribute their tile + the 8 same-z neighbours
  -- (the detector's Chebyshev-1 citizen rule) as a key set.
  local near_citizen = {}
  for _, c in ipairs(citizens) do
    local cx, cy, cz = c[1], c[2], c[3]
    for dx = -1, 1 do
      for dy = -1, 1 do
        near_citizen[(cx + dx) + (cy + dy) * 256
                     + cz * 65536] = true
      end
    end
  end
  -- Target blocks: the blocks overlapped by any building rect,
  -- clamped to the map. A visited tile is tested against the
  -- rects only when its block is a target block (one lookup
  -- instead of a rect loop per tile — the fill roams mostly
  -- non-target blocks).
  local target_blocks = {}
  for _, r in ipairs(rects) do
    if r.z >= 0 and r.z < z_max then
      for bx = math.max(r.x1 // 16, 0),
               math.min(r.x2 // 16, m.x_count - 1) do
        for by = math.max(r.y1 // 16, 0),
                 math.min(r.y2 // 16, m.y_count - 1) do
          target_blocks[bx + by * 1000 + r.z * 1000000] = true
        end
      end
    end
  end
  local function is_target(x, y, z)
    if near_citizen[x + y * 256 + z * 65536] then
      return 'citizen'
    end
    if not target_blocks[(x // 16) + (y // 16) * 1000
                         + z * 1000000] then
      return nil
    end
    for _, r in ipairs(rects) do
      if z == r.z and x >= r.x1 and x <= r.x2
        and y >= r.y1 and y <= r.y2 then
        return 'building'
      end
    end
    return nil
  end
  -- Queue of packed tile keys (x + y*256 + z*65536, all coords
  -- non-negative — try_enqueue bounds-checks first): no table
  -- allocation per queued tile, so a big fill stays fast.
  local visited = {}
  local queue = {}
  local head = 1
  local tail = 0
  local function try_enqueue(x, y, z)
    if x < 0 or y < 0 or z < 0
      or x >= x_max or y >= y_max or z >= z_max then
      return
    end
    local key = x + y * 256 + z * 65536
    if not visited[key] and not is_solid(x, y, z) then
      visited[key] = true
      tail = tail + 1
      queue[tail] = key
    end
  end
  for _, s in ipairs(starts) do
    local key = s[1] + s[2] * 256 + s[3] * 65536
    if not visited[key] then
      visited[key] = true
      tail = tail + 1
      queue[tail] = key
    end
  end
  local reached = nil
  local capped = false
  local count = 0
  while head <= tail do
    local key = queue[head]
    head = head + 1
    count = count + 1
    if count > max_visited then
      capped = true
      break
    end
    local x = key % 256
    local y = (key // 256) % 256
    local z = key // 65536
    local hit = is_target(x, y, z)
    if hit ~= nil then
      reached = hit
      break
    end
    -- Level + downhill only: water never climbs (see header).
    try_enqueue(x + 1, y, z)
    try_enqueue(x - 1, y, z)
    try_enqueue(x, y + 1, z)
    try_enqueue(x, y - 1, z)
    try_enqueue(x, y, z - 1)
  end
  local connected = nil
  if capped then
    connected = nil
  elseif reached ~= nil then
    connected = true
  else
    connected = false
  end
  result = {
    ok = true,
    connectivity = {
      connected = connected,
      reached = reached,
      visited = count,
      capped = capped,
    },
  }
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
"""


# ---------------------------------------------------------------------------
# Input validation (malformed input raises loudly, never silently skips)
# ---------------------------------------------------------------------------

def _require_mapping(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a mapping, got "
                         f"{type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list, got "
                         f"{type(value).__name__}")
    return value


def _require_str(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be a non-empty string, got "
                         f"{value!r}")
    return value


def _require_int(value: Any, what: str, low: int,
                 high: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an int, got {value!r}")
    if value < low or (high is not None and value > high):
        raise ValueError(f"{what} must be in [{low}, "
                         f"{high if high is not None else 'inf'}], "
                         f"got {value}")
    return value


def _pos3(value: Any, what: str = "pos") -> tuple[int, int, int]:
    if isinstance(value, dict):
        try:
            x = value["x"]
            y = value["y"]
            z = value["z"]
        except KeyError as exc:
            raise ValueError(f"{what} must have x/y/z, missing "
                             f"{exc.args[0]}") from exc
        value = (x, y, z)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{what} must be a 3-element [x, y, z], got "
                         f"{value!r}")
    return tuple(_require_int(v, f"{what}[{i}]", -10 ** 6, 10 ** 6)
                 for i, v in enumerate(value))


def _rect(value: Any, what: str = "rect") -> dict[str, int]:
    """Validate a buildings.lua-style rect {x1,y1,x2,y2,z}."""
    m = _require_mapping(value, what)
    for key in ("x1", "y1", "x2", "y2", "z"):
        if key not in m:
            raise ValueError(f"{what} must have {key}, got {m!r}")
        _require_int(m[key], f"{what}.{key}", -10 ** 6, 10 ** 6)
    if m["x1"] > m["x2"] or m["y1"] > m["y2"]:
        raise ValueError(f"{what} must have x1<=x2 and y1<=y2, got "
                         f"{m!r}")
    return {"x1": m["x1"], "y1": m["y1"], "x2": m["x2"],
            "y2": m["y2"], "z": m["z"]}


def _tile_in_rect(x: int, y: int, z: int, rect: dict[str, int]) -> bool:
    return (rect["x1"] <= x <= rect["x2"]
            and rect["y1"] <= y <= rect["y2"] and z == rect["z"])


def _tile_in_rects(x: int, y: int, z: int,
                   rects: list[dict[str, int]]) -> Optional[dict[str, int]]:
    for rect in rects:
        if _tile_in_rect(x, y, z, rect):
            return rect
    return None


#: Rect-index cell size (tiles) and the most cells one rect may
#: occupy before it is checked on every query instead (a
#: map-spanning rect bucketed into thousands of cells would
#: cost more to index than to scan).
_RECT_CELL = 16
_RECT_MAX_CELLS = 64


class _RectIndex:
    """Exact spatial index over rects (flood-probe-latency).

    The detector used to test every water tile against every
    building / normal-water rect — O(tiles x rects), seconds
    per tick on a fort whose bbox holds a river (live flood
    probe_ms 21763). This buckets rects by the 16x16 cells
    (per z) they overlap; a query tests only its cell's rects
    plus any oversized rects. Membership answers are identical
    to the linear scan — same rects, same _tile_in_rect test —
    only the candidate set shrinks. ``hits`` returns the
    indices (into the original list) of every containing rect,
    for _at_risk's per-building flooded-tile counts.
    """

    def __init__(self, rects: list[dict[str, int]]) -> None:
        self._rects = rects
        self._cells: dict[tuple[int, int, int],
                          list[int]] = {}
        self._big: list[int] = []
        for i, rect in enumerate(rects):
            cx1, cx2 = rect["x1"] // _RECT_CELL, \
                rect["x2"] // _RECT_CELL
            cy1, cy2 = rect["y1"] // _RECT_CELL, \
                rect["y2"] // _RECT_CELL
            if (cx2 - cx1 + 1) * (cy2 - cy1 + 1) \
                    > _RECT_MAX_CELLS:
                self._big.append(i)
                continue
            for cx in range(cx1, cx2 + 1):
                for cy in range(cy1, cy2 + 1):
                    self._cells.setdefault(
                        (cx, cy, rect["z"]), []).append(i)

    def hits(self, x: int, y: int, z: int) -> list[int]:
        out = []
        for i in self._cells.get(
                (x // _RECT_CELL, y // _RECT_CELL, z), ()):
            if _tile_in_rect(x, y, z, self._rects[i]):
                out.append(i)
        for i in self._big:
            if _tile_in_rect(x, y, z, self._rects[i]):
                out.append(i)
        return out

    def contains(self, x: int, y: int, z: int) -> bool:
        for i in self._cells.get(
                (x // _RECT_CELL, y // _RECT_CELL, z), ()):
            if _tile_in_rect(x, y, z, self._rects[i]):
                return True
        for i in self._big:
            if _tile_in_rect(x, y, z, self._rects[i]):
                return True
        return False


def _water_tile(value: Any, what: str = "water tile") -> dict[str, Any]:
    """Validate one water tile {x, y, z, depth, liquid}."""
    # Fast path (flood-probe-latency): the scan emits tens of
    # thousands of exact-shape tiles and detect revalidates
    # every one per tick. An exact-shape tile (plain ints in
    # range — type() is int excludes bool — depth in range,
    # known liquid) is accepted directly; ANYTHING else falls
    # through to the full validation below, so malformed input
    # raises exactly the errors it always did.
    if type(value) is dict:
        x = value.get("x")
        y = value.get("y")
        z = value.get("z")
        depth = value.get("depth")
        liquid = value.get("liquid", "water")
        if (type(x) is int and type(y) is int
                and type(z) is int and type(depth) is int
                and -10 ** 6 <= x <= 10 ** 6
                and -10 ** 6 <= y <= 10 ** 6
                and -10 ** 6 <= z <= 10 ** 6
                and 0 <= depth <= FLOW_MAX
                and liquid in LIQUIDS):
            return {"x": x, "y": y, "z": z, "depth": depth,
                    "liquid": liquid}
    m = _require_mapping(value, what)
    x, y, z = _pos3((m.get("x"), m.get("y"), m.get("z")), what)
    if "depth" not in m:
        raise ValueError(f"{what} must have depth, got {m!r}")
    depth = _require_int(m["depth"], f"{what}.depth", 0, FLOW_MAX)
    liquid = m.get("liquid", "water")
    if liquid not in LIQUIDS:
        raise ValueError(f"{what}.liquid must be one of {LIQUIDS}, "
                         f"got {liquid!r}")
    return {"x": x, "y": y, "z": z, "depth": depth, "liquid": liquid}


def _chebyshev3(a: tuple[int, int, int],
                b: tuple[int, int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _manhattan2(a: tuple[int, int], b: tuple[int, int]) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _block_index(x: int, y: int, z: int,
                 xb: int, yb: int) -> int:
    """Spatial block index for a tile (same formula as
    ``spatial._block_index``: ``(bz * yb + by) * xb + bx``)."""
    return (z * yb + y // 16) * xb + x // 16


def _lived_blocks_arg(lived_blocks: Any,
                      map_blocks: Any
                      ) -> tuple[Optional[set[int]],
                                 Optional[tuple[int, int]]]:
    """Validate the optional lived-region input for detect_flood.

    Returns ``(set_of_block_indices, (x_blocks, y_blocks))``,
    or ``(None, None)`` when no lived blocks were supplied (the
    connectivity clause is then unavailable and the lived test
    runs on building rects + citizens alone). ``lived_blocks``
    without ``map_blocks`` is a caller bug and raises — a block
    index is meaningless without the map's block dimensions.
    Malformed input raises ValueError, never silently skips.
    """
    if lived_blocks is None:
        return None, None
    if map_blocks is None:
        raise ValueError(
            "lived_blocks needs map_blocks (x_blocks, y_blocks) "
            "to map tiles to blocks")
    if not isinstance(map_blocks, (list, tuple)) \
            or len(map_blocks) != 2:
        raise ValueError(
            f"map_blocks must be a 2-element [x_blocks, y_blocks], "
            f"got {map_blocks!r}")
    xb = _require_int(map_blocks[0], "map_blocks[0]", 1)
    yb = _require_int(map_blocks[1], "map_blocks[1]", 1)
    if not isinstance(lived_blocks, (list, tuple, set, frozenset)):
        raise ValueError(
            f"lived_blocks must be a list, tuple or set of block "
            f"indices, got {type(lived_blocks).__name__}")
    blocks = set()
    for b in lived_blocks:
        if isinstance(b, bool) or not isinstance(b, int) or b < 0:
            raise ValueError(
                f"lived_blocks entries must be non-negative ints, "
                f"got {b!r}")
        blocks.add(b)
    return blocks, (xb, yb)


# ---------------------------------------------------------------------------
# Scan parsing
# ---------------------------------------------------------------------------

def parse_fort_water_scan(raw: Any) -> list[dict[str, Any]]:
    """Parse the ``FORT_WATER_SCAN_LUA`` output into water tiles.

    Returns a list of ``{"x", "y", "z", "depth", "liquid"}`` dicts
    (an empty list is a valid result — no water in the bbox).
    Malformed input raises ValueError. A scan that reports
    ``ok: False`` raises ValueError with the Lua error — a failed
    scan is a collect error, never a silent empty list.
    """
    m = _require_mapping(raw, "fort water scan")
    if not m.get("ok", False):
        raise ValueError("fort water scan failed: "
                         f"{m.get('error', 'unknown error')!r}")
    water = _require_mapping(m.get("water"), "fort water scan water")
    tiles = _require_list(water.get("tiles"), "fort water scan tiles")
    return [_water_tile(t, "fort water scan tile") for t in tiles]


def parse_flood_connectivity(raw: Any) -> dict[str, Any]:
    """Parse the ``FLOOD_CONNECTIVITY_LUA`` output into a verdict.

    Returns ``{"connected": bool|None, "reached":
    "building"|"citizen"|None, "visited": int, "capped": bool}``
    (``connected`` None means the fill hit its budget — unknown,
    never a guess). Malformed input raises ValueError. A probe
    that reports ``ok: False`` raises ValueError with the Lua
    error — a failed probe is a collect error, never a silent
    "not connected" (which would wrongly isolate a flood).
    """
    m = _require_mapping(raw, "flood connectivity probe")
    if not m.get("ok", False):
        raise ValueError("flood connectivity probe failed: "
                         f"{m.get('error', 'unknown error')!r}")
    conn = _require_mapping(m.get("connectivity"),
                            "flood connectivity result")
    connected = conn.get("connected")
    if connected is not None and not isinstance(connected, bool):
        raise ValueError(
            "flood connectivity connected must be a bool or null, "
            f"got {connected!r}")
    reached = conn.get("reached")
    if reached is not None and reached not in ("building",
                                               "citizen"):
        raise ValueError(
            "flood connectivity reached must be 'building', "
            f"'citizen' or null, got {reached!r}")
    if "visited" not in conn:
        raise ValueError(
            "flood connectivity result must have visited, got "
            f"{conn!r}")
    visited = _require_int(conn["visited"],
                           "flood connectivity visited", 0)
    capped = conn.get("capped")
    if not isinstance(capped, bool):
        raise ValueError(
            "flood connectivity capped must be a bool, got "
            f"{capped!r}")
    return {"connected": connected, "reached": reached,
            "visited": visited, "capped": capped}


def _resolve_connectivity(resolver: Any,
                          cluster: dict[str, Any]
                          ) -> Optional[bool]:
    """Ask the connectivity resolver for one cluster's verdict.

    Returns True (tile-connected to a lived room), False (the
    fill exhausted without reaching one), or None (unknown).
    A resolver that raises is unknown, never isolated — a probe
    failure must not downgrade a flood. A resolver that returns
    anything other than True / False / None is a programming
    error and raises ValueError loudly.
    """
    try:
        verdict = resolver(cluster)
    except Exception:  # noqa: BLE001 - probe failure is unknown
        return None
    if verdict is None or isinstance(verdict, bool):
        return verdict
    raise ValueError(
        "connectivity resolver must return True, False or None, "
        f"got {verdict!r}")


# ---------------------------------------------------------------------------
# Clustering (connected water = one flood)
# ---------------------------------------------------------------------------

def _neighbours6(pos: tuple[int, int, int]):
    x, y, z = pos
    yield (x + 1, y, z)
    yield (x - 1, y, z)
    yield (x, y + 1, z)
    yield (x, y - 1, z)
    yield (x, y, z + 1)
    yield (x, y, z - 1)


def _tile_stats(tiles: list[dict[str, Any]]) -> dict[str, Any]:
    """Cluster summary fields in one pass (was ~10 min/max/sum
    generator passes over the member list). Values identical:
    same min/max, same floor-divided centroid. Non-empty input
    only — both callers guarantee it."""
    x1 = x2 = tiles[0]["x"]
    y1 = y2 = tiles[0]["y"]
    z1 = z2 = tiles[0]["z"]
    sx = sy = sz = 0
    max_depth = 0
    for t in tiles:
        x, y, z = t["x"], t["y"], t["z"]
        if x < x1:
            x1 = x
        if x > x2:
            x2 = x
        if y < y1:
            y1 = y
        if y > y2:
            y2 = y
        if z < z1:
            z1 = z
        if z > z2:
            z2 = z
        sx += x
        sy += y
        sz += z
        if t["depth"] > max_depth:
            max_depth = t["depth"]
    n = len(tiles)
    return {"tile_count": n, "max_depth": max_depth,
            "min_z": z1, "max_z": z2,
            "bbox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                     "z1": z1, "z2": z2},
            "centroid": (sx // n, sy // n, sz // n)}


def cluster_water_tiles(tiles: Any) -> list[dict[str, Any]]:
    """Group water tiles into 6-neighbour connected clusters.

    Each cluster is one body of water: ``{"id", "liquid",
    "tiles", "tile_count", "max_depth", "min_z", "max_z",
    "bbox", "centroid"}``. Tiles of different liquids never
    cluster together (water and magma are separate bodies even
    when adjacent). Depth-0 tiles (``flow_size`` 0) are not water
    and are dropped — they carry no liquid.
    """
    raw = _require_list(tiles, "water tiles")
    by_pos: dict[tuple[int, int, int], dict[str, Any]] = {}
    for t in raw:
        tile = _water_tile(t, "water tile")
        if tile["depth"] == 0:
            continue
        pos = (tile["x"], tile["y"], tile["z"])
        if pos in by_pos and by_pos[pos]["liquid"] != tile["liquid"]:
            raise ValueError(f"conflicting liquids at {pos}: "
                             f"{by_pos[pos]['liquid']} vs "
                             f"{tile['liquid']}")
        by_pos[pos] = tile
    clusters: list[dict[str, Any]] = []
    seen: set[tuple[int, int, int]] = set()
    for start in sorted(by_pos):
        if start in seen:
            continue
        liquid = by_pos[start]["liquid"]
        stack = [start]
        seen.add(start)
        members: list[dict[str, Any]] = []
        while stack:
            pos = stack.pop()
            members.append(by_pos[pos])
            for nb in _neighbours6(pos):
                if (nb in by_pos and nb not in seen
                        and by_pos[nb]["liquid"] == liquid):
                    seen.add(nb)
                    stack.append(nb)
        clusters.append({
            "id": len(clusters),
            "liquid": liquid,
            "tiles": sorted(members,
                            key=lambda t: (t["z"], t["y"], t["x"])),
            **_tile_stats(members),
        })
    return clusters


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def _at_risk(state: Optional[dict[str, Any]],
             clusters: list[dict[str, Any]]
             ) -> dict[str, Any]:
    """Who and what is in, or next to, the flooded tiles.

    Returns ``{"dwarves": [...], "workshops": [...],
    "stockpiles": [...]}`` where each dwarf entry is
    ``{"id", "name", "pos", "depth", "status"}`` (``status`` is
    ``"in_flood"`` or ``"adjacent"``) and each building entry is
    ``{"id", "type", "pos", "flooded_tiles"}``. Counts are
    ``None`` when no state was supplied — never 0.
    """
    if state is None:
        return {"dwarves": None, "workshops": None,
                "stockpiles": None}
    _require_mapping(state, "state")
    flooded: dict[tuple[int, int, int], int] = {}
    for cluster in clusters:
        for tile in cluster["tiles"]:
            flooded[(tile["x"], tile["y"], tile["z"])] = tile["depth"]
    dwarves: list[dict[str, Any]] = []
    units = state.get("units") or {}
    citizens = units.get("citizens") or []
    if not isinstance(citizens, list):
        raise ValueError("state.units.citizens must be a list")
    for citizen in citizens:
        _require_mapping(citizen, "citizen")
        pos = _pos3(citizen.get("pos"), "citizen.pos")
        if pos in flooded:
            dwarves.append({
                "id": citizen.get("id"),
                "name": citizen.get("name"),
                "pos": list(pos),
                "depth": flooded[pos],
                "status": "in_flood",
            })
            continue
        # Adjacent: one tile away (Chebyshev), same z. A dwarf
        # one tile from the water is at risk when it spreads.
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                if (pos[0] + dx, pos[1] + dy, pos[2]) in flooded:
                    dwarves.append({
                        "id": citizen.get("id"),
                        "name": citizen.get("name"),
                        "pos": list(pos),
                        "depth": flooded[(pos[0] + dx, pos[1] + dy,
                                          pos[2])],
                        "status": "adjacent",
                    })
                    break
            else:
                continue
            break
    workshops: list[dict[str, Any]] = []
    stockpiles: list[dict[str, Any]] = []
    buildings = state.get("buildings") or {}
    blist = buildings.get("list") or []
    if not isinstance(blist, list):
        raise ValueError("state.buildings.list must be a list")
    # Validate every rect first, in list order (same errors as
    # the old per-building loop), then count flooded tiles per
    # building in ONE pass over the flooded set through the
    # rect index — the old shape was buildings x flooded tiles.
    placed: list[tuple[dict[str, Any], dict[str, int]]] = []
    for building in blist:
        _require_mapping(building, "building")
        if not all(k in building
                   for k in ("x1", "y1", "x2", "y2", "z")):
            # A building without a rect cannot be placed against
            # the flood; skip it, do not guess its position.
            continue
        rect = _rect({k: building[k] for k in
                      ("x1", "y1", "x2", "y2", "z")},
                     "building rect")
        placed.append((building, rect))
    counts = [0] * len(placed)
    if placed and flooded:
        index = _RectIndex([rect for _b, rect in placed])
        for (x, y, z) in flooded:
            for i in index.hits(x, y, z):
                counts[i] += 1
    for (building, rect), hit in zip(placed, counts):
        if hit == 0:
            continue
        entry = {"id": building.get("id"),
                 "type": building.get("type"),
                 "pos": list(building.get("center") or
                             (rect["x1"], rect["y1"], rect["z"])),
                 "flooded_tiles": hit}
        if building.get("type") == "Stockpile":
            stockpiles.append(entry)
        else:
            workshops.append(entry)
    return {"dwarves": dwarves, "workshops": workshops,
            "stockpiles": stockpiles}


def _severity(clusters: list[dict[str, Any]],
              at_risk: dict[str, Any],
              rising: bool) -> str:
    """Severity tier from the clusters and the at-risk assessment."""
    if not clusters:
        return "none"
    dwarves = at_risk.get("dwarves") or []
    for cluster in clusters:
        if cluster["liquid"] == "magma":
            return "critical"
    for dwarf in dwarves:
        if dwarf.get("status") == "in_flood" \
                and dwarf.get("depth", 0) >= DROWNING_DEPTH:
            return "critical"
    for cluster in clusters:
        if cluster["max_depth"] >= DROWNING_DEPTH:
            if rising and cluster["tile_count"] >= FAST_RISE_TILES:
                return "critical"
            return "danger"
    if dwarves:
        return "danger"
    if rising:
        return "danger"
    return "watch"


def detect_flood(water_tiles: Any, *,
                 fort_areas: Any,
                 normal_water: Any = None,
                 state: Any = None,
                 tick: Any = None,
                 rising: bool = False,
                 lived_blocks: Any = None,
                 map_blocks: Any = None,
                 connectivity: Any = None) -> dict[str, Any]:
    """Detect a flood: scanned water that touches a lived room.

    ``water_tiles`` is the scan output (see ``parse_fort_water_scan``);
    ``fort_areas`` is the list of lived/worked rects (required —
    without them the scan has no bbox and a flood cannot be told
    from normal water, so the call refuses instead of guessing).
    The scan is already bounded to the bbox those rects union
    to, so every scanned cluster is a candidate: the detector
    does NOT re-filter clusters by rect — the lived test below
    is the only classifier. ``normal_water`` is the list of
    legitimate-water rects (well / brook / reservoir / cistern),
    each optionally labelled with ``"kind"``. ``state`` is the
    observe state (optional; without it at-risk counts are None).
    ``tick`` is recorded on the result when given. ``rising`` is
    the daemon's rise signal from ``diff_scans`` (whether the
    cluster grew since the last scan) — it lifts a shallow flood
    from ``watch`` to ``danger``. ``lived_blocks`` is the optional
    list of spatial block indices of the lived regions (non-surface
    areas holding buildings or citizens, from
    ``spatial.derive_areas``); ``map_blocks`` is its ``(x_blocks,
    y_blocks)`` — a cluster tile in a lived block is a CANDIDATE
    for the connectivity clause, not proof of it (the S2 pocket
    sits in lived block 9448 while sealed off by WALL).
    ``lived_blocks`` without ``map_blocks`` raises ValueError.
    ``connectivity`` is the optional tile-level verdict for that
    candidate: a callable taking a candidate cluster (the
    ``cluster_water_tiles`` shape, tiles already filtered of
    normal water) and returning True (tile-connected to a lived
    room), False (the fill exhausted without reaching one), or
    None (unknown — the fill hit its budget or the probe failed).
    It is consulted ONLY for a cluster whose lived verdict rests
    on the lived-block clause alone (no building touch, no
    citizen near). No resolver, a resolver that raises, or a
    None verdict all keep the cluster a flood — only an explicit
    False isolates it. A resolver returning anything else raises
    ValueError.

    A cluster counts as a flood only when it touches a lived
    room (the lived-room test in the module docstring): a tile
    inside a building rect, a tile a citizen stands in or next
    to, or a tile in a lived block whose tile-level fill reaches
    a lived room. A cluster that touches none of those is
    ISOLATED: it lands in ``isolated_clusters`` (same shape as
    ``clusters``) and is named in the summary, but it is not a
    flood — ``flood`` is False, severity is ``"none"``, no event
    fires, no response is planned. When no lived evidence is
    supplied at all (no ``state``, no ``lived_blocks``) the
    test cannot run: the cluster is reported as a flood and
    ``lived_evidence`` is False, so the caller can see the test
    did not run.

    Returns ``{"ok": True, "flood": bool, "severity": ...,
    "clusters": [...], "isolated_clusters": [...],
    "lived_evidence": bool, "at_risk": {...}, "summary": str,
    "tick": ...}``. ``clusters`` holds only the lived clusters
    (a scanned cluster that touches no lived room is isolated,
    not a flood — its tiles are in ``isolated_clusters``). Returns
    ``{"ok": False, "error": ..., "fix": ...}`` when the call
    cannot be made honestly (no fort areas, or malformed input
    that fails validation first).
    """
    tiles = _require_list(water_tiles, "water tiles")
    areas = [_rect(a, "fort area") for a in
             _require_list(fort_areas, "fort areas")]
    if not areas:
        return {"ok": False, "flood": False, "severity": "none",
                "clusters": [], "at_risk": {"dwarves": None,
                                            "workshops": None,
                                            "stockpiles": None},
                "summary": "no fort areas supplied — cannot tell "
                           "a flood from normal water",
                "error": "fort_areas is empty",
                "fix": "derive fort-area rects from the buildings "
                       "list + zones and pass them in"}
    normal = [_rect(n, "normal-water rect") for n in
              _require_list(normal_water if normal_water is not None
                            else [], "normal water")]
    if tick is not None:
        tick = _require_int(tick, "tick", 0)
    if not isinstance(rising, bool):
        raise ValueError(f"rising must be a bool, got {rising!r}")
    all_clusters = cluster_water_tiles(tiles)
    candidates: list[dict[str, Any]] = []
    normal_tiles = 0
    # No rect filter here: the scan is already bounded to the
    # bbox the fort areas union to, so every scanned cluster is
    # a candidate and the lived test below is the only
    # classifier. (The old rect filter dropped any cluster
    # outside every rect — which, on a fort whose only
    # area-bbox rects are surface-labelled away, made the
    # isolated branch unreachable: a pocket outside a building
    # rect was silently dropped instead of classified.)
    normal_index = _RectIndex(normal) if normal else None
    for cluster in all_clusters:
        kept = []
        for t in cluster["tiles"]:
            if normal_index is not None and normal_index.contains(
                    t["x"], t["y"], t["z"]):
                normal_tiles += 1
            else:
                kept.append(t)
        if not kept:
            continue
        candidates.append({
            "id": cluster["id"],
            "liquid": cluster["liquid"],
            "tiles": kept,
            **_tile_stats(kept),
        })
    # The lived-room test (see the module docstring): a cluster
    # is a flood only when it touches a lived room — a building
    # rect, a citizen in or next to the water, or a lived spatial
    # block whose tile-level fill reaches a lived room. Block
    # membership alone is not connectivity (S2 2026-12-04: the
    # sealed pocket sits in lived block 9448), so the block
    # clause is gated on the connectivity verdict — and only an
    # explicit False isolates the cluster. Without any lived
    # evidence (no state, no lived_blocks) the test cannot run:
    # the cluster stays a flood, and the result says the
    # evidence was missing.
    lived_set, dims = _lived_blocks_arg(lived_blocks, map_blocks)
    if connectivity is not None and not callable(connectivity):
        raise ValueError(
            f"connectivity must be a callable or None, got "
            f"{type(connectivity).__name__}")
    building_rects: list[dict[str, int]] = []
    citizen_pos: list[tuple[int, int, int]] = []
    if state is not None:
        _require_mapping(state, "state")
        blist = (state.get("buildings") or {}).get("list") or []
        if not isinstance(blist, list):
            raise ValueError("state.buildings.list must be a list")
        for building in blist:
            _require_mapping(building, "building")
            if not all(k in building
                       for k in ("x1", "y1", "x2", "y2", "z")):
                # A building without a rect cannot be placed
                # against the flood; skip it, do not guess.
                continue
            building_rects.append(_rect(
                {k: building[k] for k in
                 ("x1", "y1", "x2", "y2", "z")}, "building rect"))
        citizens = (state.get("units") or {}).get("citizens") or []
        if not isinstance(citizens, list):
            raise ValueError("state.units.citizens must be a list")
        for citizen in citizens:
            _require_mapping(citizen, "citizen")
            citizen_pos.append(
                _pos3(citizen.get("pos"), "citizen.pos"))
    lived_evidence = state is not None or lived_set is not None

    # Indexed anchors (flood-probe-latency): building rects by
    # cell, citizens as their 3x3 same-z neighbourhood tile set
    # — the exact Chebyshev-1 rule, O(1) per tile instead of
    # O(rects + citizens) per tile.
    building_index = _RectIndex(building_rects) \
        if building_rects else None
    citizen_near: set[tuple[int, int, int]] = set()
    for (cx, cy, cz) in citizen_pos:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                citizen_near.add((cx + dx, cy + dy, cz))

    def _cluster_is_lived(cluster: dict[str, Any]
                          ) -> Optional[bool]:
        if not lived_evidence:
            return None
        # The connectivity verdict is per cluster, asked at most
        # once — only when a tile lands in a lived block without
        # a building or citizen anchor having fired first.
        block_verdict: list[Optional[bool]] = []
        for t in cluster["tiles"]:
            if building_index is not None \
                    and building_index.contains(
                        t["x"], t["y"], t["z"]):
                return True
            if (t["x"], t["y"], t["z"]) in citizen_near:
                return True
            if lived_set is not None and dims is not None \
                    and _block_index(t["x"], t["y"], t["z"],
                                     dims[0], dims[1]) in lived_set:
                if connectivity is None:
                    # No verdict available: keep the old
                    # fail-safe — block membership counts.
                    return True
                if not block_verdict:
                    block_verdict.append(
                        _resolve_connectivity(connectivity,
                                              cluster))
                if block_verdict[0] is not False:
                    # True, or None (unknown — probe failed or
                    # capped): fail-safe, the cluster is a flood.
                    return True
                # False: this tile is sealed off — but a later
                # tile may still touch a building or a citizen,
                # so keep checking instead of returning False.
                continue
        return False

    lived_clusters: list[dict[str, Any]] = []
    isolated_clusters: list[dict[str, Any]] = []
    for cluster in candidates:
        if _cluster_is_lived(cluster) is False:
            isolated_clusters.append(cluster)
        else:
            lived_clusters.append(cluster)
    # Re-number cluster ids in detection order (0..n-1), one
    # numbering per list.
    for i, cluster in enumerate(lived_clusters):
        cluster["id"] = i
    for i, cluster in enumerate(isolated_clusters):
        cluster["id"] = i
    at_risk = _at_risk(state, lived_clusters)
    severity = _severity(lived_clusters, at_risk, rising=rising)
    if lived_clusters:
        parts = []
        for cluster in lived_clusters:
            parts.append(
                f"{cluster['liquid']} cluster {cluster['id']}: "
                f"{cluster['tile_count']} tiles, max depth "
                f"{cluster['max_depth']}, at "
                f"({cluster['centroid'][0]}, {cluster['centroid'][1]}, "
                f"z{cluster['centroid'][2]})")
        summary = "; ".join(parts)
        dwarves = at_risk.get("dwarves")
        if dwarves:
            in_flood = [d for d in dwarves
                        if d["status"] == "in_flood"]
            summary += (f"; {len(in_flood)} dwarves in the water, "
                        f"{len(dwarves) - len(in_flood)} adjacent")
        workshops = at_risk.get("workshops") or []
        stockpiles = at_risk.get("stockpiles") or []
        if workshops:
            summary += f"; {len(workshops)} workshops flooded"
        if stockpiles:
            summary += f"; {len(stockpiles)} stockpiles flooded"
    elif isolated_clusters:
        parts = []
        for cluster in isolated_clusters:
            parts.append(
                f"isolated water pocket: "
                f"{cluster['tile_count']} tiles, max depth "
                f"{cluster['max_depth']}, at "
                f"({cluster['centroid'][0]}, {cluster['centroid'][1]}, "
                f"z{cluster['centroid'][2]}) — no lived room touched")
        summary = "No flood: " + "; ".join(parts)
    else:
        # No lived clusters and no isolated ones: no scanned
        # water at all (or only normal water).
        summary = "No flood: no water in the scanned fort volume"
        if normal_tiles:
            summary += (f" ({normal_tiles} in normal water "
                        "(well / brook / reservoir))")
    result: dict[str, Any] = {
        "ok": True,
        "flood": bool(lived_clusters),
        "severity": severity,
        "clusters": lived_clusters,
        "isolated_clusters": isolated_clusters,
        "lived_evidence": lived_evidence,
        "at_risk": at_risk,
        "normal_water_tiles": normal_tiles,
        "fort_areas": areas,
        "summary": summary,
    }
    if tick is not None:
        result["tick"] = tick
    return result


# ---------------------------------------------------------------------------
# Rise rate (two scans)
# ---------------------------------------------------------------------------

def diff_scans(before: Any, after: Any, *,
               ticks: Any = None) -> dict[str, Any]:
    """Compare two water-tile scans and report the rise rate.

    ``before`` / ``after`` are water-tile lists (same shape as
    ``detect_flood`` takes). Returns ``{"new_tiles",
    "gone_tiles", "max_depth_delta", "rising", "tiles_per_tick"}``
    (``tiles_per_tick`` is None when no tick span is given or the
    span is 0 — a rate without a span is not a rate). "Rising" is
    new tiles appearing or max depth increasing. Depth is compared
    per tile position; a tile present in both scans with a higher
    depth counts once in ``max_depth_delta``.
    """
    before_tiles = _require_list(before, "before scan")
    after_tiles = _require_list(after, "after scan")
    span = None
    if ticks is not None:
        span = _require_int(ticks, "ticks", 0)
    before_map: dict[tuple[int, int, int], dict[str, Any]] = {}
    for t in before_tiles:
        tile = _water_tile(t, "before water tile")
        before_map[(tile["x"], tile["y"], tile["z"])] = tile
    after_map: dict[tuple[int, int, int], dict[str, Any]] = {}
    for t in after_tiles:
        tile = _water_tile(t, "after water tile")
        after_map[(tile["x"], tile["y"], tile["z"])] = tile
    new_tiles = [t for pos, t in after_map.items()
                 if pos not in before_map]
    gone_tiles = [t for pos, t in before_map.items()
                  if pos not in after_map]
    depth_delta = 0
    for pos, tile in after_map.items():
        if pos in before_map:
            depth_delta = max(depth_delta,
                              tile["depth"]
                              - before_map[pos]["depth"])
    rising = bool(new_tiles) or depth_delta > 0
    rate = None
    if span:
        rate = len(new_tiles) / span
    return {"new_tiles": len(new_tiles),
            "gone_tiles": len(gone_tiles),
            "max_depth_delta": depth_delta,
            "rising": rising,
            "tiles_per_tick": rate}


# ---------------------------------------------------------------------------
# Source identification
# ---------------------------------------------------------------------------

def identify_source(cluster: Any, *,
                    survey_water: Any = None,
                    aquifer_tiles: Any = None,
                    map_size: Any = None) -> dict[str, Any]:
    """Name where a flood cluster's water is coming from.

    The source is reported as entry candidates, never a single
    guessed source: ``{"source": "known"|"unknown", "candidates":
    [...]}`` where each candidate is ``{"kind", "pos", "reason"}``.
    Kinds, in the order they are checked: ``"map_edge"`` (a cluster
    tile on the map edge — water flowing in from outside),
    ``"survey_water"`` (a cluster tile adjacent to a known outside
    water body from the survey), ``"aquifer"`` (a cluster tile
    adjacent to an aquifer tile — a breached aquifer layer),
    ``"lowest_entry"`` (fallback: the cluster's lowest-z tile —
    water enters at the lowest point it can reach). When no
    candidate can be named, ``source`` is ``"unknown"`` and the
    candidates list holds the lowest tile with the reason
    "no entry point identified — inspect the cluster edge".
    """
    cluster = _require_mapping(cluster, "cluster")
    tiles = [_water_tile(t, "cluster tile")
             for t in _require_list(cluster.get("tiles"),
                                    "cluster.tiles")]
    if not tiles:
        return {"source": "unknown", "candidates": [],
                "reason": "cluster has no tiles"}
    candidates: list[dict[str, Any]] = []
    if map_size is not None:
        size = _pos3(map_size, "map_size")
        for tile in tiles:
            if tile["x"] in (0, size[0] - 1) \
                    or tile["y"] in (0, size[1] - 1):
                candidates.append({
                    "kind": "map_edge",
                    "pos": [tile["x"], tile["y"], tile["z"]],
                    "reason": "cluster tile on the map edge — water "
                              "flowing in from outside the map",
                })
                break
    if survey_water is not None:
        outside = [_water_tile(t, "survey water tile")
                   for t in _require_list(survey_water,
                                          "survey_water")]
        outside_pos = {(t["x"], t["y"], t["z"]) for t in outside}
        for tile in tiles:
            pos = (tile["x"], tile["y"], tile["z"])
            hit = next((nb for nb in _neighbours6(pos)
                        if nb in outside_pos), None)
            if hit is not None:
                candidates.append({
                    "kind": "survey_water",
                    "pos": [tile["x"], tile["y"], tile["z"]],
                    "reason": "cluster tile adjacent to known "
                              f"outside water at {list(hit)}",
                })
                break
    if aquifer_tiles is not None:
        aq = {_pos3(t, "aquifer tile") for t in
              _require_list(aquifer_tiles, "aquifer_tiles")}
        for tile in tiles:
            pos = (tile["x"], tile["y"], tile["z"])
            hit = next((nb for nb in _neighbours6(pos)
                        if nb in aq), None)
            if hit is not None:
                candidates.append({
                    "kind": "aquifer",
                    "pos": [tile["x"], tile["y"], tile["z"]],
                    "reason": "cluster tile adjacent to aquifer "
                              f"rock at {list(hit)} — breached "
                              "aquifer layer",
                })
                break
    if not candidates:
        lowest = min(tiles, key=lambda t: (t["z"], t["depth"]))
        candidates.append({
            "kind": "lowest_entry",
            "pos": [lowest["x"], lowest["y"], lowest["z"]],
            "reason": "no entry point identified — inspect the "
                      "cluster edge; lowest tile is the likeliest "
                      "entry",
        })
    known = any(c["kind"] in ("map_edge", "survey_water", "aquifer")
                for c in candidates)
    return {"source": "known" if known else "unknown",
            "candidates": candidates}


# ---------------------------------------------------------------------------
# Drain (the doc's tension: its own check, not check_dig_box)
# ---------------------------------------------------------------------------

#: A drain path that ends on a map-edge tile is refused by
#: ``drain_check`` (see below) — the game will not let a miner
#: dig it. The exact phrase is the gamelog's ("Inappropriate
#: dig square"); the harness cannot read the gamelog per tile,
#: so the refusal names the rule and the live proof instead.
EDGE_OUTLET_REASON = (
    "outlet is a map-edge tile — the game will not let a miner "
    "dig it (proven live 2026-12-04 on all four edges at "
    "reachable fort-level sites, Dig and stair: no Dig job is "
    "ever created at x=0, and at y=0, y=max-1 and x=max-1 the "
    "job is claimed then cancelled as 'Inappropriate dig "
    "square')")


def _is_map_edge(pos: tuple[int, int, int],
                 map_size: Optional[tuple[int, int, int]]) -> bool:
    """True when ``pos`` sits on the map border.

    x==0 / y==0 are edges on every map, so they need no size;
    the far edges need ``map_size`` (``(max_x, max_y, z)``) and
    are not tested when it is None. A tile with x==0 or y==0 is
    an edge tile by definition, never a false positive.
    """
    if pos[0] == 0 or pos[1] == 0:
        return True
    if map_size is None:
        return False
    return pos[0] == map_size[0] - 1 or pos[1] == map_size[1] - 1


def drain_check(path: Any, *, fort_areas: Any, outlets: Any,
                aquifer_tiles: Any = None,
                map_size: Any = None) -> dict[str, Any]:
    """The flood-drain safety check — NOT ``check_dig_box``.

    ``digging.py`` ``HAZARD_CLASSES`` refuses digs into/through
    water ("digging here floods the fort"). A deliberate drain
    channel toward water is exactly what that check refuses, so
    the drain has its own check: the channel must run AWAY from
    the fort, toward a safe outlet, and must not pass through
    aquifer rock. ``path`` is a list of [x, y, z] channel tiles
    (in dig order); ``outlets`` is the list of safe outlet tiles
    (map edge, cistern, dry lower ground); ``aquifer_tiles`` is
    the list of aquifer-rock tile positions when known.
    ``map_size`` is ``(max_x, max_y, z_levels)`` when known: a
    path ending on a map-edge tile is refused — the game will
    not let a miner dig it (see ``EDGE_OUTLET_REASON``) — so
    the drain must end one tile inside the edge, as a sump.
    Without ``map_size`` only the x==0 / y==0 edges can be
    tested; the far edges then pass unchecked, so callers that
    know the map size must pass it (the daemon always does).

    Returns ``{"ok": True}`` or ``{"ok": False, "reason": ...,
    "fix": ...}``. A failed drain is refused with the fix named,
    never dug anyway.
    """
    steps = [_pos3(p, "drain path tile") for p in
             _require_list(path, "drain path")]
    areas = [_rect(a, "fort area") for a in
             _require_list(fort_areas, "fort areas")]
    outlet_list = [_pos3(o, "outlet") for o in
                   _require_list(outlets, "outlets")]
    size: Optional[tuple[int, int, int]] = None
    if map_size is not None:
        size = _pos3(map_size, "map_size")
    if not steps:
        return {"ok": False,
                "reason": "drain path is empty",
                "fix": "propose a channel path from the flooded "
                       "area toward a safe outlet first"}
    if not outlet_list:
        return {"ok": False,
                "reason": "no safe outlet supplied",
                "fix": "name a safe outlet (map edge, cistern, dry "
                       "lower ground) before digging a drain"}
    if steps[-1] not in outlet_list:
        return {"ok": False,
                "reason": "drain path does not end at a safe outlet",
                "fix": "extend the channel to a named safe outlet "
                       "or pick a different outlet"}
    if _is_map_edge(steps[-1], size):
        return {"ok": False,
                "reason": f"{EDGE_OUTLET_REASON} — outlet "
                          f"{list(steps[-1])}",
                "fix": "truncate the drain to a sump one tile "
                       "inside the edge (the last diggable tile) "
                       "and plan it as a dry-ground outlet — the "
                       "sump holds water out of the rooms but "
                       "cannot empty off the map"}
    # The channel starts in the flooded area, so the start tile is
    # inside a fort area by definition. The rule is: once the path
    # leaves the rect the flood started in, it must never enter
    # any fort area again — water must run away from the fort,
    # not through another lived room.
    start_rect = _tile_in_rects(steps[0][0], steps[0][1], steps[0][2],
                                areas)
    for i, step in enumerate(steps[1:], start=1):
        hit = _tile_in_rects(step[0], step[1], step[2], areas)
        if hit is not None and hit is not start_rect:
            return {"ok": False,
                    "reason": f"drain path tile {i} {list(step)} "
                              "passes through a fort area after "
                              "leaving the flooded room",
                    "fix": "route the channel around the fort areas "
                           "— water must run away from the fort, "
                           "not through it"}
    # The outlet itself must stand clear of the fort, so the
    # drained water pools outside, not against a fort wall.
    outlet = steps[-1]
    for rect in areas:
        dx = max(rect["x1"] - outlet[0], 0,
                 outlet[0] - rect["x2"])
        dy = max(rect["y1"] - outlet[1], 0,
                 outlet[1] - rect["y2"])
        if max(dx, dy) < DRAIN_OUTLET_CLEARANCE:
            return {"ok": False,
                    "reason": f"outlet {list(outlet)} is less than "
                              f"{DRAIN_OUTLET_CLEARANCE} tiles from "
                              "a fort area — drained water would "
                              "pool against the fort",
                    "fix": "pick an outlet further from the fort "
                           "(map edge, cistern, dry lower ground)"}
    if aquifer_tiles is not None:
        aq = {_pos3(t, "aquifer tile") for t in
              _require_list(aquifer_tiles, "aquifer_tiles")}
        for i, step in enumerate(steps):
            if step in aq:
                return {"ok": False,
                        "reason": f"drain path tile {i} {list(step)} "
                                  "passes through aquifer rock",
                        "fix": "route the channel around the "
                               "aquifer layer — breaching it floods "
                               "the fort worse"}
    for i in range(1, len(steps)):
        if steps[i][2] > steps[i - 1][2]:
            return {"ok": False,
                    "reason": f"drain path rises at tile {i} "
                              f"{list(steps[i])} — water does not "
                              "flow uphill",
                    "fix": "re-route the channel so each step is "
                           "level or downhill toward the outlet"}
    return {"ok": True}


def plan_drain_channel(cluster: Any, *, outlets: Any,
                       fort_areas: Any,
                       aquifer_tiles: Any = None,
                       map_size: Any = None) -> dict[str, Any]:
    """Propose a drain channel from a flood cluster to an outlet.

    The channel starts at the cluster's lowest tile and runs as
    an L-shaped Manhattan path (x first, then y) toward the
    nearest outlet at the same or a lower z. The proposal is
    checked with ``drain_check`` before it is returned: a path
    that fails the check is returned as a refusal (``ok: False``)
    with the reason and fix, never as a diggable plan. The path
    executes as a Default (tunnel) dig per tile, not a Channel
    designation — proven live 2026-12-04 (R2-14 wiring): a Channel
    needs FLOOR tiles one level above the path, and a real path
    crosses non-FLOOR surface tiles (shrubs, saplings, pebbles,
    boulders), which would plug the drain. Returns ``{"ok":
    True, "path": [...], "outlet": [...], "tiles": n}`` or a
    refusal.

    Map-edge outlets are undiggable by game rule (see the module
    docstring — proven live 2026-12-04), so the plan NEVER ends
    on one: when the nearest outlet is a map-edge tile, the path
    is truncated to a sump — the last diggable tile one step
    inside the edge — and the plan says so (``"sump": True``,
    ``"intended_outlet"`` names the edge tile the drain aimed
    at). The sump end is the effective outlet (a dry-ground
    outlet, which ``drain_check`` validates as such). The sump
    holds water out of the rooms but cannot empty off the map;
    the response plan's drain step must say that, never claim
    the drain empties. ``map_size`` is ``(max_x, max_y,
    z_levels)`` when known (the daemon always passes it); without
    it only the x==0 / y==0 edges can be tested, so a far-edge
    outlet then truncates only when the size is known.
    """
    cluster = _require_mapping(cluster, "cluster")
    tiles = [_water_tile(t, "cluster tile")
             for t in _require_list(cluster.get("tiles"),
                                    "cluster.tiles")]
    if not tiles:
        return {"ok": False,
                "reason": "cluster has no tiles",
                "fix": "detect the flood cluster first"}
    outlet_list = [_pos3(o, "outlet") for o in
                   _require_list(outlets, "outlets")]
    if not outlet_list:
        return {"ok": False,
                "reason": "no safe outlet supplied",
                "fix": "name a safe outlet (map edge, cistern, dry "
                       "lower ground) before planning a drain"}
    size: Optional[tuple[int, int, int]] = None
    if map_size is not None:
        size = _pos3(map_size, "map_size")
    start_tile = min(tiles, key=lambda t: (t["z"], t["y"], t["x"]))
    start = (start_tile["x"], start_tile["y"], start_tile["z"])
    outlet = min(outlet_list,
                 key=lambda o: (_manhattan2((start[0], start[1]),
                                            (o[0], o[1]))
                                + (0 if o[2] <= start[2] else 1000)))
    if outlet[2] > start[2]:
        return {"ok": False,
                "reason": f"nearest outlet {list(outlet)} is above "
                          f"the flood at {list(start)} — water does "
                          "not flow uphill",
                "fix": "name a lower outlet (map edge, cistern, "
                       "dry lower ground)"}
    path: list[tuple[int, int, int]] = [start]
    cur = start
    while cur[0] != outlet[0]:
        step = 1 if outlet[0] > cur[0] else -1
        cur = (cur[0] + step, cur[1], cur[2])
        path.append(cur)
    while cur[1] != outlet[1]:
        step = 1 if outlet[1] > cur[1] else -1
        cur = (cur[0], cur[1] + step, cur[2])
        path.append(cur)
    # Descend to the outlet z at the outlet tile (a channel drops
    # one z per tile dug; the descent tiles are part of the path).
    while cur[2] > outlet[2]:
        cur = (cur[0], cur[1], cur[2] - 1)
        path.append(cur)
    # A map-edge outlet is undiggable by game rule: truncate the
    # path to a sump (drop every trailing edge tile) instead of
    # ending on a tile no miner can dig. The sump end becomes
    # the effective outlet. A path that is ALL edge tiles has no
    # diggable tile to end on, so it is refused, not truncated
    # to nothing.
    sump = False
    intended_outlet: Optional[list[int]] = None
    if _is_map_edge(outlet, size):
        intended_outlet = list(outlet)
        while path and _is_map_edge(path[-1], size):
            path.pop()
        if not path:
            return {"ok": False,
                    "reason": f"nearest outlet {list(outlet)} is a "
                              "map-edge tile and the flood sits on "
                              "the edge too — no diggable tile lies "
                              "between them",
                    "fix": "the drain cannot be dug: pick a "
                           "cistern or dry lower ground inside the "
                           "map as the outlet, or close the source "
                           "and let the water settle",
                    "path": []}
        sump = True
        outlet = path[-1]
    check = drain_check([list(p) for p in path],
                        fort_areas=fort_areas, outlets=[list(outlet)],
                        aquifer_tiles=aquifer_tiles,
                        map_size=map_size)
    if not check["ok"]:
        return {"ok": False, "reason": check["reason"],
                "fix": check["fix"],
                "path": [list(p) for p in path]}
    result: dict[str, Any] = {
        "ok": True, "path": [list(p) for p in path],
        "outlet": list(outlet), "tiles": len(path),
        "sump": sump}
    if sump:
        result["intended_outlet"] = intended_outlet
    return result


# ---------------------------------------------------------------------------
# Response (composed flood-response task, doc order)
# ---------------------------------------------------------------------------

def plan_response(detection: Any, *,
                  state: Any = None,
                  outlets: Any = None,
                  fort_areas: Any = None,
                  aquifer_tiles: Any = None,
                  survey_water: Any = None,
                  map_size: Any = None) -> dict[str, Any]:
    """Plan the flood response for one detection.

    Follows the doc's composed flood-response task, in the doc's
    order, as §0 recipe steps (``{"task", "action", "verify"}``):
    identify the source, wall it off or close the floodgate,
    drain it, rescue drowning dwarves. Each step carries
    ``"executable"`` (True only when a harness route exists
    today) and, when not executable, ``"decision_owed"`` with the
    reason — the step is proposed to the model, never
    auto-executed. A step that would seal the fort in, or send a
    dwarf into a flooded area, is decision-owed, never executed.

    For magma clusters the drain step is refused ("magma is not
    drained by channel — seal it off only") and the response is
    isolate + evacuate. When there is no flood, the plan is a
    single no-op step saying so.
    """
    det = _require_mapping(detection, "detection")
    if not det.get("ok", False):
        return {"ok": False,
                "reason": "detection did not succeed: "
                          f"{det.get('error', 'unknown error')}",
                "fix": det.get("fix", "re-run detect_flood")}
    clusters = det.get("clusters") or []
    if not clusters:
        return {"ok": True, "flood": False,
                "steps": [{"task": "no flood",
                           "action": {"kind": "none"},
                           "verify": "no water touching a lived room",
                           "executable": True}],
                "decisions_owed": [],
                "summary": "No flood — nothing to do."}
    steps: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    for cluster in clusters:
        source = identify_source(
            cluster, survey_water=survey_water,
            aquifer_tiles=aquifer_tiles, map_size=map_size)
        steps.append({
            "task": "identify the flood source",
            "action": {"kind": "inspect",
                       "cluster_id": cluster["id"],
                       "candidates": source["candidates"]},
            "verify": "source named, or recorded as unknown with "
                      "the cluster edge inspected",
            "executable": True,
        })
        # Isolate: close the floodgate, or wall off the source.
        # Neither is executable today: floodgates need a linked
        # lever (no DFHack link API — ADVANCED_MECHANICS §6) and
        # there is no wall-build action in the harness.
        gates = []
        if state is not None:
            buildings = (state.get("buildings") or {}).get("list") or []
            for building in buildings:
                if isinstance(building, dict) \
                        and building.get("type") in (
                            "Floodgate", "Hatch", "Grate"):
                    gates.append(building.get("id"))
        steps.append({
            "task": "close the floodgate or wall off the source",
            "action": {"kind": "isolate",
                       "cluster_id": cluster["id"],
                       "floodgate_ids": gates,
                       "source": source},
            "verify": "no new water tiles appear on the next scan",
            "executable": False,
            "decision_owed": {
                "reason": "operating a floodgate needs a linked "
                          "lever and there is no DFHack link-lever "
                          "API; and there is no wall-build action "
                          "in the harness",
                "options": ["close the floodgate by lever once a "
                            "link route exists",
                            "wall off the source once a wall-build "
                            "action exists",
                            "seal the fort entrance and wait the "
                            "flood out"],
            },
        })
        decisions.append({
            "step": "isolate",
            "cluster_id": cluster["id"],
            "reason": steps[-1]["decision_owed"]["reason"],
        })
        # Drain: water only. Magma is refused, not channelled.
        if cluster["liquid"] == "magma":
            steps.append({
                "task": "drain the flood",
                "action": {"kind": "refuse",
                           "cluster_id": cluster["id"],
                           "reason": "magma is not drained by "
                                     "channel — seal it off only"},
                "verify": "cluster contained, no spread on the "
                          "next scan",
                "executable": False,
                "decision_owed": {
                    "reason": "channeling magma risks the digger "
                              "and the channel; magma is sealed, "
                              "not drained",
                    "options": ["seal the area and let the magma "
                                "cool in place"],
                },
            })
            decisions.append({
                "step": "drain",
                "cluster_id": cluster["id"],
                "reason": "magma is not drained by channel",
            })
        elif outlets is not None:
            areas = fort_areas
            if areas is None:
                areas = det.get("fort_areas")
            if not areas:
                steps.append({
                    "task": "drain the flood",
                    "action": {"kind": "channel",
                               "cluster_id": cluster["id"]},
                    "verify": "water tiles decrease on the next "
                              "scan",
                    "executable": False,
                    "decision_owed": {
                        "reason": "no fort areas supplied — the "
                                  "drain check cannot tell whether "
                                  "the channel runs through the fort",
                        "fix": "pass the fort-area rects (they are "
                               "on the detection result) and plan "
                               "the channel from the cluster's "
                               "lowest tile",
                    },
                })
                decisions.append({
                    "step": "drain",
                    "cluster_id": cluster["id"],
                    "reason": "no fort areas supplied for the drain "
                              "check",
                })
            else:
                drain = plan_drain_channel(
                    cluster, outlets=outlets,
                    fort_areas=areas,
                    aquifer_tiles=aquifer_tiles,
                    map_size=map_size)
                if drain.get("ok"):
                    action: dict[str, Any] = {
                        "kind": "channel",
                        "cluster_id": cluster["id"],
                        "path": drain["path"],
                        "outlet": drain["outlet"]}
                    verify = ("water tiles decrease on the next "
                              "scan; no new water in fort areas")
                    if drain.get("sump"):
                        # The drain ends in a sump, not off the
                        # map: the edge outlet is undiggable by
                        # game rule (proven live 2026-12-04), so
                        # the step must say the drain holds water
                        # out of the rooms instead of emptying it.
                        action["sump"] = True
                        action["intended_outlet"] = drain.get(
                            "intended_outlet")
                        verify = ("water flows into the sump at the "
                                  "end of the channel; the sump holds "
                                  "water out of the rooms but cannot "
                                  "empty off the map — the map-edge "
                                  "outlet is undiggable by game rule, "
                                  "so the source must be closed for "
                                  "the rooms to dry")
                    steps.append({
                        "task": "drain the flood",
                        "action": action,
                        "verify": verify,
                        "executable": True,
                    })
                else:
                    steps.append({
                        "task": "drain the flood",
                        "action": {"kind": "refuse",
                                   "cluster_id": cluster["id"],
                                   "reason": drain.get("reason")},
                        "verify": "a safe drain route exists before "
                                  "any channel is dug",
                        "executable": False,
                        "decision_owed": {
                            "reason": drain.get("reason", ""),
                            "fix": drain.get("fix", ""),
                        },
                    })
                    decisions.append({
                        "step": "drain",
                        "cluster_id": cluster["id"],
                        "reason": drain.get("reason", ""),
                    })
        else:
            steps.append({
                "task": "drain the flood",
                "action": {"kind": "channel",
                           "cluster_id": cluster["id"]},
                "verify": "water tiles decrease on the next scan",
                "executable": False,
                "decision_owed": {
                    "reason": "no safe outlet supplied — a drain "
                              "needs a named outlet (map edge, "
                              "cistern, dry lower ground)",
                    "fix": "name a safe outlet and plan the "
                           "channel from the cluster's lowest tile",
                },
            })
            decisions.append({
                "step": "drain",
                "cluster_id": cluster["id"],
                "reason": "no safe outlet supplied",
            })
        # Rescue: dwarves in the water. Evacuation has no harness
        # route (no burrow-create in DFHack), so it is proposed,
        # never executed.
        at_risk = det.get("at_risk") or {}
        dwarves = at_risk.get("dwarves") or []
        in_flood = [d for d in dwarves
                    if isinstance(d, dict)
                    and d.get("status") == "in_flood"]
        if in_flood:
            steps.append({
                "task": "rescue drowning dwarves",
                "action": {"kind": "evacuate",
                           "cluster_id": cluster["id"],
                           "unit_ids": [d.get("id") for d in in_flood]},
                "verify": "no dwarf remains in a flooded tile on "
                          "the next observation",
                "executable": False,
                "decision_owed": {
                    "reason": "evacuation has no harness route "
                              "(no burrow-create in DFHack) — the "
                              "model decides how to move them",
                    "options": ["move the dwarves out by hand "
                                "through the model's orders",
                                "seal the area and accept the loss "
                                "if rescue would drown the rescuer"],
                },
            })
            decisions.append({
                "step": "rescue",
                "cluster_id": cluster["id"],
                "reason": f"{len(in_flood)} dwarves in the water",
            })
    return {"ok": True, "flood": True,
            "severity": det.get("severity"),
            "steps": steps, "decisions_owed": decisions,
            "summary": det.get("summary", "")}


# ---------------------------------------------------------------------------
# Prevention
# ---------------------------------------------------------------------------

def plan_prevention(survey_water: Any, aquifer_levels: Any, *,
                    fort_areas: Any,
                    entrances: Any,
                    floodgate_items: Any = None) -> dict[str, Any]:
    """Plan flood prevention: where floodgates and walls should go.

    ``survey_water`` is the survey's outside water (tiles or
    per-block aggregates with a ``z`` and a ``tiles`` count — only
    the positions are used, so pass tile lists when available);
    ``aquifer_levels`` is the list of z-levels carrying an aquifer
    (from the survey, never inferred); ``fort_areas`` is the
    lived/worked rects; ``entrances`` is the list of corridor
    tiles [x, y, z] where the fort meets the outside (the
    chokepoints). A floodgate is proposed at each entrance tile
    adjacent to outside water or an aquifer level — the boundary
    between the fort and the water. Returns ``{"ok": True,
    "placements": [...], "have_need": {...}}``. Floodgate items
    are ITEMS, not stocks, so ``have`` is ``None`` (unknown) when
    no count is supplied — never claimed. A placement that would
    block the only entrance is refused with the fix named.
    """
    areas = [_rect(a, "fort area") for a in
             _require_list(fort_areas, "fort areas")]
    if not areas:
        return {"ok": False, "placements": [],
                "reason": "no fort areas supplied",
                "fix": "derive fort-area rects from the buildings "
                       "list + zones and pass them in"}
    entries = [_pos3(e, "entrance") for e in
               _require_list(entrances, "entrances")]
    if not entries:
        return {"ok": False, "placements": [],
                "reason": "no entrances supplied",
                "fix": "name the corridor tiles where the fort "
                       "meets the outside"}
    water_pos: set[tuple[int, int, int]] = set()
    if survey_water is not None:
        for item in _require_list(survey_water, "survey_water"):
            item = _require_mapping(item, "survey water entry")
            if all(k in item for k in ("x", "y", "z")):
                water_pos.add(_pos3(item, "survey water tile"))
    aq_levels: set[int] = set()
    if aquifer_levels is not None:
        for level in _require_list(aquifer_levels, "aquifer_levels"):
            aq_levels.add(_require_int(level, "aquifer level",
                                       -10 ** 6, 10 ** 6))
    placements: list[dict[str, Any]] = []
    for entry in entries:
        reasons: list[str] = []
        for nb in _neighbours6(entry):
            if nb in water_pos:
                reasons.append("adjacent to known outside water at "
                               f"{list(nb)}")
        if entry[2] in aq_levels:
            reasons.append(f"on aquifer level z{entry[2]}")
        # An entrance tile inside a fort area, adjacent to water
        # or on an aquifer level, is a chokepoint: gate it.
        if reasons and _tile_in_rects(entry[0], entry[1], entry[2],
                                      areas) is not None:
            placements.append({
                "pos": list(entry),
                "kind": "Floodgate",
                "reasons": reasons,
            })
    if len(entries) == 1 and len(placements) == 1:
        return {"ok": False, "placements": placements,
                "reason": "the only entrance would get a floodgate "
                          "— a closed gate seals the fort in",
                "fix": "build a second entrance first, or accept "
                       "the gate and keep it open until a flood "
                       "is detected",
                "have_need": {"floodgate_items": {
                    "have": floodgate_items,
                    "need": len(placements),
                    "unknown": floodgate_items is None}}}
    need = len(placements)
    return {"ok": True, "placements": placements,
            "have_need": {"floodgate_items": {
                "have": floodgate_items,
                "need": need,
                "unknown": floodgate_items is None}},
            "summary": (f"{need} floodgate placement(s) at fort "
                        "entrances adjacent to water or aquifer "
                        "levels" if need else
                        "No floodgate placements: no entrance is "
                        "adjacent to water or on an aquifer level")}


# ---------------------------------------------------------------------------
# Recovery
# ---------------------------------------------------------------------------

def assess_recovery(before_state: Any, after_state: Any,
                    cluster: Any, *,
                    after_water_tiles: Any = None) -> dict[str, Any]:
    """Assess the fort after a flood: drainage, damage, losses.

    ``before_state`` / ``after_state`` are observe states (either
    may be None — without a state, that half of the assessment is
    ``None``, never 0). ``cluster`` is the detection's cluster.
    ``after_water_tiles`` is a fresh water scan of the fort areas
    (None when no re-scan was done — water-remaining is then
    unknown, never "drained"). Returns ``{"water_remaining",
    "dwarves_unaccounted", "buildings_affected", "summary"}``.
    """
    cluster = _require_mapping(cluster, "cluster")
    cluster_tiles = [_water_tile(t, "cluster tile")
                     for t in _require_list(cluster.get("tiles"),
                                            "cluster.tiles")]
    cluster_pos = {(t["x"], t["y"], t["z"]) for t in cluster_tiles}
    if after_water_tiles is None:
        water_remaining = None
    else:
        after = [_water_tile(t, "after water tile")
                 for t in _require_list(after_water_tiles,
                                        "after_water_tiles")]
        water_remaining = sum(
            1 for t in after
            if (t["x"], t["y"], t["z"]) in cluster_pos)
    dwarves_unaccounted = None
    if before_state is not None and after_state is not None:
        _require_mapping(before_state, "before_state")
        _require_mapping(after_state, "after_state")
        before_ids = {c.get("id") for c in
                      ((before_state.get("units") or {}).get("citizens")
                       or []) if isinstance(c, dict)}
        after_ids = {c.get("id") for c in
                     ((after_state.get("units") or {}).get("citizens")
                      or []) if isinstance(c, dict)}
        dwarves_unaccounted = sorted(
            i for i in (before_ids - after_ids) if i is not None)
    buildings_affected: Optional[list[dict[str, Any]]] = None
    if after_state is not None:
        _require_mapping(after_state, "after_state")
        buildings_affected = []
        for building in ((after_state.get("buildings") or {}).get("list")
                         or []):
            if not isinstance(building, dict):
                continue
            if not all(k in building
                       for k in ("x1", "y1", "x2", "y2", "z")):
                continue
            rect = _rect({k: building[k] for k in
                          ("x1", "y1", "x2", "y2", "z")},
                         "building rect")
            hit = sum(1 for (x, y, z) in cluster_pos
                      if _tile_in_rect(x, y, z, rect))
            if hit:
                buildings_affected.append({
                    "id": building.get("id"),
                    "type": building.get("type"),
                    "flooded_tiles": hit})
    parts = []
    if water_remaining is None:
        parts.append("water remaining: unknown (no re-scan)")
    elif water_remaining == 0:
        parts.append("water drained: no water left in the flooded "
                     "area")
    else:
        parts.append(f"water remaining: {water_remaining} tiles "
                     "still wet in the flooded area")
    if dwarves_unaccounted is None:
        parts.append("dwarves unaccounted: unknown (no before/after "
                     "states)")
    elif dwarves_unaccounted:
        parts.append(f"dwarves unaccounted: "
                     f"{len(dwarves_unaccounted)}")
    else:
        parts.append("dwarves unaccounted: none")
    if buildings_affected is None:
        parts.append("buildings affected: unknown (no after state)")
    elif buildings_affected:
        parts.append(f"buildings affected: "
                     f"{len(buildings_affected)}")
    else:
        parts.append("buildings affected: none")
    return {"water_remaining": water_remaining,
            "dwarves_unaccounted": dwarves_unaccounted,
            "buildings_affected": buildings_affected,
            "summary": "; ".join(parts)}


# ---------------------------------------------------------------------------
# Snapshot lines and events (what the model sees)
# ---------------------------------------------------------------------------

def flood_snapshot_lines(detection: Any) -> list[str]:
    """Capped snapshot lines for the flood section.

    Quiet fort: one line, "No flood: no water in the scanned
    fort volume".
    Isolated pockets only: one watch line per pocket naming it
    ("Isolated water (not a flood)") — never a flood line.
    Flood: severity + location + at-risk counts, at most 3 lines
    (the assembler drops secondary sections past the budget, so
    the flood section stays small by design).
    """
    det = _require_mapping(detection, "detection")
    if not det.get("ok", False):
        return ["Flood: detection failed — "
                f"{det.get('error', 'unknown error')}"]
    clusters = det.get("clusters") or []
    if not clusters:
        isolated = det.get("isolated_clusters") or []
        if isolated:
            # A pocket the detector can see but no lived room
            # touches: name it as a watch line, never as a flood.
            lines = []
            for c in isolated[:3]:
                if not isinstance(c, dict):
                    continue
                centroid = c.get("centroid") or (0, 0, 0)
                lines.append(
                    f"Isolated water (not a flood): "
                    f"{c.get('tile_count', '?')} tiles, max depth "
                    f"{c.get('max_depth', '?')}, at "
                    f"({centroid[0]}, {centroid[1]}, "
                    f"z{centroid[2]}) — no lived room threatened.")
            return lines or ["No flood: no water in the scanned "
                             "fort volume."]
        return ["No flood: no water in the scanned fort volume."]
    lines = [f"Flood ({det.get('severity', 'unknown')}): "
             f"{det.get('summary', '')}"]
    at_risk = det.get("at_risk") or {}
    dwarves = at_risk.get("dwarves")
    if dwarves:
        names = [d.get("name") or f"#{d.get('id')}"
                 for d in dwarves[:3] if isinstance(d, dict)]
        lines.append(f"Dwarves at risk: {len(dwarves)}"
                     + (f" ({', '.join(names)}"
                        f"{', …' if len(dwarves) > 3 else ''})"
                        if names else ""))
    buildings = (at_risk.get("workshops") or []) \
        + (at_risk.get("stockpiles") or [])
    if buildings:
        kinds = sorted({b.get("type") or "?" for b in buildings
                        if isinstance(b, dict)})
        lines.append(f"Buildings flooded: {len(buildings)} "
                     f"({', '.join(kinds)})")
    return lines[:3]


def flood_event(detection: Any) -> Optional[dict[str, Any]]:
    """The flood event for the event bus (None when no flood).

    Shape: ``{"kind": "flood", "severity": ..., "clusters":
    [...], "summary": ...}`` — one event per detection, fired
    when water appears where it wasn't (the daemon diffs scans
    and fires on a new cluster, not on every tick a flood
    persists). No flood event kind exists in the harness today;
    the coordinator wires this kind in at merge time.
    """
    det = _require_mapping(detection, "detection")
    if not det.get("ok", False) or not det.get("flood"):
        return None
    return {"kind": "flood",
            "severity": det.get("severity"),
            "clusters": det.get("clusters"),
            "summary": det.get("summary"),
            "tick": det.get("tick")}
