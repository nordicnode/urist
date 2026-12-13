-- act_wall.lua — place a constructed wall on one tile, or
-- check a wall tile's state.
-- Why: the sealable shelter's doorway flanks must be solid.
-- When the §5 room was dug around the doorway first, a flank
-- tile is open floor and hostiles walk around the door; a
-- constructed wall closes it (verified live 2026-12-12:
-- constructBuilding Construction/Wall with a WOOD material,
-- ConstructBuilding job, tile ends ConstructedPillar and the
-- building struct is gone).
-- PARAMS place: x, y, z. Material: nearest unforbidden,
-- unreserved WOOD / BOULDER / BLOCKS item (its mat_type /
-- mat_index is the construction filter — without an explicit
-- material constructBuilding can create an unworkable job).
-- PARAMS check: x, y, z -> {shape, constructed} where
-- constructed means the tile is a constructed wall/pillar.
-- Prints JSON.
local ok, err = pcall(function()
  local x, y, z = PARAMS.x, PARAMS.y, PARAMS.z
  for _, v in ipairs({x, y, z}) do
    if type(v) ~= "number" or math.floor(v) ~= v then
      result = {ok = false, kind = "precondition",
                error = "pos: want 3 ints (x,y,z)"}
      return
    end
  end
  local blk = dfhack.maps.getTileBlock(x, y, z)
  if blk == nil then
    result = {ok = false, kind = "precondition",
              error = "no map block at that tile"}
    return
  end
  local shape = df.tiletype[blk.tiletype[x % 16][y % 16]]
  if PARAMS.mode == "remove" then
    for _, d in ipairs({{0,0},{1,0},{-1,0},{0,1},{0,-1}}) do
      local nb = dfhack.maps.getTileBlock(x + d[1], y + d[2], z)
      if nb then
        nb.designation[(x + d[1]) % 16][(y + d[2]) % 16]
          .traffic = 0
      end
    end
    if shape ~= "ConstructedWall"
        and shape ~= "ConstructedPillar"
        and shape ~= "ConstructedFortification" then
      result = {ok = true, already = true, shape = shape}
      return
    end
    local designated = dfhack.constructions.designateRemove(
      x, y, z)
    result = {ok = true, designated = designated,
              shape = shape}
    return
  end
  if PARAMS.mode == "check" then
    -- A creature standing on the site suspends the
    -- ConstructBuilding job ("Creature occupying site",
    -- live 2026-12-13: idle citizens in the 3x3 shelter
    -- room stood on the wall tile and the seal never
    -- built). Clear the suspension on every poll; with
    -- the tile traffic-restricted (place mode) occupants
    -- drift off and the job lands.
    for _, b in ipairs(df.global.world.buildings.all) do
      if b:getType() == df.building_type.Construction
          and b.x1 == x and b.y1 == y and b.z == z then
        for _, j in ipairs(b.jobs) do
          j.flags.suspend = false
        end
      end
    end
    result = {ok = true, shape = shape,
              constructed = shape == "ConstructedWall"
                or shape == "ConstructedPillar"
                or shape == "ConstructedFortification"}
    return
  end
  if shape == "ConstructedWall" or shape == "ConstructedPillar" then
    result = {ok = true, already = true, shape = shape}
    return
  end
  -- Keep idle citizens off the site (see check mode):
  -- restrict the tile and its orthogonal neighbours.
  -- Restricting only the tile left occupants standing on
  -- it for >120 s in one live run; the cross cleared the
  -- doorway column and the wall built within ~300 ticks.
  for _, d in ipairs({{0,0},{1,0},{-1,0},{0,1},{0,-1}}) do
    local nb = dfhack.maps.getTileBlock(x + d[1], y + d[2], z)
    if nb then
      nb.designation[(x + d[1]) % 16][(y + d[2]) % 16]
        .traffic = 3
    end
  end
  -- A wall construction already placed here: report it, do
  -- not stack a second one.
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.Construction
        and b.x1 == x and b.y1 == y and b.z == z then
      result = {ok = true, already = true, building_id = b.id,
                shape = shape}
      return
    end
  end
  local best, best_d
  for _, it in ipairs(df.global.world.items.all) do
    local t = df.item_type[it:getType()]
    if (t == "WOOD" or t == "BOULDER" or t == "BLOCKS")
        and not it.flags.forbid and not it.flags.in_building
        and not it.flags.in_job then
      local d = math.abs(it.pos.x - x) + math.abs(it.pos.y - y)
        + 10 * math.abs(it.pos.z - z)
      if best == nil or d < best_d then
        best, best_d = it, d
      end
    end
  end
  if best == nil then
    result = {ok = false, kind = "precondition",
              error = "no accessible wood/boulder/block "
                .. "to build the wall from"}
    return
  end
  local b, berr = dfhack.buildings.constructBuilding{
    pos = {x = x, y = y, z = z},
    type = df.building_type.Construction,
    subtype = df.construction_type.Wall,
    width = 1, height = 1,
    material = {mat_type = best.mat_type,
                mat_index = best.mat_index},
  }
  if not b then
    result = {ok = false, kind = "precondition",
              error = tostring(berr or "constructBuilding failed")}
    return
  end
  result = {ok = true, building_id = b.id, shape = shape,
            material_item = best.id,
            material_type = df.item_type[best:getType()]}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
