-- kitchen.lua — kitchen exclusions (the cook/brew bans) as a
-- snapshot section, so the planner can see what is already
-- forbidden instead of re-firing the same exclusion every tick.
-- State lives in df.global.ui.kitchen's five parallel vectors
-- (exc_types, item_types, item_subtypes, mat_types, mat_indices),
-- 0-indexed in Lua (a `#len` loop from 1 overruns; index
-- 0..len-1). A fresh fort already holds ~110 default exclusions,
-- ALL Cook on SEEDS (item_type 52) — the vanilla seed-cooking ban;
-- zero Brew exclusions by default (verified live 2026-12-01 on the
-- scratch fort). The section carries the total, the seed-ban count,
-- and the planner-relevant PLANT rows (brewable plants, plus
-- cook bans on non-brewable crops for the seed-reserve rule,
-- R2-21 remainder3 — a ban the section cannot see re-fires
-- every tick and can never be cleared); rows carry
-- plant_brewable. Everything else is one reconciling
-- `other` count, so the section stays small however many rows the
-- fort accumulates. Prints one JSON object.
local ok, err = pcall(function()
  local k = df.global.ui.kitchen
  local n = #k.exc_types
  local seed_cook_ban = 0
  local other = 0
  local brewable = dfh_arr()
  for i = 0, n - 1 do
    local exc = k.exc_types[i]
    local itype = k.item_types[i]
    local isub = k.item_subtypes[i]
    local mtype = k.mat_types[i]
    local midx = k.mat_indices[i]
    if exc == df.kitchen_exc_type.Cook
        and itype == df.item_type.SEEDS then
      seed_cook_ban = seed_cook_ban + 1
    elseif itype == df.item_type.PLANT then
      -- A PLANT exclusion is brewable-relevant iff the plant raw
      -- defines a DRINK material (the stocks.lua rule, same raw
      -- lookup). A mat_index that reads no raw is not brewable —
      -- fail closed, it counts as `other`, never as a plant the
      -- planner should protect.
      local raw = dfh_try(function()
        return df.global.world.raws.plants.all[midx] end, nil)
      local is_brewable = false
      if raw ~= nil then
        for _, m in ipairs(raw.material) do
          if m.id == 'DRINK' then is_brewable = true; break end
        end
      end
      if raw ~= nil and (is_brewable
          or exc == df.kitchen_exc_type.Cook) then
        local etype = 'cook'
        if exc == df.kitchen_exc_type.Brew then etype = 'brew' end
        brewable[#brewable+1] = {
          plant = tostring(raw.id), type = etype,
          plant_brewable = is_brewable,
          item_type = tostring(df.item_type[itype]),
          item_subtype = isub, mat_type = mtype, mat_index = midx,
        }
      else
        other = other + 1
      end
    else
      other = other + 1
    end
  end
  result = {ok = true, section = 'kitchen',
    kitchen = {count = n, seed_cook_ban = seed_cook_ban,
               other = other, brewable = brewable}}
end)
if not ok then
  result = {ok = false, section = 'kitchen', error = tostring(err)}
end
dfh_print(result)
