-- probe_farm_plants.lua — plant objects in a farm plot's rect.
-- The farm task's success guard (2026-12-05): PlantSeeds jobs
-- completing is NOT proof a plant grew — 42 controlled jobs across
-- 2 forts, 2 seasons, 3 crops, 6 plots completed with zero plants
-- ever appearing. Only a plant OBJECT on a plot tile counts, so the
-- task reads it back here from df.global.world.plants.all before
-- reporting success.
-- PARAMS: x,y,z,width,height (the plot rect, like probe_site.lua).
-- For every plant in the rect report pos, species (raw id, via a
-- pcall-guarded lookup — a plant whose raw cannot be read reports
-- species nil, never a guessed species), grow_counter, and whether
-- it is a shrub or a tree, so the caller can tell a farm crop from
-- wild shrubs/trees/grass on the same tiles. Prints one JSON object.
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
  result = {ok = true, probe = 'farm_plants', total = #plants,
    plants = plants}
end)
if not ok then
  result = {ok = false, probe = 'farm_plants', error = tostring(err)}
end
dfh_print(result)
