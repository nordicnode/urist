-- probe_tile_shapes.lua — read tiletype shapes + water depths for tiles.
-- PARAMS: tiles (array of [x, y, z]). Read-only. Prints one JSON
-- object: {ok, tiles: [{x, y, z, shape, depth}]}. shape is the
-- df.tiletype_shape string (FLOOR / WALL / STAIR_DOWN / ...);
-- depth is designation.flow_size (0-7, 0 when dry); an unallocated
-- block reads as shape 'unallocated', depth -1. Used by the dig
-- reachability check (a stair tile is standable, but the column
-- model reads it as 'soil'; a shallow-flooded floor is standable,
-- but the column model reads it as 'water' — both blocked a real
-- drain, R2-14) and by the drain composition (stair-site choice).
local ok, err = pcall(function()
  local out = dfh_arr()
  for i, p in ipairs(PARAMS.tiles) do
    local x, y, z = p[1], p[2], p[3]
    local b = dfhack.maps.getTileBlock(x, y, z)
    local shape = 'unallocated'
    local depth = -1
    if b ~= nil then
      local tt = b.tiletype[x % 16][y % 16]
      shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
      depth = b.designation[x % 16][y % 16].flow_size
    end
    out[#out + 1] = {x = x, y = y, z = z,
                     shape = shape, depth = depth}
  end
  dfh_print({ok = true, tiles = out})
end)
if not ok then dfh_print({ok = false, error = tostring(err)}) end
