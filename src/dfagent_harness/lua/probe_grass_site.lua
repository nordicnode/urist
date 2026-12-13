-- probe_grass_site.lua — scan for a pen/pasture rect on grass.
-- A pasture zone on stone/soil floor feeds no grazer: the zone
-- site search (placement.find_sites "zone") verifies free +
-- reachable only, never grass. This scan verifies the rect
-- itself: every tile FLOOR shape with a GRASS_* tiletype
-- material (grass the grazers actually eat), no building
-- overlap, no stale building occupancy, centre reachable from
-- the from-point when given (canWalkBetween, probe_site.lua
-- precedent). Plants/units on the rect ARE refusals here:
-- create_zone re-verifies with probe_site, whose plant/unit
-- problems refuse the zone, so a site this probe returns
-- must pass that gate unchanged.
-- PARAMS: {cx,cy,cz,radius,width,height,from_x,from_y,from_z}.
-- Scans z in cz-2..cz+2 (hilly surface), rect origins within
-- radius of the centre. Returns up to 3 sites sorted by
-- (distance, z). Prints one JSON object.
local ok, err = pcall(function()
  local m = df.global.world.map
  local width = PARAMS.width or 10
  local height = PARAMS.height or 10
  local radius = PARAMS.radius or 25
  local grass_mats = {
    GRASS_LIGHT = true, GRASS_DARK = true,
    GRASS_DRY = true, GRASS_DEAD = true,
  }
  local mat_cache = {}
  local shape_cache = {}
  local function tile_ok(x, y, z)
    if x < 0 or y < 0 or x >= m.x_count or y >= m.y_count
      or z < 0 or z >= m.z_count then return false end
    local b = dfhack.maps.getTileBlock(x, y, z)
    if b == nil then return false end
    if b.occupancy[x % 16][y % 16].building ~= 0 then
      return false
    end
    local tt = b.tiletype[x % 16][y % 16]
    local shape = shape_cache[tt]
    if shape == nil then
      shape = tostring(df.tiletype_shape[
        df.tiletype.attrs[tt].shape])
      shape_cache[tt] = shape
    end
    if shape ~= 'FLOOR' then return false end
    local mat = mat_cache[tt]
    if mat == nil then
      mat = tostring(df.tiletype_material[
        df.tiletype.attrs[tt].material])
      mat_cache[tt] = mat
    end
    return grass_mats[mat] == true
  end
  -- Building-overlap + shrub counts per z, read once.
  local buildings = {}
  for _, bd in ipairs(df.global.world.buildings.all) do
    buildings[#buildings + 1] = bd
  end
  local blocked = {}
  for _, p in ipairs(df.global.world.plants.all) do
    blocked[p.pos.x .. ',' .. p.pos.y .. ',' .. p.pos.z] = true
  end
  for _, u in ipairs(df.global.world.units.active) do
    blocked[u.pos.x .. ',' .. u.pos.y .. ',' .. u.pos.z] = true
  end
  local sites = dfh_arr()
  local scored = {}
  for z = PARAMS.cz - 2, PARAMS.cz + 2 do
    for x = PARAMS.cx - radius, PARAMS.cx + radius do
      for y = PARAMS.cy - radius, PARAMS.cy + radius do
        local good = true
        for dx = 0, width - 1 do
          for dy = 0, height - 1 do
            if not tile_ok(x + dx, y + dy, z) then
              good = false
              break
            end
            if blocked[(x + dx) .. ',' .. (y + dy) .. ',' .. z]
            then
              good = false
              break
            end
          end
          if not good then break end
        end
        if good then
          for _, bd in ipairs(buildings) do
            if bd.z == z and bd.x2 >= x
              and bd.x1 < x + width and bd.y2 >= y
              and bd.y1 < y + height then
              good = false
              break
            end
          end
        end
        if good and PARAMS.from_x ~= nil
          and PARAMS.from_y ~= nil and PARAMS.from_z ~= nil then
          good = dfhack.maps.canWalkBetween(
            {x = PARAMS.from_x, y = PARAMS.from_y,
             z = PARAMS.from_z},
            {x = x + math.floor(width / 2),
             y = y + math.floor(height / 2), z = z})
        end
        if good then
          local dist = math.max(
            math.abs(x + width / 2 - PARAMS.cx),
            math.abs(y + height / 2 - PARAMS.cy))
          scored[#scored + 1] = {
            pos = dfh_arr({x, y, z}), width = width,
            height = height, grass_tiles = width * height,
            dist = dist,
          }
        end
      end
    end
  end
  table.sort(scored, function(a, b)
    if a.dist ~= b.dist then return a.dist < b.dist end
    return a.pos[3] < b.pos[3]
  end)
  for i = 1, math.min(3, #scored) do
    sites[#sites + 1] = scored[i]
  end
  result = {ok = true, probe = 'grass_site', sites = sites}
end)
if not ok then
  result = {ok = false, probe = 'grass_site',
            error = tostring(err)}
end
dfh_print(result)
