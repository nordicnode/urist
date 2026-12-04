-- assign_office.lua — assign a chair building as an office to a unit
-- (the manager), via direct struct writes.
-- PARAMS: building_id (a Chair building), unit_id.
-- The write route (burrows.py called it UNVERIFIED): set
-- is_room=true + owner_id=unit_id on the building. Verified live
-- 2026-12-04 (smelt-ore track, scratch fort): chair #17 assigned to
-- manager Olon (5409) reads back as "Meager Office" via
-- dfhack.buildings.getRoomDescription, and the manager then
-- validated the pending orders (a SmeltOre + a MakeCharcoal order
-- dispatched within ~30 s after sitting unvalidated for days).
-- The 1x1 room the chair already occupies is enough: a meager
-- office is all the manager's validation needs.
-- Prints one JSON object with the read-back (is_room, owner_id,
-- room description).
local ok, err = pcall(function()
  local target = nil
  for _, b in ipairs(df.global.world.buildings.all) do
    if b.id == PARAMS.building_id then target = b break end
  end
  if target == nil then
    dfh_print({ok = false, probe = 'assign_office',
               error = 'no building #' .. tostring(PARAMS.building_id)})
    return
  end
  if df.building_type[target:getType()] ~= 'Chair' then
    dfh_print({ok = false, probe = 'assign_office',
               error = 'building #' .. tostring(PARAMS.building_id)
                 .. ' is not a Chair'})
    return
  end
  local unit = df.unit.find(PARAMS.unit_id)
  if unit == nil then
    dfh_print({ok = false, probe = 'assign_office',
               error = 'no unit #' .. tostring(PARAMS.unit_id)})
    return
  end
  target.is_room = true
  target.owner_id = PARAMS.unit_id
  local desc = ''
  pcall(function()
    desc = dfhack.buildings.getRoomDescription(target) or ''
  end)
  dfh_print({ok = true, probe = 'assign_office',
    building_id = PARAMS.building_id, unit_id = PARAMS.unit_id,
    is_room = target.is_room, owner_id = target.owner_id,
    room_desc = desc})
end)
if not ok then dfh_print({ok = false, probe = 'assign_office',
                          error = tostring(err)}) end
