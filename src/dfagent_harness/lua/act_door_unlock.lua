-- act_door_unlock.lua — unlock one built door (military-invasion-response).
-- PARAMS: building_id (int, the df.building id).
-- The mirror of act_door_lock.lua: ONE write clearing
-- building_doorst.door_flags.forbidden (the same field the
-- game's own "Forbid Passage" button clears; the wiki Door
-- page: Forbidden "locks or unlocks the door to (most) all
-- creatures"). No dwarf labor, no job, no designation: the
-- write lands the moment the Lua runs. This is the stand-down
-- half of the invasion seal: the planner locks doors when a
-- hostile closes in and unlocks the doors it locked once the
-- map is clear, so a seal never strands the fort behind locked
-- doors. A locked door stops most creatures, not all — but an
-- UNLOCKED door stops nothing, so unlock_door is only ever
-- issued by the stand-down path (or the model after a sweep
-- confirms no hostiles remain), never while a threat is on
-- the map. The write is verified by read-back: forbidden must
-- read false. Unlike the lock, the door need not read closed:
-- unlocking an open door is fine, it just becomes passable.
-- A captured door is refused before writing anything (its
-- lock setting cannot change until a dwarf retakes it).
-- Idempotent: unlocking an already-unlocked door succeeds
-- without writing.
-- Prints one JSON object.
local ok, err = pcall(function()
  local bid = PARAMS.building_id
  if type(bid) ~= 'number' or math.floor(bid) ~= bid or bid < 0 then
    result = {ok = false, kind = 'precondition',
      error = 'bad building_id ' .. tostring(bid)
        .. ' (want a non-negative int)'}
    return
  end
  local bldg = df.building.find(bid)
  if bldg == nil then
    result = {ok = false, kind = 'precondition',
      error = 'no building bldg_' .. tostring(bid)}
    return
  end
  local btype = tostring(df.building_type[bldg:getType()])
  if btype ~= 'Door' then
    result = {ok = false, kind = 'precondition',
      error = 'building bldg_' .. tostring(bid) .. ' is a '
        .. btype .. ', not a Door'}
    return
  end
  local flags = bldg.door_flags
  if flags == nil then
    result = {ok = false, kind = 'verification',
      error = 'building bldg_' .. tostring(bid)
        .. ' has no door_flags to read'}
    return
  end
  if flags.taken_by_invaders then
    result = {ok = false, kind = 'precondition',
      error = 'door bldg_' .. tostring(bid)
        .. ' is captured by invaders — its lock setting '
        .. 'cannot change until a dwarf retakes it'}
    return
  end
  local was_forbidden = flags.forbidden
  local already = (was_forbidden ~= true)
  if not already then
    flags.forbidden = false
  end
  -- Postcondition read-back: forbidden must read false.
  local after_forbidden = flags.forbidden
  if after_forbidden ~= false then
    result = {ok = false,
      error = 'door bldg_' .. tostring(bid) .. ' forbidden flag '
        .. 'did not clear: reads '
        .. tostring(after_forbidden)}
    return
  end
  local pos = {bldg.centerx, bldg.centery, bldg.z}
  result = {ok = true, action = 'door-unlock', building_id = bid,
    forbidden = false, was_forbidden = was_forbidden,
    already = already,
    operated_by_mechanisms = flags.operated_by_mechanisms,
    pos = dfh_arr(pos)}
end)
if not ok then
  result = {ok = false, action = 'door-unlock', error = tostring(err)}
end
dfh_print(result)
