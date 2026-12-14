-- R2-1 disclosed staging v4 (game paused, daemon loop paused):
-- drink pressure with brew blocked on barrels: forbid DRINK
-- stacks past ~15 usable units, forbid every empty BARREL,
-- forbid all WOOD (make_barrel cannot run; chop is the real
-- alternative), forbid plant food except plump helmets
-- (food 9, brewable 9 stacks). Seeds untouched.
local drink_kept, drink_forbid = 0, 0
local barrels, wood, plants = 0, 0, 0
for _, it in ipairs(df.global.world.items.all) do
  local t = it:getType()
  if t == df.item_type.DRINK and not it.flags.forbid then
    local u = it:getStackSize()
    if drink_kept + u <= 15 then
      drink_kept = drink_kept + u
    else
      it.flags.forbid = true; drink_forbid = drink_forbid + 1
    end
  elseif t == df.item_type.BARREL and not it.flags.forbid then
    local contained = dfhack.items.getContainedItems(it)
    if #contained == 0 then
      it.flags.forbid = true; barrels = barrels + 1
    end
  elseif t == df.item_type.WOOD and not it.flags.forbid then
    it.flags.forbid = true; wood = wood + 1
  elseif t == df.item_type.PLANT
      or t == df.item_type.PLANT_GROWTH then
    local mat = dfhack.matinfo.decode(it)
    local name = mat and mat:toString() or ""
    if name ~= "plump helmet plant" and not it.flags.forbid then
      it.flags.forbid = true; plants = plants + 1
    end
  end
end
print(string.format(
  "STAGED4 drink_kept=%d drink_stacks_forbidden=%d "
  .. "empty_barrels_forbidden=%d wood_forbidden=%d "
  .. "plant_stacks_forbidden=%d paused=%s",
  drink_kept, drink_forbid, barrels, wood, plants,
  tostring(df.global.pause_state)))
