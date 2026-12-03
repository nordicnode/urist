-- act_door_lock.lua — lock one built door (typed-ids-macros).
-- PARAMS: building_id (int, the df.building id).
-- The lock is ONE write: building_doorst.door_flags.forbidden
-- (bit 0 of the DoorFlags bitfield at offset 352 — the same
-- field the game's own "Forbid Passage" button sets; the wiki
-- Door page: Forbidden "locks or unlocks the door to (most)
-- all creatures"). No dwarf labor, no job, no designation:
-- the write lands the moment the Lua runs, which is what
-- makes lock_door an atomic macro instead of a multi-step
-- chain. The other DoorFlags bits are read, never written:
-- taken_by_invaders (bit 2 — a captured door's lock setting
-- cannot change, wiki Door page), operated_by_mechanisms
-- (bit 5 — lever-linked), closed (bit 4).
-- The write is verified by read-back: forbidden must read
-- true AND the door must read closed. A door propped open by
-- an item on its tile cannot lock (wiki Door page), and a
-- direct memory write would still set the forbidden bit on
-- it — so forbidden alone is not proof; the closed read-back
-- is what catches the propped case. A captured door is
-- refused before writing anything. Idempotent: locking an
-- already-locked door succeeds without writing.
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
  local was_closed = flags.closed
  local already = (was_forbidden == true)
  if not already then
    flags.forbidden = true
  end
  -- Postcondition read-back: forbidden must agree, and the
  -- door must actually be shut — a propped-open door takes
  -- the bit but stays passable.
  local after_forbidden = flags.forbidden
  local after_closed = flags.closed
  if after_forbidden ~= true then
    result = {ok = false,
      error = 'door bldg_' .. tostring(bid) .. ' forbidden flag '
        .. 'did not stick: reads '
        .. tostring(after_forbidden)}
    return
  end
  if after_closed ~= true then
    result = {ok = false,
      error = 'door bldg_' .. tostring(bid)
        .. ' is locked but propped open (an item on its tile '
        .. 'holds it open) — clear the tile and lock it again'}
    return
  end
  local pos = {bldg.centerx, bldg.centery, bldg.z}
  result = {ok = true, action = 'door-lock', building_id = bid,
    forbidden = true, was_forbidden = was_forbidden,
    was_closed = was_closed, already = already,
    operated_by_mechanisms = flags.operated_by_mechanisms,
    pos = dfh_arr(pos)}
end)
if not ok then
  result = {ok = false, action = 'door-lock', error = tostring(err)}
end
dfh_print(result)
