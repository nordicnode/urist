-- probe_pump_site.lua — verify a screw-pump site / scan for
-- reservoir-fill sites (R2-12 pumps/reservoirs).
-- Geometry (wiki Screw pump): pos is the INPUT tile (fluid
-- enters, operator stands), direction is the FLOW direction.
-- Intake is one z below the tile next to the input opposite
-- the output (pos-dir, z-1), output tile is pos+dir,
-- discharge is pos+2dir. Intake >=2/7 water; space above the
-- source (pos-dir, z) cannot be floor/stairway/wall — open
-- space, a downward slope, or a floor grate/bars building
-- lets it pull through; stairs in the intake tile block it.
-- Magma intake refuses named (magma-safe components are not
-- verified by this route).
-- Single mode verifies any discharge that is not a wall
-- (model-built pumps may discharge onto a floor).
-- Scan mode is stricter — the planner's automatic route is
-- reservoir-fill only: discharge must hang over an open pit
-- (EMPTY/RAMP_TOP with a floor/pit tile below that is not
-- the intake body), so the automatic route can fill a
-- cistern but never flood a floor.
-- PARAMS single: {x,y,z,direction}. Scan: {cx,cy,cz,radius,
-- limit,from_x,from_y,from_z} — candidates sorted by
-- distance to centre, input reachable from from-point when
-- given (canWalkBetween, probe_well_site.lua precedent).
-- Prints one JSON object.
local ok, err = pcall(function()
  local m = df.global.world.map
  local DIRS = {north = {0, -1}, south = {0, 1},
                east = {1, 0}, west = {-1, 0}}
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
  local FLOOR = {FLOOR = true, PEBBLES = true, RAMP = true,
                 RAMP_TOP = true}
  local OPEN = {EMPTY = true, RAMP_TOP = true}
  local STAIRS = {STAIR_UP = true, STAIR_DOWN = true,
                  STAIR_UPDOWN = true}
  local function building_at(x, y, z)
    for _, bd in ipairs(df.global.world.buildings.all) do
      if bd.z == z and x >= bd.x1 and x <= bd.x2
        and y >= bd.y1 and y <= bd.y2 then
        return tostring(df.building_type[bd:getType()])
      end
    end
    return nil
  end
  local function verify(x, y, z, direction, reservoir_only)
    local problems = dfh_arr()
    local d = DIRS[direction]
    if d == nil then
      problems[#problems+1] = 'unknown direction '
        .. tostring(direction)
      return {ok_site = false, problems = problems}
    end
    local dx, dy = d[1], d[2]
    local intake = {x - dx, y - dy, z - 1}
    local above = {x - dx, y - dy, z}
    local output = {x + dx, y + dy, z}
    local discharge = {x + 2 * dx, y + 2 * dy, z}
    local inp = tile(x, y, z)
    local out = tile(output[1], output[2], z)
    if inp == nil or out == nil then
      problems[#problems+1] = 'pump tiles unallocated/out of bounds'
      return {ok_site = false, problems = problems}
    end
    if not FLOOR[inp.shape] then
      problems[#problems+1] = 'input tile is ' .. inp.shape
        .. ' (the operator stands there; needs floor)'
    end
    if inp.depth > 0 then
      problems[#problems+1] = 'input tile is flooded ('
        .. inp.depth .. '/7)'
    end
    if inp.occupancy ~= 0 then
      problems[#problems+1] = 'input tile has building occupancy'
    end
    if not FLOOR[out.shape] then
      problems[#problems+1] = 'output tile is ' .. out.shape
        .. ' (needs floor)'
    end
    if out.occupancy ~= 0 then
      problems[#problems+1] = 'output tile has building occupancy'
    end
    local src = tile(intake[1], intake[2], intake[3])
    local intake_depth = 0
    if src == nil then
      problems[#problems+1] = 'intake tile unallocated'
    else
      intake_depth = src.depth
      if STAIRS[src.shape] then
        problems[#problems+1] = 'stairs in the intake tile '
          .. 'block a pump entirely'
      end
      if src.depth > 0 and src.magma then
        problems[#problems+1] = 'magma intake (depth '
          .. src.depth .. '/7) — magma-safe components are '
          .. 'not verified by this route'
      elseif src.depth < 2 then
        problems[#problems+1] = 'intake is only ' .. src.depth
          .. '/7 deep (pump needs >=2/7)'
      end
    end
    local ab = tile(above[1], above[2], z)
    if ab == nil then
      problems[#problems+1] = 'tile above intake unallocated'
    elseif not OPEN[ab.shape] then
      local bt = building_at(above[1], above[2], z)
      if bt ~= 'GrateFloor' and bt ~= 'BarsFloor' then
        problems[#problems+1] = 'a ' .. ab.shape
          .. ' is above the fluid source — a pump cannot '
          .. 'pull through it (channel it, or put a floor '
          .. 'grate/bars there)'
      end
    end
    local dis = tile(discharge[1], discharge[2], z)
    local reservoir_depth = nil
    if dis == nil then
      problems[#problems+1] = 'discharge tile unallocated'
    elseif dis.shape == 'WALL' then
      problems[#problems+1] = 'discharge tile is WALL '
        .. '(pumped water has nowhere to go)'
    elseif reservoir_only then
      if not OPEN[dis.shape] then
        problems[#problems+1] = 'discharge is not over an '
          .. 'open reservoir pit (automatic route is '
          .. 'reservoir-fill only)'
      else
        local pit = tile(discharge[1], discharge[2], z - 1)
        if pit == nil or pit.shape == 'WALL' then
          problems[#problems+1] = 'no reservoir pit below '
            .. 'the discharge'
        elseif pit.magma and pit.depth > 0 then
          problems[#problems+1] = 'magma in the reservoir pit'
        else
          reservoir_depth = pit.depth
        end
      end
    else
      local pit = tile(discharge[1], discharge[2], z - 1)
      if OPEN[dis.shape] and pit ~= nil then
        reservoir_depth = pit.depth
      end
    end
    return {ok_site = #problems == 0, problems = problems,
            intake = dfh_arr(intake),
            intake_depth = intake_depth,
            output = dfh_arr(output),
            discharge = dfh_arr(discharge),
            reservoir_depth = reservoir_depth}
  end
  if PARAMS.x ~= nil then
    local v = verify(PARAMS.x, PARAMS.y, PARAMS.z,
                     PARAMS.direction, false)
    result = {ok = true, probe = 'pump_site',
      free = v.ok_site, problems = v.problems,
      intake = v.intake, intake_depth = v.intake_depth,
      output = v.output, discharge = v.discharge,
      reservoir_depth = v.reservoir_depth}
    return
  end
  -- Scan: water tiles in a bounded box; each water tile with
  -- depth >=2 is a candidate intake for the 4 directions.
  local radius = PARAMS.radius or 20
  local limit = PARAMS.limit or 5
  local found = {}
  for x = PARAMS.cx - radius, PARAMS.cx + radius do
    for y = PARAMS.cy - radius, PARAMS.cy + radius do
      for z = PARAMS.cz + 1, PARAMS.cz - 8, -1 do
        local t = tile(x, y, z)
        if t ~= nil and t.depth >= 2 and not t.magma then
          for direction, d in pairs(DIRS) do
            -- intake (x,y,z) => input (x+dx, y+dy, z+1)
            local ix, iy, iz = x + d[1], y + d[2], z + 1
            local v = verify(ix, iy, iz, direction, true)
            if v.ok_site then
              local reach = true
              if PARAMS.from_x ~= nil then
                reach = dfhack.maps.canWalkBetween(
                  {x = PARAMS.from_x, y = PARAMS.from_y,
                   z = PARAMS.from_z},
                  {x = ix, y = iy, z = iz})
              end
              if reach then
                local ddx, ddy = ix - PARAMS.cx, iy - PARAMS.cy
                found[#found+1] = {
                  pos = dfh_arr({ix, iy, iz}),
                  direction = direction,
                  intake_depth = v.intake_depth,
                  reservoir_depth = v.reservoir_depth,
                  dist = ddx * ddx + ddy * ddy}
              end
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
  result = {ok = true, probe = 'pump_sites', sites = sites,
            scanned_radius = radius}
end)
if not ok then
  result = {ok = false, probe = 'pump_site',
            error = tostring(err)}
end
dfh_print(result)
