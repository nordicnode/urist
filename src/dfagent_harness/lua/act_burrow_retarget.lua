-- act_burrow_retarget.lua — move an existing burrow's tiles
-- to a new rect, in place (same id, same alert references,
-- same assigned units).
-- Why: a Shelter burrow created on the surface during a
-- siege (the only option before the underground room
-- exists) otherwise blocks the underground burrow forever:
-- create_burrow refuses duplicate names and there is no
-- delete route, so the planner read "Shelter exists" as
-- "shelter complete" while civilians confined to the camp.
-- Route: dfhack.burrows.setAssignedTile(b, pos, false) for
-- every currently assigned tile (listBlocks +
-- isAssignedBlockTile, the probe_burrows read), then true
-- for each rect tile. Validation before any write: name
-- must resolve, rect 6 ints, one z-level, in range, capped.
-- PARAMS: name (str), x0,y0,z0,x1,y1,z1 (ints).
-- Prints JSON {ok, burrow_id, name, rect, tiles, cleared}.
local ok, err = pcall(function()
  local name = PARAMS.name
  if type(name) ~= "string" or name == "" then
    result = {ok = false, kind = "precondition",
              error = "name: want a non-empty string"}
    return
  end
  local x0, y0, z0 = PARAMS.x0, PARAMS.y0, PARAMS.z0
  local x1, y1, z1 = PARAMS.x1, PARAMS.y1, PARAMS.z1
  for _, v in ipairs({x0, y0, z0, x1, y1, z1}) do
    if type(v) ~= "number" or math.floor(v) ~= v then
      result = {ok = false, kind = "precondition",
                error = "rect: want 6 ints (x0,y0,z0,x1,y1,z1)"}
      return
    end
  end
  if x0 > x1 or y0 > y1 or z0 ~= z1 then
    result = {ok = false, kind = "precondition",
              error = "rect: want x0<=x1, y0<=y1, z0==z1 "
                .. "(one z-level per call)"}
    return
  end
  local z_count = df.global.world.map.z_count
  if z0 < 0 or z0 >= z_count then
    result = {ok = false, kind = "precondition",
              error = "rect: z0 out of range 0.." .. (z_count - 1)}
    return
  end
  local n_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
  if n_tiles > 10000 then
    result = {ok = false, kind = "precondition",
              error = "rect: " .. n_tiles
                .. " tiles exceeds the 10000-tile cap"}
    return
  end
  local b = dfhack.burrows.findByName(name)
  if b == nil then
    result = {ok = false, kind = "precondition",
              error = "no burrow named " .. name}
    return
  end
  -- Collect assigned tiles first: clearing mutates the block
  -- list being iterated.
  local old = {}
  for _, blk in ipairs(dfhack.burrows.listBlocks(b)) do
    for x = 0, 15 do for y = 0, 15 do
      if dfhack.burrows.isAssignedBlockTile(b, blk, x, y) then
        old[#old + 1] = {x = blk.map_pos.x + x,
                         y = blk.map_pos.y + y,
                         z = blk.map_pos.z}
      end
    end end
  end
  for _, pos in ipairs(old) do
    dfhack.burrows.setAssignedTile(b, pos, false)
  end
  local tiles = 0
  for x = x0, x1 do
    for y = y0, y1 do
      dfhack.burrows.setAssignedTile(b, {x = x, y = y, z = z0},
                                     true)
      tiles = tiles + 1
    end
  end
  result = {ok = true, burrow_id = b.id, name = name,
            rect = dfh_arr({x0, y0, z0, x1, y1, z1}),
            tiles = tiles, cleared = #old}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
