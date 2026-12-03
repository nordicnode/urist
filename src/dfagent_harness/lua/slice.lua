-- slice.lua — text map of a rectangle on one z-level (the agent's eyes).
-- World-model design §3.4. PARAMS: x0,y0,z,x1,y1,layer.
-- Layers: terrain (default), water, designations, buildings, units.
-- The alphabet (ASCII only): '#' wall, '.' floor, ',' pebbles, '_' ramp,
-- '<' up-stair, '>' down-stair, 'X' up/down stair, '+' closed door,
-- '=' bridge, '"' grate, '^' trap, '~' water, '!' magma, 'T' tree,
-- '*' shrub/plant, 'o' boulder/loose stone, 'B' building, 'D' dig
-- designation, 'S' smoothed/engraved, ' ' open air / hidden tile.
-- Hidden tiles render blank (no seeing through unrevealed rock) and
-- are counted in the summary. Prints one JSON object.
local ok, err = pcall(function()
  local t0 = os.clock()
  local m = df.global.world.map
  local x0, y0, z = PARAMS.x0, PARAMS.y0, PARAMS.z
  local x1, y1 = PARAMS.x1, PARAMS.y1
  local layer = PARAMS.layer or 'terrain'
  if x0 < 0 or y0 < 0 or x1 >= m.x_count or y1 >= m.y_count
    or z < 0 or z >= m.z_count or x1 < x0 or y1 < y0 then
    result = {ok = false, slice = 'bounds',
      error = 'rect out of map bounds'}
    return
  end
  local valid_layers = {terrain = true, water = true,
    designations = true, buildings = true, units = true}
  if not valid_layers[layer] then
    result = {ok = false, slice = 'layer',
      error = 'unknown layer: ' .. tostring(layer)}
    return
  end
  -- Plants in the rect (trees vs shrubs), by position.
  local plants = {}
  for _, p in ipairs(df.global.world.plants.all) do
    if p.pos.z == z and p.pos.x >= x0 and p.pos.x <= x1
      and p.pos.y >= y0 and p.pos.y <= y1 then
      plants[p.pos.x .. ',' .. p.pos.y] = p.flags.is_shrub and '*' or 'T'
    end
  end
  -- Buildings in the rect (footprint by bbox overlap).
  local buildings = {}
  for _, bd in ipairs(df.global.world.buildings.all) do
    if bd.z == z and bd.x2 >= x0 and bd.x1 <= x1
      and bd.y2 >= y0 and bd.y1 <= y1 then
      local btype = tostring(df.building_type[bd:getType()])
      for x = math.max(bd.x1, x0), math.min(bd.x2, x1) do
        for y = math.max(bd.y1, y0), math.min(bd.y2, y1) do
          buildings[x .. ',' .. y] = btype .. ' #' .. bd.id
        end
      end
    end
  end
  -- Units in the rect (active units only). Citizens read 'd'; other
  -- units read 'u' here — the Python side refines the class (it has
  -- the full unit records from observe).
  local units = {}
  for _, u in ipairs(df.global.world.units.active) do
    if u.pos.z == z and u.pos.x >= x0 and u.pos.x <= x1
      and u.pos.y >= y0 and u.pos.y <= y1 then
      local is_citizen = false
      pcall(function() is_citizen = dfhack.units.isCitizen(u) end)
      local name = dfhack.TranslateName(
        dfhack.units.getVisibleName(u))
      if name == '' then
        name = dfhack.units.getRaceName(u) or 'unit'
      end
      units[u.pos.x .. ',' .. u.pos.y] = {
        char = is_citizen and 'd' or 'u', id = u.id, name = name}
    end
  end
  -- Glyph for one tile's shape/material, cached by tiletype number
  -- (the attrs + enum + tostring chain per tile is the slow part).
  local glyph_cache = {}
  local function shape_glyph(tt)
    local g = glyph_cache[tt]
    if g then return g end
    local attrs = df.tiletype.attrs[tt]
    local shape = tostring(df.tiletype_shape[attrs.shape])
    if shape == 'WALL' then g = '#'
    elseif shape == 'FLOOR' then g = '.'
    elseif shape == 'PEBBLES' then g = ','
    elseif shape == 'RAMP' then g = '_'
    elseif shape == 'STAIR_UP' then g = '<'
    elseif shape == 'STAIR_DOWN' then g = '>'
    elseif shape == 'STAIR_UPDOWN' then g = 'X'
    elseif shape == 'BROOK_BED' then g = '.'
    elseif shape == 'BROOK_TOP' then g = '~'
    elseif shape == 'FORTIFICATION' then g = '#'
    elseif shape == 'BOULDER' then g = 'o'
    elseif shape == 'TREE' then g = 'T'
    elseif shape == 'SHRUB' then g = '*'
    elseif shape == 'SAPLING' then g = '*'
    else g = '#' end
    glyph_cache[tt] = g
    return g
  end
  local grid = dfh_arr()
  local counts = {}
  local hidden = 0
  local function bump(g)
    counts[g] = (counts[g] or 0) + 1
  end
  -- Block cache: one getTileBlock per 16x16 block, not per tile.
  -- Keyed by (bx, by, z) so the adjacent-level counts below can
  -- reuse the same helper.
  local cur_bx, cur_by, cur_bz, cur_b = nil, nil, nil, nil
  local function block_at(x, y, zz)
    local bx, by = x // 16, y // 16
    if bx ~= cur_bx or by ~= cur_by or zz ~= cur_bz then
      cur_bx, cur_by, cur_bz = bx, by, zz
      cur_b = dfhack.maps.getTileBlock(bx * 16, by * 16, zz)
    end
    return cur_b
  end
  -- Coarse class counts for one z-level over the rect (the level
  -- above / below the slice): open = open space — a dwarf can
  -- stand there (floor, pebbles, brook bed, ramp, stair) or it is
  -- open air (EMPTY: the sky above the surface counts as open,
  -- not solid — 2026-12-02: the "above" counts read all-solid
  -- over open ground before EMPTY was counted); solid = wall,
  -- fortification, boulder, tree, shrub, sapling; water / magma by
  -- flow_size; hidden tiles counted separately. The agent needs to
  -- know what is directly above and below before it digs.
  local function count_level(zz)
    if zz < 0 or zz >= m.z_count then return nil end
    local c = {z = zz, open = 0, solid = 0, water = 0,
               magma = 0, hidden = 0}
    for y = y0, y1 do
      for x = x0, x1 do
        local b = block_at(x, y, zz)
        local lx, ly = x % 16, y % 16
        -- Unallocated block: no tile to read; count it hidden
        -- (unseen, unusable), never as open or solid.
        local d = b and b.designation[lx][ly] or nil
        if d == nil or d.hidden then
          c.hidden = c.hidden + 1
        elseif d.flow_size > 0 then
          if d.liquid_type then c.magma = c.magma + 1
          else c.water = c.water + 1 end
        else
          local tt = b.tiletype[lx][ly]
          local shape = tostring(df.tiletype_shape[
            df.tiletype.attrs[tt].shape])
          if shape == 'FLOOR' or shape == 'PEBBLES'
            or shape == 'BROOK_BED' or shape == 'RAMP'
            or shape == 'STAIR_UP' or shape == 'STAIR_DOWN'
            or shape == 'STAIR_UPDOWN' or shape == 'EMPTY' then
            c.open = c.open + 1
          else
            c.solid = c.solid + 1
          end
        end
      end
    end
    return c
  end
  for y = y0, y1 do
    local row = {}
    for x = x0, x1 do
      local key = x .. ',' .. y
      local b = block_at(x, y, z)
      local lx, ly = x % 16, y % 16
      -- Unallocated block: blank, counted hidden (same as
      -- an unrevealed tile).
      local d = b and b.designation[lx][ly] or nil
      local g
      if d == nil or d.hidden then
        g = ' '
        hidden = hidden + 1
      elseif layer == 'water' then
        if d.flow_size > 0 then
          g = d.liquid_type and '!' or '~'
        else
          g = ' '
        end
      elseif layer == 'designations' then
        if d.dig ~= 0 then g = 'D'
        elseif d.smooth ~= 0 then g = 'S'
        else g = ' ' end
      elseif layer == 'buildings' then
        g = buildings[key] and 'B' or ' '
      else
        -- terrain / units: water and magma first, then the tile.
        if d.flow_size > 0 then
          g = d.liquid_type and '!' or '~'
        elseif plants[key] then
          g = plants[key]
        elseif buildings[key] then
          g = 'B'
        else
          local tt = b.tiletype[lx][ly]
          g = shape_glyph(tt)
        end
        if layer == 'units' and units[key] then
          g = units[key].char
        end
      end
      row[#row + 1] = g
      bump(g)
    end
    grid[#grid + 1] = table.concat(row)
  end
  -- Markers: units and buildings of interest in the rect.
  local markers = dfh_arr()
  for key, u in pairs(units) do
    local x, y = key:match('^(%d+),(%d+)$')
    markers[#markers + 1] = {char = u.char, x = tonumber(x),
      y = tonumber(y), what = u.name .. ' (unit #' .. u.id .. ')'}
  end
  local seen_b = {}
  for key, btype in pairs(buildings) do
    if not seen_b[btype] then
      seen_b[btype] = true
      local x, y = key:match('^(%d+),(%d+)$')
      markers[#markers + 1] = {char = 'B', x = tonumber(x),
        y = tonumber(y), what = btype}
    end
  end
  local count_list = dfh_arr()
  for g, n in pairs(counts) do
    count_list[#count_list + 1] = {glyph = g, count = n}
  end
  table.sort(count_list, function(a, b) return a.count > b.count end)
  result = {ok = true, slice = {
    bbox = {x0 = x0, y0 = y0, z = z, x1 = x1, y1 = y1},
    layer = layer,
    grid = grid,
    markers = markers,
    counts = count_list,
    hidden = hidden,
    above = count_level(z + 1),
    below = count_level(z - 1),
    cost_ms = math.floor((os.clock() - t0) * 1000),
  }}
end)
if not ok then
  result = {ok = false, slice = 'render', error = tostring(err)}
end
dfh_print(result)
