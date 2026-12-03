-- probe_tile.lua — read one tile's material, shape and tiletype.
-- PARAMS: x, y, z. Read-only. Prints one JSON object:
-- {ok, probe, tile, material, shape, tiletype}.
local ok, err = pcall(function()
  local x, y, z = PARAMS.x, PARAMS.y, PARAMS.z
  local b = dfhack.maps.getTileBlock(x, y, z)
  if b == nil then
    error('map block not allocated at ' .. x .. ',' .. y .. ',' .. z
      .. ' (outside the allocated map)')
  end
  local tt = b.tiletype[x % 16][y % 16]
  local attrs = df.tiletype.attrs[tt]
  dfh_print({ok = true, probe = 'tile',
             tile = dfh_arr({x, y, z}),
             material = tostring(df.tiletype_material[
               attrs.material]),
             shape = tostring(df.tiletype_shape[attrs.shape]),
             tiletype = tostring(df.tiletype[tt])})
end)
if not ok then dfh_print({ok = false, probe = 'tile',
                          error = tostring(err)}) end
