-- R2-1 disclosed staging v2 (game paused, daemon loop paused):
-- forbid every SEEDS item (farm unplantable: winter + no seeds,
-- live task:farm failure shape) and every PLANT/PLANT_GROWTH
-- food item (usable food 0, cookable 0, brewable 0; gather/
-- butcher/fish alternatives remain real). Drink untouched.
local seeds, plants = 0, 0
for _, it in ipairs(df.global.world.items.all) do
  local t = it:getType()
  if t == df.item_type.SEEDS and not it.flags.forbid then
    it.flags.forbid = true; seeds = seeds + 1
  elseif (t == df.item_type.PLANT
      or t == df.item_type.PLANT_GROWTH)
      and not it.flags.forbid then
    it.flags.forbid = true; plants = plants + 1
  end
end
print(string.format(
  "STAGED2 seeds_forbidden=%d plant_stacks_forbidden=%d paused=%s",
  seeds, plants, tostring(df.global.pause_state)))
