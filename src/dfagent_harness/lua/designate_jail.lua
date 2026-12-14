-- designate_jail.lua — designate a built Chain/Cage as a jail
-- (R2-16). In 0.47.05 a jail cell is a restraint with BOTH
-- is_room=true (room designated from the building) AND
-- flags.justice=true (the q-menu justice toggle). Room alone
-- downgraded every staged prison sentence to a beating across
-- ten variants (r2-16-remainder); with both bits sentencing
-- assigns the restraint live (r2-16-dungeon: rope Chain #9 and
-- iron Cage #8 jailed, prison_counter serving; a wooden cage
-- with both bits still downgraded — cages must be metal, chains
-- may be rope). NOT a civzone: the dungeon zone is the 50.x
-- form. Owner untouched. Read-back: is_room, justice,
-- owner_id, and the game's room description.
-- PARAMS: building_id (a Chain or Cage building).
-- Prints one JSON object.
local ok, err = pcall(function()
  local target = nil
  for _, b in ipairs(df.global.world.buildings.all) do
    if b.id == PARAMS.building_id then target = b break end
  end
  if target == nil then
    dfh_print({ok = false, probe = 'designate_jail',
               error = 'no building #' .. tostring(PARAMS.building_id)})
    return
  end
  local tname = df.building_type[target:getType()]
  if tname ~= 'Chain' and tname ~= 'Cage' then
    dfh_print({ok = false, probe = 'designate_jail',
               error = 'building #' .. tostring(PARAMS.building_id)
                 .. ' is a ' .. tostring(tname)
                 .. ', not a Chain/Cage restraint'})
    return
  end
  local was_room = target.is_room
  local was_justice = target.flags.justice
  if target.room.extents == nil then
    target.room.extents = df.reinterpret_cast(
      df.building_extents_type, df.new('uint8_t', 9))
  end
  target.room.x = target.centerx - 1
  target.room.y = target.centery - 1
  target.room.width = 3
  target.room.height = 3
  for i = 0, 8 do target.room.extents[i] = 3 end -- 3=Interior
  target.is_room = true
  target.flags.justice = true
  dfhack.job.checkBuildingsNow()
  local desc = ''
  pcall(function()
    desc = dfhack.buildings.getRoomDescription(target) or ''
  end)
  dfh_print({ok = true, probe = 'designate_jail',
    building_id = PARAMS.building_id, type = tname,
    was_room = was_room, is_room = target.is_room,
    was_justice = was_justice, justice = target.flags.justice,
    owner_id = target.owner_id, room_desc = desc,
    room = dfh_arr({target.room.x, target.room.y,
                    target.room.width, target.room.height}),
    pos = dfh_arr({target.centerx, target.centery, target.z})})
end)
if not ok then dfh_print({ok = false, probe = 'designate_jail',
                          error = tostring(err)}) end
