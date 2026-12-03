-- probe_depot.lua — depot site derivation: for each candidate 5x5 rect,
-- report the gates trading.depot_site_ok needs, with a REAL walked wagon
-- path from a map edge (a flood-fill over wagon-passable tiles, not a
-- dwarf path — dfhack.maps.canWalkBetween is 1-wide and allows stairs,
-- so it cannot prove a wagon route).
-- PARAMS: rects (array of [x,y,z] top-left corners), stockpile ([x,y,z]
--   or nil), corridor ([[x1,y1,z1],[x2,y2,z2]] or nil), max_steps (int,
--   optional, default 120000 BFS expansions). Prints one JSON object.
--
-- WAGON RULES (source: DF wiki "Wagon" and "Trade depot", via the local
-- DF wiki export — the same export docs/TRADING.md cites, read
-- 2026-11-29; the movement rules are the classic ones that apply to
-- 0.47 as well as v50):
-- * A wagon has a 3x3 footprint. The path is a line of wagon CENTERS,
--   each with a clear 3x3 around it (the depot-access screen shows
--   only the center line of Ws; a 3-wide path shows as 1-wide).
-- * Wagons CAN cross: open ground, small plants (grass, shrubs),
--   constructed roads/floors, bridges, closed hatch covers, ramps
--   (up to the next z-level, and the empty hole over a ramp down),
--   passable buildings (e.g. workshops), creatures (not other wagons).
-- * Wagons CANNOT cross: open space, boulders, traps, pressure plates,
--   any stair tile (apart from a down stair with a hatch cover on top),
--   impassable buildings (e.g. statues), doors even when open, drained
--   murky pool / river tiles, minecart tracks.
-- * Z-levels need a ramp at least 3 tiles wide. Wagons can climb 3x2
--   ramp tunnels with parts clipping inside walls — NOT modelled here
--   (see LIMITS below); a depot whose only wagon route is such a
--   tunnel is refused by this probe, never falsely approved.
-- * Wagons need a 3x4 parking space next to the depot, and the depot
--   must be at least 10 tiles from the map edge.
--
-- HOW EACH RULE IS READ (all fail closed — a tile the probe cannot
-- classify is blocked, never passable):
-- * Tile shapes come from df.tiletype.attrs (same read as
--   probe_site.lua). Passable shapes: FLOOR, PEBBLES, RAMP, RAMP_TOP,
--   SHRUB, SAPLING, TWIG (small plants, per the wiki). Everything else
--   is blocked: WALL, TREE (trunk), BOULDER, STAIR_UP/DOWN/UPDOWN
--   (all stairs blocked — the down-stair-with-hatch exception is not
--   modelled), BROOK_BED/BROOK_TOP, EMPTY (open space), FORTIFICATION.
-- * Water/magma: designation.flow_size > 0 blocks (same read as
--   slice.lua). A drained murky-pool floor looks like ordinary floor
--   to this probe and is NOT detected — see LIMITS.
-- * Trees: any plant with tree_info set blocks its footprint tiles
--   (same classification as probe_plants.lua: tree_info set = tree).
--   Shrubs/grass do not block (wiki: small plants are crossable).
-- * Buildings: ANY building tile blocks, including workshops. The
--   wiki allows passable buildings (workshops, restraints), so this
--   is conservative: a route through a workshop is missed, never
--   falsely approved. Traps, doors and statues are buildings, so they
--   are covered by the same rule. Stale building occupancy (a
--   deconstructed building's flag) does NOT block the wagon path —
--   there is no physical obstacle — but it DOES block the free check
--   below, because constructBuilding refuses such a tile.
-- * Minecart tracks: the tiletype name contains "Track"
--   (tostring(df.tiletype[tt]), same enum read as
--   probe_jobs_at.lua's df.job_type read). If the name cannot be read
--   the tile is blocked.
-- * Map edge: the flood-fill reaches a center tile within 1 tile of
--   the border (its 3x3 touches the border). The wiki's "natural-land
--   tiles at the edge" spawn rule is NOT modelled — a bridge to
--   nowhere at the edge would count as reached; the live caravan
--   arrival is the arbiter (see LIMITS).
--
-- LIMITS (all fail closed — unknown is refused, never assumed):
-- * 3x2 diagonal ramp tunnels are not modelled (see above).
-- * Drained murky-pool / river floors are not detected.
-- * The natural-land edge-spawn rule is not modelled.
-- * The BFS is capped at PARAMS.max_steps expansions; hitting the cap
--   reports wagon_accessible = nil (unknown), not false.
-- * near_stockpile uses NEAR_TILES = 20 (Chebyshev from the rect
--   centre): a judgement call, not a doc number — TRADING.md says
--   "near" without a distance. The Python wrapper mirrors it.
-- * blocks_corridor uses the corridor centreline given in PARAMS:
--   the rect blocks it when any rect tile is within 1 tile of the
--   segment (the 3-wide corridor band around the centreline).
local NEAR_TILES = 20
local DEFAULT_MAX_STEPS = 120000

local ok, err = pcall(function()
  local m = df.global.world.map
  local x_count, y_count, z_count = m.x_count, m.y_count, m.z_count

  -- Tiletype classification, cached per tiletype id (the BFS calls
  -- the per-tile test millions of times; the string reads must not
  -- repeat per tile).
  local shape_cache = {}
  local track_cache = {}
  local function tile_shape(tt)
    local s = shape_cache[tt]
    if s == nil then
      s = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
      shape_cache[tt] = s
    end
    return s
  end
  local function tile_is_track(tt)
    local t = track_cache[tt]
    if t == nil then
      local name_ok, name = pcall(function()
        return tostring(df.tiletype[tt])
      end)
      t = name_ok and name ~= nil
        and string.find(name, 'Track') ~= nil
      track_cache[tt] = t
    end
    return t
  end

  -- Blocked tiles from trees and buildings, precomputed once (a
  -- per-tile world scan inside the BFS would be far too slow).
  local blocked = {}
  for _, p in ipairs(df.global.world.plants.all) do
    if p.tree_info ~= nil then
      local dx = p.tree_info.dim_x or 1
      local dy = p.tree_info.dim_y or 1
      local hx = math.floor(dx / 2)
      local hy = math.floor(dy / 2)
      for x = p.pos.x - hx, p.pos.x + hx do
        for y = p.pos.y - hy, p.pos.y + hy do
          blocked[x .. ',' .. y .. ',' .. p.pos.z] = true
        end
      end
    end
  end
  for _, bd in ipairs(df.global.world.buildings.all) do
    for x = bd.x1, bd.x2 do
      for y = bd.y1, bd.y2 do
        blocked[x .. ',' .. y .. ',' .. bd.z] = true
      end
    end
  end

  local function tile_ok(x, y, z)
    if x < 0 or y < 0 or z < 0
      or x >= x_count or y >= y_count or z >= z_count then
      return false
    end
    if blocked[x .. ',' .. y .. ',' .. z] then return false end
    local b = dfhack.maps.getTileBlock(x, y, z)
    -- Unallocated block: fail closed (a tile the probe cannot
    -- classify is blocked, never passable).
    if b == nil then return false end
    local tt = b.tiletype[x % 16][y % 16]
    local shape = tile_shape(tt)
    if shape ~= 'FLOOR' and shape ~= 'PEBBLES'
      and shape ~= 'RAMP' and shape ~= 'RAMP_TOP'
      and shape ~= 'SHRUB' and shape ~= 'SAPLING'
      and shape ~= 'TWIG' then
      return false
    end
    if tile_is_track(tt) then return false end
    local des = b.designation[x % 16][y % 16]
    if des.flow_size ~= nil and des.flow_size > 0 then return false end
    return true
  end

  -- A wagon center needs its whole 3x3 footprint passable.
  -- Memoized: the same center is tested from several neighbours.
  local center_memo = {}
  local function center_ok(x, y, z)
    local key = x .. ',' .. y .. ',' .. z
    local v = center_memo[key]
    if v ~= nil then return v end
    v = true
    for dx = -1, 1 do
      for dy = -1, 1 do
        if not tile_ok(x + dx, y + dy, z) then v = false break end
      end
      if not v then break end
    end
    center_memo[key] = v
    return v
  end

  local function tile_shape_at(x, y, z)
    if x < 0 or y < 0 or z < 0
      or x >= x_count or y >= y_count or z >= z_count then
      return nil
    end
    local b = dfhack.maps.getTileBlock(x, y, z)
    -- Unallocated block: unknown shape (nil), like out of bounds.
    if b == nil then return nil end
    return tile_shape(b.tiletype[x % 16][y % 16])
  end

  -- A ramp line 3 wide through (x,y,z), in either direction (the
  -- wiki: a ramp between levels must be at least 3 tiles wide).
  local function ramp_3_wide(x, y, z)
    local across = tile_shape_at(x - 1, y, z) == 'RAMP'
      and tile_shape_at(x + 1, y, z) == 'RAMP'
    local along = tile_shape_at(x, y - 1, z) == 'RAMP'
      and tile_shape_at(x, y + 1, z) == 'RAMP'
    return across or along
  end

  -- The flood-fill: from the ring around the depot rect to any map
  -- edge. Returns (accessible, path_length, capped).
  local function wagon_path(x0, y0, z0)
    local queue = {}
    local qhead = 1
    local seen = {}
    local dist = {}
    local function push(x, y, z, d)
      local key = x .. ',' .. y .. ',' .. z
      if seen[key] then return end
      seen[key] = true
      dist[key] = d
      queue[#queue + 1] = {x, y, z}
    end
    for x = x0 - 1, x0 + 5 do
      for y = y0 - 1, y0 + 5 do
        if (x == x0 - 1 or x == x0 + 5 or y == y0 - 1 or y == y0 + 5)
          and center_ok(x, y, z0) then
          push(x, y, z0, 0)
        end
      end
    end
    local steps = 0
    local max_steps = PARAMS.max_steps or DEFAULT_MAX_STEPS
    while qhead <= #queue do
      local cur = queue[qhead]
      qhead = qhead + 1
      steps = steps + 1
      if steps > max_steps then
        return nil, nil, true
      end
      local x, y, z = cur[1], cur[2], cur[3]
      local d = dist[x .. ',' .. y .. ',' .. z]
      if x <= 1 or y <= 1 or x >= x_count - 2 or y >= y_count - 2 then
        return true, d, false
      end
      for _, nb in ipairs({{1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}}) do
        local nx, ny, nz = x + nb[1], y + nb[2], z + nb[3]
        if center_ok(nx, ny, nz) then push(nx, ny, nz, d + 1) end
      end
      -- Up a ramp: the wagon stands on a RAMP tile and moves to the
      -- tile above (FLOOR, or the RAMP_TOP hole over a ramp).
      if tile_shape_at(x, y, z) == 'RAMP'
        and ramp_3_wide(x, y, z) then
        local above = tile_shape_at(x, y, z + 1)
        if (above == 'FLOOR' or above == 'PEBBLES'
            or above == 'RAMP_TOP')
          and center_ok(x, y, z + 1) then
          push(x, y, z + 1, d + 1)
        end
      end
      -- Down a ramp: the wagon stands on the RAMP_TOP hole over a
      -- ramp and moves to the ramp tile below.
      if tile_shape_at(x, y, z) == 'RAMP_TOP'
        and tile_shape_at(x, y, z - 1) == 'RAMP'
        and ramp_3_wide(x, y, z - 1)
        and center_ok(x, y, z - 1) then
        push(x, y, z - 1, d + 1)
      end
    end
    return false, nil, false
  end

  -- The free check: the same five layers as probe_site.lua (shape,
  -- stale building occupancy, plants, units, overlapping buildings).
  -- Duplicated here because helpers are standalone chunks; keep the
  -- two in sync.
  local function rect_free(x0, y0, z, w, h)
    local problems = dfh_arr()
    if x0 < 0 or y0 < 0 or x0 + w > x_count or y0 + h > y_count
      or z < 0 or z >= z_count then
      problems[#problems + 1] = 'site out of map bounds'
      return false, problems
    end
    for x = x0, x0 + w - 1 do
      for y = y0, y0 + h - 1 do
        local b = dfhack.maps.getTileBlock(x, y, z)
        if b == nil then
          -- Unallocated block: no tile exists, so the site is
          -- not free here.
          problems[#problems + 1] = 'tile ' .. x .. ',' .. y
            .. ' is unallocated (no map block)'
        else
          local tt = b.tiletype[x % 16][y % 16]
          local shape = tile_shape(tt)
          if shape ~= 'FLOOR' and shape ~= 'PEBBLES' then
            problems[#problems + 1] = 'tile ' .. x .. ',' .. y
              .. ' is ' .. shape
          end
          if b.occupancy[x % 16][y % 16].building ~= 0 then
            problems[#problems + 1] = 'tile ' .. x .. ',' .. y
              .. ' has stale building occupancy'
          end
        end
      end
    end
    for _, p in ipairs(df.global.world.plants.all) do
      if p.pos.z == z
        and p.pos.x >= x0 and p.pos.x < x0 + w
        and p.pos.y >= y0 and p.pos.y < y0 + h then
        problems[#problems + 1] = 'plant at ' .. p.pos.x .. ',' .. p.pos.y
      end
    end
    for _, u in ipairs(df.global.world.units.active) do
      if u.pos.z == z
        and u.pos.x >= x0 and u.pos.x < x0 + w
        and u.pos.y >= y0 and u.pos.y < y0 + h then
        problems[#problems + 1] = 'unit at ' .. u.pos.x .. ',' .. u.pos.y
      end
    end
    for _, bd in ipairs(df.global.world.buildings.all) do
      if bd.z == z
        and bd.x2 >= x0 and bd.x1 < x0 + w
        and bd.y2 >= y0 and bd.y1 < y0 + h then
        problems[#problems + 1] = 'building '
          .. tostring(df.building_type[bd:getType()])
          .. ' #' .. bd.id .. ' overlaps site'
      end
    end
    return #problems == 0, problems
  end

  local function point_segment_dist(px, py, ax, ay, bx, by)
    local dx, dy = bx - ax, by - ay
    local len_sq = dx * dx + dy * dy
    local t = 0
    if len_sq ~= 0 then
      t = ((px - ax) * dx + (py - ay) * dy) / len_sq
      if t < 0 then t = 0 elseif t > 1 then t = 1 end
    end
    local cx, cy = ax + t * dx, ay + t * dy
    return math.sqrt((px - cx) * (px - cx) + (py - cy) * (py - cy))
  end

  local sites = dfh_arr()
  for _, rect in ipairs(PARAMS.rects) do
    local x0, y0, z0 = rect[1], rect[2], rect[3]
    local site = {pos = dfh_arr({x0, y0, z0})}
    local free, problems = rect_free(x0, y0, z0, 5, 5)
    site.free = free
    site.problems = problems
    -- Inside: no tile exposed to the open sky (designation.outside
    -- false on all 25 tiles — the same read probe_site.lua's cover
    -- summary uses).
    local outside_tiles = 0
    local in_bounds = x0 >= 0 and y0 >= 0 and x0 + 5 <= x_count
      and y0 + 5 <= y_count and z0 >= 0 and z0 < z_count
    if in_bounds then
      for x = x0, x0 + 4 do
        for y = y0, y0 + 4 do
          local b = dfhack.maps.getTileBlock(x, y, z0)
          -- Unallocated block: not outside (the rect is already
          -- refused by rect_free above).
          if b ~= nil and b.designation[x % 16][y % 16].outside then
            outside_tiles = outside_tiles + 1
          end
        end
      end
    end
    -- An out-of-bounds rect has no readable tiles: inside is
    -- unknown, never assumed (free already refuses it). Note: do
    -- not write this as an and/or one-liner — inside=false must
    -- stay false (exposed), not collapse to nil (unknown).
    if in_bounds then
      site.outside_tiles = outside_tiles
      site.inside = outside_tiles == 0
    else
      site.outside_tiles = nil
      site.inside = nil
    end
    site.edge_distance = math.min(x0, y0,
      x_count - (x0 + 5), y_count - (y0 + 5))
    -- Parking: a free 3x4 rect on any side of the 5x5 (wiki: wagons
    -- park next to the depot and need a 3x4 space).
    local parking_free = false
    local parking_side = nil
    for _, side in ipairs({
      {'north', x0 + 1, y0 - 4, 3, 4},
      {'south', x0 + 1, y0 + 5, 3, 4},
      {'east', x0 + 5, y0 + 1, 4, 3},
      {'west', x0 - 4, y0 + 1, 4, 3},
    }) do
      local ok_side = rect_free(side[2], side[3], z0, side[4], side[5])
      if ok_side then
        parking_free = true
        parking_side = side[1]
        break
      end
    end
    site.parking_free = parking_free
    site.parking_side = parking_side
    -- Near the trade stockpile (PARAMS.stockpile nil = unknown, never
    -- assumed near).
    if PARAMS.stockpile ~= nil then
      local cx, cy, cz = x0 + 2, y0 + 2, z0
      local sp = PARAMS.stockpile
      local d = math.max(math.abs(cx - sp[1]), math.abs(cy - sp[2]),
        math.abs(cz - sp[3]))
      site.stockpile_distance = d
      site.near_stockpile = d <= NEAR_TILES
    else
      site.stockpile_distance = nil
      site.near_stockpile = nil
    end
    -- On the main corridor (PARAMS.corridor nil = unknown, never
    -- assumed clear). The corridor is a centreline segment; the
    -- rect blocks it when any rect tile is within 1 tile of the
    -- segment (the 3-wide corridor band).
    if PARAMS.corridor ~= nil then
      local a, b = PARAMS.corridor[1], PARAMS.corridor[2]
      local best = nil
      for x = x0, x0 + 4 do
        for y = y0, y0 + 4 do
          local d = point_segment_dist(x, y, a[1], a[2], b[1], b[2])
          if best == nil or d < best then best = d end
        end
      end
      site.corridor_distance = best
      site.blocks_corridor = best ~= nil and best <= 1
    else
      site.corridor_distance = nil
      site.blocks_corridor = nil
    end
    -- The wagon path: a real walked flood-fill from the ring around
    -- the rect to a map edge.
    local accessible, path_len, capped = wagon_path(x0, y0, z0)
    site.wagon_accessible = accessible
    site.wagon_path_length = path_len
    site.wagon_capped = capped
    sites[#sites + 1] = site
  end
  result = {ok = true, probe = 'depot',
    map = {x_count = x_count, y_count = y_count, z_count = z_count},
    sites = sites, count = #sites}
end)
if not ok then
  result = {ok = false, probe = 'depot', error = tostring(err)}
end
dfh_print(result)
