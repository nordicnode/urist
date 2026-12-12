-- probe_well_site.lua — verify a well site / scan for sites.
-- Wiki Well: open space or downward slope tile, adjacent
-- floor, clear vertical path straight down to water >=3/7
-- deep somewhere below; stairs/hatches/grates/bars/floors
-- between well and water block it; magma below first is a
-- refusal, never a water source. Shape/flow reads are the
-- proven column.lua / survey.lua reads (tiletype_shape,
-- designation.flow_size, liquid_type false=water).
-- Live-verified 2026-12-12: RAMP_TOP (channelled tile and
-- murky-pool slope) is a valid well tile; EMPTY reads as
-- open space; floored/shallow/magma columns refuse named.
-- PARAMS single: {x,y,z}. Scan: {cx,cy,cz,radius,limit,
-- from_x,from_y,from_z} — candidates sorted by distance to
-- centre, adjacent floor reachable from from-point when
-- given (canWalkBetween, probe_site.lua precedent).
-- Prints one JSON object.
local ok, err = pcall(function()
  local m = df.global.world.map
  local shape_cache = {}
  local function tile(x, y, z)
    if x < 0 or y < 0 or x >= m.x_count or y >= m.y_count
      or z < 0 or z >= m.z_count then return nil end
    local b = dfhack.maps.getTileBlock(x, y, z)
    if b == nil then return nil end
    local tt = b.tiletype[x % 16][y % 16]
    local shape = shape_cache[tt]
    if shape == nil then
      shape = tostring(df.tiletype_shape[
        df.tiletype.attrs[tt].shape])
      shape_cache[tt] = shape
    end
    local des = b.designation[x % 16][y % 16]
    return {shape = shape, depth = des.flow_size,
            magma = des.liquid_type and true or false,
            occupancy = b.occupancy[x % 16][y % 16].building}
  end
  local OPEN = {EMPTY = true, RAMP_TOP = true}
  local FLOOR = {FLOOR = true, PEBBLES = true, RAMP = true,
                 RAMP_TOP = true, STAIR_UP = true,
                 STAIR_DOWN = true, STAIR_UPDOWN = true}
  -- Buildings that block the shaft (wiki) at (x,y,z).
  local function shaft_building(x, y, z)
    for _, bd in ipairs(df.global.world.buildings.all) do
      if bd.z == z and x >= bd.x1 and x <= bd.x2
        and y >= bd.y1 and y <= bd.y2 then
        local t = tostring(df.building_type[bd:getType()])
        if t == 'Hatch' or t == 'GrateFloor'
          or t == 'BarsFloor' or t == 'Well' then
          return t
        end
      end
    end
    return nil
  end
  local function verify(x, y, z)
    local problems = dfh_arr()
    local t = tile(x, y, z)
    if t == nil then
      problems[#problems+1] = 'tile unallocated/out of bounds'
      return {ok_site = false, problems = problems}
    end
    if not OPEN[t.shape] then
      problems[#problems+1] = 'tile is ' .. t.shape
        .. ' (well needs open space or downward slope; '
        .. 'channel the floor first)'
    end
    if t.occupancy ~= 0 then
      problems[#problems+1] = 'stale building occupancy'
    end
    local adjacent = nil
    for _, d in ipairs({{1,0},{-1,0},{0,1},{0,-1}}) do
      local a = tile(x + d[1], y + d[2], z)
      if a ~= nil and FLOOR[a.shape] and a.depth == 0 then
        adjacent = dfh_arr({x + d[1], y + d[2], z})
        break
      end
    end
    if adjacent == nil then
      problems[#problems+1] = 'no adjacent floor tile'
    end
    -- Column straight down: first obstruction or liquid
    -- decides. Open shapes and shallow water (<3) continue;
    -- >=3 water is the source; magma first refuses. Shallow
    -- water seen on the way is named in the refusal (live
    -- 2026-12-12: a 2/7 pit read only "column blocked WALL"
    -- from the tile under the water, hiding the real cause).
    local water_z, water_depth = nil, 0
    local shallow = 0
    local function shallow_note()
      if shallow > 0 then
        return '; water below is only ' .. shallow
          .. '/7 (well needs >=3/7)'
      end
      return ''
    end
    for zz = z - 1, 0, -1 do
      local c = tile(x, y, zz)
      if c == nil then
        problems[#problems+1] = 'column unallocated at z='
          .. zz
        break
      end
      if c.depth > 0 and c.magma then
        problems[#problems+1] = 'magma below at z=' .. zz
          .. ' (depth ' .. c.depth .. '/7)'
        break
      end
      if c.depth >= 3 then
        water_z, water_depth = zz, c.depth
        break
      end
      if c.depth > shallow then shallow = c.depth end
      if c.depth == 0 and not OPEN[c.shape] then
        problems[#problems+1] = 'column blocked at z=' .. zz
          .. ' (' .. c.shape .. '; stairs/floors block a '
          .. 'well shaft)' .. shallow_note()
        break
      end
      local sb = shaft_building(x, y, zz)
      if sb ~= nil then
        problems[#problems+1] = 'column blocked by ' .. sb
          .. ' at z=' .. zz .. shallow_note()
        break
      end
      if zz == 0 then
        problems[#problems+1] = 'no water >=3/7 below'
          .. shallow_note()
      end
    end
    if water_z == nil and #problems == 0 then
      problems[#problems+1] = 'no water >=3/7 below'
        .. shallow_note()
    end
    return {ok_site = #problems == 0, problems = problems,
            adjacent = adjacent, water_z = water_z,
            water_depth = water_depth, shape = t.shape}
  end
  if PARAMS.x ~= nil then
    local v = verify(PARAMS.x, PARAMS.y, PARAMS.z)
    result = {ok = true, probe = 'well_site',
      free = v.ok_site, problems = v.problems,
      adjacent = v.adjacent, water_z = v.water_z,
      water_depth = v.water_depth, shape = v.shape}
    return
  end
  -- Scan: bounded box around the centre, z from cz+2 down to
  -- cz-8 (a well tile can sit above or below fort level).
  local radius = PARAMS.radius or 20
  local limit = PARAMS.limit or 5
  local found = {}
  for x = PARAMS.cx - radius, PARAMS.cx + radius do
    for y = PARAMS.cy - radius, PARAMS.cy + radius do
      for z = PARAMS.cz + 2, PARAMS.cz - 8, -1 do
        local t = tile(x, y, z)
        if t ~= nil and OPEN[t.shape] and t.depth == 0 then
          local v = verify(x, y, z)
          if v.ok_site then
            local reach = true
            if PARAMS.from_x ~= nil and v.adjacent ~= nil then
              reach = dfhack.maps.canWalkBetween(
                {x = PARAMS.from_x, y = PARAMS.from_y,
                 z = PARAMS.from_z},
                {x = v.adjacent[1], y = v.adjacent[2],
                 z = v.adjacent[3]})
            end
            if reach then
              local dx, dy = x - PARAMS.cx, y - PARAMS.cy
              found[#found+1] = {
                pos = dfh_arr({x, y, z}),
                water_z = v.water_z,
                water_depth = v.water_depth,
                dist = dx * dx + dy * dy}
            end
          end
        end
      end
    end
  end
  table.sort(found, function(a, b) return a.dist < b.dist end)
  local sites = dfh_arr()
  for i = 1, math.min(limit, #found) do
    sites[#sites+1] = found[i]
  end
  result = {ok = true, probe = 'well_sites', sites = sites,
            scanned_radius = radius}
end)
if not ok then
  result = {ok = false, probe = 'well_site',
            error = tostring(err)}
end
dfh_print(result)
