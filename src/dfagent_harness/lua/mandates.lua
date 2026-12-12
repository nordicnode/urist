-- mandates.lua — the fort's mandates (noble demands).
-- Prints one JSON object: {"ok": true, "section": "mandates", ...}
-- Live shape proven 2026-12-12 (r2-16-rest, mayor export ban):
-- the mandate struct has NO id and NO flags field; fields are
-- unit (pointer), mode (int; 0 = Export, proven by the
-- NEW_MANDATE announcement "ban on certain exports" — there is
-- no df.mandate_mode enum in r8), item_type/item_subtype (ints),
-- mat_type/mat_index, amount_total/amount_remaining,
-- timeout_counter (counts once per 10 frames: counter 28 at
-- ~285 ticks after creation) / timeout_limit, punishment
-- (compound: hammerstrikes, prison_time, give_beating),
-- punish_multiple, unk4. The generic dump carries the scalars;
-- the named reads below add what a scalar dump cannot: the
-- issuing unit's id, the item type/subtype names, and the
-- punishment compound.
local ok, err = pcall(function()
  local list = dfh_arr()
  for _, m in ipairs(df.global.world.mandates) do
    local d = dfh_dump(m)
    d.unit_id = dfh_try(function() return m.unit.id end, nil)
    d.item_type_name = dfh_try(function()
      return df.item_type[m.item_type] end, nil)
    d.item_subtype_id = dfh_try(function()
      local def = dfhack.items.getSubtypeDef(
        m.item_type, m.item_subtype)
      if def == nil then return nil end
      return def.id
    end, nil)
    d.punishment = dfh_try(function()
      return {
        hammerstrikes = m.punishment.hammerstrikes,
        prison_time = m.punishment.prison_time,
        give_beating = m.punishment.give_beating,
      }
    end, nil)
    list[#list+1] = d
  end
  result = {
    ok = true, section = 'mandates',
    mandates = list,
  }
end)
if not ok then
  result = {ok = false, section = 'mandates', error = tostring(err)}
end
dfh_print(result)
