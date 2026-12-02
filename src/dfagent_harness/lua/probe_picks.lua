-- probe_picks.lua — read-only pick census: every pick (WEAPON with
-- subtype PICK) in the world, with where it is and who holds it.
-- PARAMS: pick_subtype (default 7), unit_id (default 5407, the
-- region2 miner — the miner block is that fort's diagnostic).
--
-- The pick subtype is 7, NOT 6: subtype 6 is ITEM_WEAPON_CROSSBOW
-- (verified live 2026-12-02 on Udibendok: weapons[6] is CROSSBOW,
-- weapons[7] is PICK by direct raw-index read, and every subtype-6
-- item describes as a crossbow while the three subtype-7 items
-- describe as copper picks). The old "subtype 6 = PICK" came from
-- printing (i-1) over a 0-based ipairs walk of the weapon raws —
-- the same off-by-one that made spawn_pick.lua create crossbows
-- and made the region2 "no pick" premise wrong. Pass
-- pick_subtype explicitly when the caller knows better; the
-- default is the live-verified value.
-- Prints one JSON object.
local ok, err = pcall(function()
  local pick_subtype = PARAMS.pick_subtype or 7
  local in_play = {}
  for _, ip in ipairs(df.global.world.items.other.IN_PLAY) do
    in_play[ip.id] = true
  end
  local out = {weapons = {}, miner = {}}
  for _, it in ipairs(df.global.world.items.all) do
    if it:getType() == df.item_type.WEAPON
        and it:getSubtype() == pick_subtype then
      local pos = it.pos
      local holder = dfhack.items.getHolderUnit(it)
      out.weapons[#out.weapons+1] = {
        id = it.id, subtype = it:getSubtype(),
        x = pos.x, y = pos.y, z = pos.z,
        forbid = it.flags.forbid,
        in_building = it.flags.in_building,
        in_inventory = it.flags.in_inventory,
        on_ground = it.flags.on_ground,
        in_play = in_play[it.id] == true,
        holder = holder and holder.id or nil,
        holder_citizen = holder
          and dfhack.units.isCitizen(holder) or false}
    end
  end
  local miner_id = PARAMS.unit_id or 5407
  for _, u in ipairs(df.global.world.units.active) do
    if u.id == miner_id then
      for _, inv in ipairs(u.inventory) do
        local it = inv.item
        out.miner[#out.miner+1] = {type = it:getType(),
          subtype = it:getSubtype(), mode = inv.mode}
      end
      out.miner_has_job = u.job ~= nil
      out.miner_pos = {u.pos.x, u.pos.y, u.pos.z}
    end
  end
  dfh_print(out)
end)
if not ok then dfh_print({ok = false, error = tostring(err)}) end
