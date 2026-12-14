-- R2-1 disclosed staging (game paused, daemon loop paused):
-- forbid every SEEDS item (farm plots unplantable: winter +
-- no seeds on hand, the live Zokunthob task:farm failure
-- shape) and forbid all PLANT/PLANT_GROWTH food except plump
-- helmet stacks (usable food ~9: below food_warn 15, above
-- critical 5; cook/brew/gather alternatives remain real).
-- Drink untouched (123u, M1 drink>=10 guard shape).
local seeds, plants, kept = 0, 0, 0
for _, it in ipairs(df.global.world.items.all) do
  local t = it:getType()
  if t == df.item_type.SEEDS and not it.flags.forbid then
    it.flags.forbid = true
    seeds = seeds + 1
  elseif t == df.item_type.PLANT or t == df.item_type.PLANT_GROWTH then
    local mat = dfhack.matinfo.decode(it)
    local name = mat and mat:toString() or ""
    if name == "plump helmet plant" then
      kept = kept + it:getStackSize()
    elseif not it.flags.forbid then
      it.flags.forbid = true
      plants = plants + 1
    end
  end
end
print(string.format("STAGED seeds_forbidden=%d plant_stacks_forbidden=%d plump_helmet_units_kept=%d paused=%s",
  seeds, plants, kept, tostring(df.global.pause_state)))
