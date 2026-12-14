-- probe_site.lua — is a WxH rectangle at (x,y,z) free to build on?
-- Checks: in map bounds, every tile is FLOOR or PEBBLES, no plant, no
-- unit, no overlapping building, and no stale building occupancy.
-- The occupancy check matters: dfhack.buildings.constructBuilding
-- (via Buildings::checkFreeTiles) refuses a tile whose occupancy
-- "building" flag is set, and deconstructing a building does NOT clear
-- that flag — a deconstructed workshop's (or the wagon's) tiles stay
-- unbuildable until the flag is cleared (verified live 2026-11-26:
-- (85,85) and (95,95) probe "free" here without the check yet refuse
-- placement; occupancy.building reads 2 there, 0 elsewhere). Note the
-- field is numeric, not boolean — test it as ~= 0, not "== true".
-- REACHABILITY (placement system, 2026-11-26): when PARAMS.from_x /
-- from_y / from_z are given, the rect centre must be walkable from
-- that point (dfhack.maps.canWalkBetween — the game's own
-- pathfinder; verified live: centre->shrub site True, centre->far
-- corner False, centre->deep stone False). A site with no path is
-- NOT a free site: construction suspends with "Could not find path".
-- When no from-point is given, reachable is nil (unchecked) and the
-- caller must say so explicitly — never silently hand the model an
-- unverified site.
-- FARM (2026-11-27): when PARAMS.farm is true, each tile also
-- reports its floor material (SOIL/STONE/...), its light flag and
-- its biome, and the result carries a farm summary: soil_tiles,
-- stone_tiles, mud_tiles (stone tiles carrying mud spatter —
-- material_spatter mat_type 12, live 2026-12-14; mud IS readable,
-- the designation struct just has no flag for it), light
-- ("all" = every tile lit, "dark" = none lit,
-- "mixed" = some lit), biomes (the tile biomes, as names). The
-- material/light/biome facts are what decide whether a crop can
-- grow there (wiki "Farming"): a plot needs soil or muddied
-- stone (mud_tiles counts the muddied stone; dry stone needs
-- the irrigate action before a plot can build); above-ground
-- crops need
-- all-light tiles, subterranean crops need all-dark tiles, and a
-- mixed plot will never be fully planted. The farm facts are
-- informational here — this probe never refuses on them; the
-- crop-setting action (set_farm_crop) is the one that refuses a
-- wrong-location planting, because only it knows the crop.
-- PLANT KIND (2026-12-04): a blocking plant is reported with its
-- kind - "shrub at x,y", "tree at x,y", "sapling at x,y" - never
-- the bare "plant at x,y": the old wording sent the model to
-- gather a tree/sapling and fail "no shrubs in area" (decision
-- 777). Classification is by structure (tree_info / is_shrub),
-- the same as act_plants.lua / probe_plants.lua.
-- COVER (2026-11-28): every probe also reports a cover summary
-- (outside_tiles, light_tiles, total_tiles) — the placement
-- scorer needs it for the shelter factor and for the refuse
-- open-sky gate (a refuse stockpile must be in the open sky or
-- it rots indoors). It is the same designation read the farm
-- check already does, so it costs nothing extra.
-- PARAMS: x,y,z,width,height[,from_x,from_y,from_z][,farm]. Prints one JSON object.
local ok, err = pcall(function()
  local problems = dfh_arr()
  local reachable = nil
  local farm = nil
  local cover = {outside_tiles = 0, light_tiles = 0, total_tiles = 0}
  local seen_biome = nil
  local m = df.global.world.map
  if PARAMS.x < 0 or PARAMS.y < 0
    or PARAMS.x + PARAMS.width > m.x_count
    or PARAMS.y + PARAMS.height > m.y_count
    or PARAMS.z < 0 or PARAMS.z >= m.z_count then
    problems[#problems+1] = 'site out of map bounds'
  else
    local mud = {}
    if PARAMS.farm then
      farm = {soil_tiles = 0, stone_tiles = 0, mud_tiles = 0,
              other_tiles = 0,
              light_tiles = 0, total_tiles = 0, biomes = dfh_arr()}
      seen_biome = {}
      for _, blk in ipairs(m.map_blocks) do
        if blk.map_pos.z == PARAMS.z
            and blk.map_pos.x + 15 >= PARAMS.x
            and blk.map_pos.x < PARAMS.x + PARAMS.width
            and blk.map_pos.y + 15 >= PARAMS.y
            and blk.map_pos.y < PARAMS.y + PARAMS.height then
          for _, ev in ipairs(blk.block_events) do
            if tostring(ev._type):find('material_spatter')
                and ev.mat_type == 12 then
              for lx = 0, 15 do
                for ly = 0, 15 do
                  if ev.amount[lx][ly] > 0 then
                    mud[(blk.map_pos.x + lx) .. ','
                      .. (blk.map_pos.y + ly)] = true
                  end
                end
              end
            end
          end
        end
      end
    end
    for x = PARAMS.x, PARAMS.x + PARAMS.width - 1 do
      for y = PARAMS.y, PARAMS.y + PARAMS.height - 1 do
        local b = dfhack.maps.getTileBlock(x, y, PARAMS.z)
        if b == nil then
          -- Unallocated block: no tile exists, so the site is
          -- not free here. The tile still counts in the cover /
          -- farm totals so the ratios keep area denominators.
          problems[#problems+1] = 'tile ' .. x .. ',' .. y
            .. ' is unallocated (no map block)'
          cover.total_tiles = cover.total_tiles + 1
          if farm then farm.total_tiles = farm.total_tiles + 1 end
        else
          local tt = b.tiletype[x % 16][y % 16]
          local shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
          if shape ~= 'FLOOR' and shape ~= 'PEBBLES' then
            problems[#problems+1] = 'tile ' .. x .. ',' .. y .. ' is ' .. shape
          end
          -- occupancy.building is numeric (0 = free, 2 = occupied here);
          -- a deconstructed building leaves it set, and constructBuilding
          -- refuses the tile until it is cleared.
          if b.occupancy[x % 16][y % 16].building ~= 0 then
            problems[#problems+1] = 'tile ' .. x .. ',' .. y
              .. ' has stale building occupancy'
          end
          local des = b.designation[x % 16][y % 16]
          cover.total_tiles = cover.total_tiles + 1
          if des.outside then cover.outside_tiles = cover.outside_tiles + 1 end
          if des.light then cover.light_tiles = cover.light_tiles + 1 end
          if farm then
            farm.total_tiles = farm.total_tiles + 1
            local mat = tostring(df.tiletype_material[
              df.tiletype.attrs[tt].material])
            if mat == 'SOIL' then
              farm.soil_tiles = farm.soil_tiles + 1
            elseif mat == 'STONE' or mat == 'MINERAL' then
              farm.stone_tiles = farm.stone_tiles + 1
              if mud[x .. ',' .. y] then
                farm.mud_tiles = farm.mud_tiles + 1
              end
            else
              farm.other_tiles = farm.other_tiles + 1
            end
            if des.light then farm.light_tiles = farm.light_tiles + 1 end
            local biome = tostring(df.biome_type[des.biome])
            if not seen_biome[biome] then
              seen_biome[biome] = true
              farm.biomes[#farm.biomes+1] = biome
            end
          end
        end
      end
    end
    for _, p in ipairs(df.global.world.plants.all) do
      if p.pos.z == PARAMS.z
        and p.pos.x >= PARAMS.x and p.pos.x < PARAMS.x + PARAMS.width
        and p.pos.y >= PARAMS.y and p.pos.y < PARAMS.y + PARAMS.height then
        -- Name the kind, not just "plant": the site-fix hint can
        -- only tell the model the right clearing action (gather a
        -- shrub, chop a tree, move for a sapling) when it knows
        -- which it is. Classification is by structure, the same
        -- as act_plants.lua / probe_plants.lua: a tree has
        -- tree_info set, a shrub has is_shrub set, and a sapling
        -- has neither (found live 2026-11-25: counting a sapling
        -- as a tree set a Dig designation on a floor tile).
        local kind = 'sapling'
        if p.tree_info ~= nil then
          kind = 'tree'
        elseif p.flags.is_shrub then
          kind = 'shrub'
        end
        -- Sterile-shrub gather, 2026-12-05: a DEAD shrub
        -- (tiletype ShrubDead, special=DEAD) can never be cleared
        -- by gathering — the game never creates a GatherPlants job
        -- for it (scratch-proved: 665/665 dead shrubs never
        -- jobbed). Name it, so the site-fix hint can say "pick a
        -- different site" instead of sending the model to gather
        -- a shrub that will never yield (live: shrub 98,109,65
        -- burned two 60s timeouts). Read by special, not shape.
        -- An unallocated tile reads as not dead (fail open).
        if kind == 'shrub' then
          local b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y,
                                             p.pos.z)
          if b ~= nil then
            local tt = b.tiletype[p.pos.x % 16][p.pos.y % 16]
            if df.tiletype.attrs[tt].special
              == df.tiletype_special.DEAD then
              kind = 'dead shrub'
            end
          end
        end
        problems[#problems+1] = kind .. ' at ' .. p.pos.x .. ',' .. p.pos.y
      end
    end
    for _, u in ipairs(df.global.world.units.active) do
      if u.pos.z == PARAMS.z
        and u.pos.x >= PARAMS.x and u.pos.x < PARAMS.x + PARAMS.width
        and u.pos.y >= PARAMS.y and u.pos.y < PARAMS.y + PARAMS.height then
        problems[#problems+1] = 'unit at ' .. u.pos.x .. ',' .. u.pos.y
      end
    end
    for _, bd in ipairs(df.global.world.buildings.all) do
      -- A Civzone is abstract: furniture and workshops are
      -- built INSIDE zones by design (hospital beds in the
      -- hospital zone, live 2026-12-14 scratch: every
      -- build_furniture inside hospital zone #26 was refused
      -- 'building Civzone #26 overlaps site', so no hospital
      -- could ever be furnished). Zones never block a site.
      if bd.z == PARAMS.z
        and tostring(df.building_type[bd:getType()]) ~= 'Civzone'
        and bd.x2 >= PARAMS.x and bd.x1 < PARAMS.x + PARAMS.width
        and bd.y2 >= PARAMS.y and bd.y1 < PARAMS.y + PARAMS.height then
        problems[#problems+1] = 'building ' .. tostring(df.building_type[bd:getType()])
          .. ' #' .. bd.id .. ' overlaps site'
      end
    end
    -- Reachability: the rect centre must be walkable from the
    -- from-point (the fort centre, where dwarves stand). The
    -- centre tile is the proxy for the site: if it is walkable,
    -- the site is in the walkable region and a dwarf can reach it
    -- to construct. A shrub on the centre does not block walking
    -- (verified live), but a wall, a disconnected area, or solid
    -- stone does.
    if PARAMS.from_x ~= nil and PARAMS.from_y ~= nil
      and PARAMS.from_z ~= nil then
      local cx = PARAMS.x + math.floor(PARAMS.width / 2)
      local cy = PARAMS.y + math.floor(PARAMS.height / 2)
      reachable = dfhack.maps.canWalkBetween(
        {x = PARAMS.from_x, y = PARAMS.from_y, z = PARAMS.from_z},
        {x = cx, y = cy, z = PARAMS.z})
      if not reachable then
        problems[#problems+1] = 'no path from '
          .. PARAMS.from_x .. ',' .. PARAMS.from_y .. ',' .. PARAMS.from_z
          .. ' to site centre ' .. cx .. ',' .. cy .. ',' .. PARAMS.z
      end
    end
  end
  result = {ok = true, probe = 'site', free = #problems == 0,
    reachable = reachable, problems = problems, cover = cover}
  if farm ~= nil then
    if farm.light_tiles == farm.total_tiles then
      farm.light = 'all'
    elseif farm.light_tiles == 0 then
      farm.light = 'dark'
    else
      farm.light = 'mixed'
    end
    result.farm = farm
  end
end)
if not ok then
  result = {ok = false, probe = 'site', error = tostring(err)}
end
dfh_print(result)
