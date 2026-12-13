-- probe_farm_plants.lua — growing crops in a farm plot's rect.
-- The farm task's success guard. A planted farm crop is NOT a
-- plant object: it is the SEED item contained in the plot
-- building (flags.in_building, use_mode 2) carrying grow_counter
-- (0..growdur, +1 per 100 ticks) and planting_skill — verified
-- live 2026-12-13 on Zokunthob plot #5: 8 RYE seed items in the
-- plot with grow_counter 6..99 while world.plants.all held zero
-- RYE on the rect. The old guard waited for a plant OBJECT
-- (2026-12-05: "42 controlled jobs, 0 plants"), which can never
-- appear, so task:farm could never report success even when
-- planting worked. This probe reports BOTH: plant objects in
-- the rect (wild shrubs/trees, for context) and planted seed
-- items (the actual crop). Only the latter proves planting.
-- PARAMS: x,y,z,width,height (the plot rect, like probe_site.lua).
-- Species is the raw id via a pcall-guarded lookup — an unreadable
-- raw reports species nil, never a guessed species.
-- Prints one JSON object.
local ok, err = pcall(function()
  local plants = dfh_arr()
  for _, p in ipairs(df.global.world.plants.all) do
    if p.pos.z == PARAMS.z
      and p.pos.x >= PARAMS.x
      and p.pos.x <= PARAMS.x + PARAMS.width - 1
      and p.pos.y >= PARAMS.y
      and p.pos.y <= PARAMS.y + PARAMS.height - 1 then
      local raw = nil
      local ok_raw, raw_or_err = pcall(function()
        return df.global.world.raws.plants.all[p.material]
      end)
      if ok_raw then raw = raw_or_err end
      plants[#plants+1] = {
        pos = dfh_arr({p.pos.x, p.pos.y, p.pos.z}),
        species = raw and raw.id or nil,
        grow_counter = dfh_try(function()
          return p.grow_counter end, nil),
        is_shrub = dfh_try(function()
          return p.flags.is_shrub end, nil),
        is_tree = p.tree_info ~= nil,
      }
    end
  end
  local planted = dfh_arr()
  for _, it in ipairs(df.global.world.items.other.SEEDS) do
    if it.flags.in_building
      and it.pos.z == PARAMS.z
      and it.pos.x >= PARAMS.x
      and it.pos.x <= PARAMS.x + PARAMS.width - 1
      and it.pos.y >= PARAMS.y
      and it.pos.y <= PARAMS.y + PARAMS.height - 1 then
      local species = nil
      local ok_sp, sp = pcall(function()
        local decoded = dfhack.matinfo.decode(
          it:getMaterial(), it:getMaterialIndex())
        local token = dfhack.matinfo.getToken(decoded)
        return string.match(token, '^PLANT:([^:]+):SEED$')
      end)
      if ok_sp then species = sp end
      planted[#planted+1] = {
        pos = dfh_arr({it.pos.x, it.pos.y, it.pos.z}),
        species = species,
        grow_counter = dfh_try(function()
          return it.grow_counter end, nil),
        planting_skill = dfh_try(function()
          return it.planting_skill end, nil),
      }
    end
  end
  result = {ok = true, probe = 'farm_plants', total = #plants,
    plants = plants, planted = planted,
    planted_total = #planted}
end)
if not ok then
  result = {ok = false, probe = 'farm_plants', error = tostring(err)}
end
dfh_print(result)
