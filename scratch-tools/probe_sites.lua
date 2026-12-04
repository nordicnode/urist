-- probe_sites.lua — find free 3x3 (WxH) build sites in a rect.
-- PARAMS: x0,y0,x1,y1,z,width,height,from_x,from_y,from_z.
-- A site is free when every tile is FLOOR/PEBBLES, no plant, no
-- unit, no overlapping building, no stale occupancy, and the centre
-- is walkable from the from-point. Prints one JSON object.
local ok, err = pcall(function()
  local sites = dfh_arr()
  local W, H = PARAMS.width, PARAMS.height
  for x = PARAMS.x0, PARAMS.x1 - W + 1 do
    for y = PARAMS.y0, PARAMS.y1 - H + 1 do
      local good = true
      for xx = x, x + W - 1 do
        for yy = y, y + H - 1 do
          local b = dfhack.maps.getTileBlock(xx, yy, PARAMS.z)
          if b == nil then good = false break end
          local tt = b.tiletype[xx % 16][yy % 16]
          local shape = tostring(
            df.tiletype_shape[df.tiletype.attrs[tt].shape])
          if shape ~= 'FLOOR' and shape ~= 'PEBBLES' then
            good = false break end
          if b.occupancy[xx % 16][yy % 16].building ~= 0 then
            good = false break end
        end
        if not good then break end
      end
      if good then
        for _, p in ipairs(df.global.world.plants.all) do
          if p.pos.z == PARAMS.z and p.pos.x >= x
            and p.pos.x < x + W and p.pos.y >= y
            and p.pos.y < y + H then
            good = false break
          end
        end
      end
      if good then
        for _, u in ipairs(df.global.world.units.active) do
          if u.pos.z == PARAMS.z and u.pos.x >= x
            and u.pos.x < x + W and u.pos.y >= y
            and u.pos.y < y + H then
            good = false break
          end
        end
      end
      if good then
        for _, bd in ipairs(df.global.world.buildings.all) do
          if bd.z == PARAMS.z and bd.x2 >= x and bd.x1 < x + W
            and bd.y2 >= y and bd.y1 < y + H then
            good = false break
          end
        end
      end
      if good then
        local cx = x + math.floor(W / 2)
        local cy = y + math.floor(H / 2)
        local reach = dfhack.maps.canWalkBetween(
          {x = PARAMS.from_x, y = PARAMS.from_y, z = PARAMS.from_z},
          {x = cx, y = cy, z = PARAMS.z})
        if reach then
          sites[#sites+1] = {x = x, y = y, z = PARAMS.z}
          if #sites >= 12 then break end
        end
      end
    end
    if #sites >= 12 then break end
  end
  result = {ok = true, probe = 'sites', sites = sites}
end)
if not ok then
  result = {ok = false, probe = 'sites', error = tostring(err)}
end
dfh_print(result)
