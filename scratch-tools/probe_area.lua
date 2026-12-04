-- probe_area.lua — ASCII map of tile shapes over a rect, one z.
-- PARAMS: x0,y0,x1,y1,z. W=wall, .=floor/pebbles, r=ramp, s=stair,
-- o=open space, T=tree/plant, ?=other. Also lists buildings in rect.
local ok, err = pcall(function()
  local rows = dfh_arr()
  for y = PARAMS.y0, PARAMS.y1 do
    local row = ''
    for x = PARAMS.x0, PARAMS.x1 do
      local b = dfhack.maps.getTileBlock(x, y, PARAMS.z)
      local c = '?'
      if b ~= nil then
        local tt = b.tiletype[x % 16][y % 16]
        local shape = tostring(
          df.tiletype_shape[df.tiletype.attrs[tt].shape])
        if shape == 'WALL' then c = 'W'
        elseif shape == 'FLOOR' or shape == 'PEBBLES' then c = '.'
        elseif shape == 'RAMP' then c = 'r'
        elseif shape == 'STAIR_UP' or shape == 'STAIR_DOWN'
          or shape == 'STAIR_UPDOWN' then c = 's'
        elseif shape == 'OPEN' then c = 'o'
        elseif shape == 'TREE' then c = 'T'
        else c = string.sub(shape, 1, 1) end
      end
      row = row .. c
    end
    rows[#rows+1] = row
  end
  local blds = dfh_arr()
  for _, b in ipairs(df.global.world.buildings.all) do
    if b.z == PARAMS.z and b.x2 >= PARAMS.x0 and b.x1 <= PARAMS.x1
      and b.y2 >= PARAMS.y0 and b.y1 <= PARAMS.y1 then
      blds[#blds+1] = {id = b.id,
        type = tostring(df.building_type[b:getType()]),
        x1 = b.x1, y1 = b.y1, x2 = b.x2, y2 = b.y2}
    end
  end
  result = {ok = true, probe = 'area', rows = rows,
    buildings = blds}
end)
if not ok then
  result = {ok = false, probe = 'area', error = tostring(err)}
end
dfh_print(result)
