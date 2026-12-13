-- probe_fishing.lua — is fishing a viable food route here?
-- (fishery-route track, 2026-12-12.)
--
-- The embark fort's murky pools look fishable and are not: a
-- FISH-labor dwarf at the pool generated "There is nothing to
-- catch in the central swamps." and caught nothing, because no
-- pool-biome VERMIN_FISH population exists in the embark
-- regions. Water alone is not viability. This probe reads the
-- three things that together make the route real:
--
-- * revealed, non-magma water near the centre (flow_size > 0,
--   not hidden), classified by tiletype material: POOL -> pool,
--   RIVER/BROOK -> river, OCEAN -> ocean, anything else ->
--   pool (the wiki rule: any other body of water is treated as
--   a murky pool for fishing);
-- * a dry standable shore tile (FLOOR/RAMP, no flow, revealed)
--   adjacent to that water at the water's z or one above (a
--   murky pool sits in a depression: its shore is the grass
--   floor at z+1, live 2026-12-12);
-- * a local fish population for that water kind: a
--   world.populations entry in one of the embark region_details
--   regions, surface (depth -1, cave -1), quantity in
--   1..999999 (10000001 is the domestic/civ sentinel), whose
--   creature carries VERMIN_FISH and a BIOME_<KIND>_* flag
--   matching the water kind (river water also takes
--   BIOME_LAKE_* species: river/lake fish are one pool in DF).
--
-- PARAMS: {cx,cy,cz,radius}. Scans z in cz-3..cz+1 (surface
-- water only; cavern fishing is a different, unproven route and
-- is not claimed here). Prints one JSON object:
-- {ok, water_tiles, shore_tiles, nearest_shore=[x,y,z]|absent,
--  kinds=[...], species=[{race,quantity,kinds=[...]}]}.
local ok, err = pcall(function()
  local m = df.global.world.map
  local radius = PARAMS.radius or 60
  local kind_of_mat = {
    POOL = 'pool', RIVER = 'river', BROOK = 'river',
    OCEAN = 'ocean',
  }
  local mat_cache = {}
  local shape_cache = {}
  local function tile_mat_shape(x, y, z)
    if x < 0 or y < 0 or x >= m.x_count or y >= m.y_count
      or z < 0 or z >= m.z_count then return nil, nil, nil end
    local b = dfhack.maps.getTileBlock(x, y, z)
    if b == nil then return nil, nil, nil end
    local tt = b.tiletype[x % 16][y % 16]
    local mat = mat_cache[tt]
    if mat == nil then
      mat = tostring(df.tiletype_material[
        df.tiletype.attrs[tt].material])
      mat_cache[tt] = mat
    end
    local shape = shape_cache[tt]
    if shape == nil then
      shape = tostring(df.tiletype_shape[
        df.tiletype.attrs[tt].shape])
      shape_cache[tt] = shape
    end
    return mat, shape, b.designation[x % 16][y % 16]
  end
  local water_tiles = 0
  local kinds = {}
  local shore = {}
  local shore_count = 0
  local nearest = nil
  local nearest_dist = nil
  for z = PARAMS.cz - 3, PARAMS.cz + 1 do
    for x = PARAMS.cx - radius, PARAMS.cx + radius do
      for y = PARAMS.cy - radius, PARAMS.cy + radius do
        local mat, _, d = tile_mat_shape(x, y, z)
        if d ~= nil and d.flow_size > 0 and not d.liquid_type
          and not d.hidden then
          water_tiles = water_tiles + 1
          kinds[kind_of_mat[mat] or 'pool'] = true
          for _, dd in ipairs({{1, 0}, {-1, 0}, {0, 1}, {0, -1}}) do
            for dz = 0, 1 do
              local sx, sy, sz = x + dd[1], y + dd[2], z + dz
              local _, sshape, sd = tile_mat_shape(sx, sy, sz)
              if sd ~= nil and sd.flow_size == 0
                and not sd.hidden
                and (sshape == 'FLOOR' or sshape == 'RAMP') then
                local key = sx .. ',' .. sy .. ',' .. sz
                if not shore[key] then
                  shore[key] = true
                  shore_count = shore_count + 1
                  local dist = (sx - PARAMS.cx) ^ 2
                    + (sy - PARAMS.cy) ^ 2
                  if nearest_dist == nil or dist < nearest_dist then
                    nearest_dist = dist
                    nearest = dfh_arr({sx, sy, sz})
                  end
                end
              end
            end
          end
        end
      end
    end
  end
  -- Local surface VERMIN_FISH populations matching a water kind
  -- present. Biome-flag prefixes per kind; a species row lists
  -- every present kind it can be caught from.
  local prefixes = {
    pool = {'BIOME_POOL_'}, river = {'BIOME_RIVER_', 'BIOME_LAKE_'},
    ocean = {'BIOME_OCEAN_'},
  }
  local local_pos = {}
  for _, rd in ipairs(df.global.world.world_data.region_details) do
    local_pos[rd.pos.x .. ',' .. rd.pos.y] = true
  end
  local by_race = {}
  if water_tiles > 0 then
    for _, pop in ipairs(df.global.world.populations) do
      local ref = pop.population
      if ref.depth == -1 and ref.cave_id == -1
        and pop.quantity > 0 and pop.quantity < 1000000
        and local_pos[ref.region_x .. ',' .. ref.region_y] then
        local cr = df.creature_raw.find(pop.race)
        if cr ~= nil and cr.flags.VERMIN_FISH then
          local matched = {}
          for kind in pairs(kinds) do
            for _, prefix in ipairs(prefixes[kind]) do
              for flag, on in pairs(cr.flags) do
                if on and string.sub(tostring(flag), 1, #prefix)
                    == prefix then
                  matched[kind] = true
                end
              end
            end
          end
          if next(matched) ~= nil then
            local row = by_race[cr.creature_id]
            if row == nil then
              row = {race = cr.creature_id, quantity = 0,
                     kinds_set = {}}
              by_race[cr.creature_id] = row
            end
            row.quantity = row.quantity + pop.quantity
            for kind in pairs(matched) do
              row.kinds_set[kind] = true
            end
          end
        end
      end
    end
  end
  local species = dfh_arr()
  local races = {}
  for race in pairs(by_race) do races[#races + 1] = race end
  table.sort(races)
  for _, race in ipairs(races) do
    local row = by_race[race]
    local ks = dfh_arr()
    for _, kind in ipairs({'pool', 'river', 'ocean'}) do
      if row.kinds_set[kind] then ks[#ks + 1] = kind end
    end
    species[#species + 1] = {race = race,
      quantity = row.quantity, kinds = ks}
  end
  local kind_list = dfh_arr()
  for _, kind in ipairs({'pool', 'river', 'ocean'}) do
    if kinds[kind] then kind_list[#kind_list + 1] = kind end
  end
  result = {ok = true, probe = 'fishing',
    water_tiles = water_tiles, shore_tiles = shore_count,
    nearest_shore = nearest, kinds = kind_list,
    species = species}
end)
if not ok then
  result = {ok = false, probe = 'fishing', error = tostring(err)}
end
dfh_print(result)
