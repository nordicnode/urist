-- probe_logs.lua — where are the logs, and can a dwarf walk to them?
-- For each WOOD material: count, in_building/in_job split, up to 3
-- sample positions, and canWalkBetween from the carpenter centre
-- (the fort interior proxy) to each sample. Also citizen positions,
-- the wagon position, and walkability carpenter -> wagon and
-- carpenter -> surface above the fort.
-- Read-only. Prints one JSON object.
local ok, err = pcall(function()
  local carp = nil
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.Workshop
      and b:getSubtype() == df.workshop_type.Carpenters then
      carp = b
      break
    end
  end
  local from = nil
  if carp ~= nil then
    from = {x = carp.centerx, y = carp.centery, z = carp.z}
  end
  local citizens = dfh_arr()
  for _, u in ipairs(df.global.world.units.active) do
    if dfhack.units.isCitizen(u) then
      citizens[#citizens+1] = {id = u.id,
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z})}
      if #citizens >= 7 then break end
    end
  end
  local wagon = nil
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.Wagon then
      wagon = {x = b.centerx, y = b.centery, z = b.z}
      break
    end
  end
  local by_mat = {}
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if it:getType() == df.item_type.WOOD then
      local dec = dfhack.matinfo.decode(it:getMaterial(),
        it:getMaterialIndex())
      local tok = dfh_try(function()
        return dfhack.matinfo.getToken(dec) end, 'UNKNOWN')
      local e = by_mat[tok]
      if e == nil then
        e = {material = tok, total = 0, in_building = 0,
             in_job = 0, on_ground = 0, samples = dfh_arr()}
        by_mat[tok] = e
      end
      e.total = e.total + 1
      if it.flags.in_building then e.in_building = e.in_building + 1 end
      if it.flags.in_job then e.in_job = e.in_job + 1 end
      if it.flags.on_ground then e.on_ground = e.on_ground + 1 end
      if #e.samples < 3 then
        e.samples[#e.samples+1] = dfh_arr(
          {it.pos.x, it.pos.y, it.pos.z})
      end
    end
  end
  local mats = dfh_arr()
  for _, e in pairs(by_mat) do
    e.walk = dfh_arr()
    if from ~= nil then
      for _, s in ipairs(e.samples) do
        local w = dfh_try(function()
          return dfhack.maps.canWalkBetween(from,
            {x = s[1], y = s[2], z = s[3]}) end, nil)
        e.walk[#e.walk+1] = w
      end
    end
    mats[#mats+1] = e
  end
  table.sort(mats, function(a, b) return a.total > b.total end)
  local walk_wagon = nil
  if from ~= nil and wagon ~= nil then
    walk_wagon = dfh_try(function()
      return dfhack.maps.canWalkBetween(from, wagon) end, nil)
  end
  local walk_surface = nil
  if from ~= nil then
    walk_surface = dfh_try(function()
      return dfhack.maps.canWalkBetween(from,
        {x = from.x, y = from.y, z = from.z + 2}) end, nil)
  end
  result = {ok = true, probe = 'logs',
    carpenter = from, citizens = citizens, wagon = wagon,
    walk_to_wagon = walk_wagon, walk_to_surface_above = walk_surface,
    materials = mats}
end)
if not ok then
  result = {ok = false, probe = 'logs', error = tostring(err)}
end
dfh_print(result)
