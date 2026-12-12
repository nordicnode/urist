-- act_coffin.lua — enable one built coffin for burial (G1/VG-37).
-- Wiki (Coffin): a built coffin buries nobody until burial is
-- enabled for citizens and/or pets; enabling auto-assigns it to
-- the next creature in the burial queue. In 0.47.05 burial is
-- the tomb room designated from the coffin (q-menu), not the
-- 50.x tomb zone.
-- UNVERIFIED live: the field names below (burial_mode.
-- allow_citizens / allow_pets, is_room) are the df-structures
-- shape, not a live probe. Every write is guarded: an absent
-- field refuses BEFORE writing (kind=precondition, naming the
-- missing field so the live dump knows what to look for), and
-- success requires read-back of the same fields. Never a
-- silent ok.
-- PARAMS: building_id, allow_citizens, allow_pets. Prints JSON.
local ok, err = pcall(function()
  local bid = PARAMS.building_id
  local target = nil
  for _, b in ipairs(df.global.world.buildings.all) do
    if b.id == bid then target = b break end
  end
  if not target then
    result = {ok = false, kind = 'precondition',
      error = 'unknown building #' .. tostring(bid)}
    return
  end
  local tname = tostring(df.building_type[target:getType()])
  if tname ~= 'Coffin' then
    result = {ok = false, kind = 'precondition',
      error = 'building #' .. tostring(bid) .. ' is a '
        .. tname .. ', not a Coffin'}
    return
  end
  -- Probe every field before writing any of them.
  local mode = dfh_try(function() return target.burial_mode end,
                       nil)
  if mode == nil
      or dfh_try(function() return mode.allow_citizens end,
                 nil) == nil
      or dfh_try(function() return mode.allow_pets end,
                 nil) == nil then
    result = {ok = false, kind = 'precondition',
      error = 'coffin #' .. tostring(bid)
        .. ' has no readable burial_mode.allow_citizens/'
        .. 'allow_pets (UNVERIFIED 47.x tomb fields — dump '
        .. 'the coffin struct live and fix act_coffin.lua)'}
    return
  end
  local want_c = PARAMS.allow_citizens and true or false
  local want_p = PARAMS.allow_pets and true or false
  mode.allow_citizens = want_c
  mode.allow_pets = want_p
  -- Tomb room designation (47.x): is_room on the coffin
  -- building. Guarded — absent field is reported, not fatal,
  -- because burial_mode may alone drive the queue; the
  -- read-back below is the proof either way.
  local room_set = dfh_try(function()
    target.is_room = true
    return target.is_room == true
  end, false)
  dfhack.job.checkBuildingsNow()
  local got_c = dfh_try(
    function() return target.burial_mode.allow_citizens end, nil)
  local got_p = dfh_try(
    function() return target.burial_mode.allow_pets end, nil)
  if got_c ~= want_c or got_p ~= want_p then
    result = {ok = false, kind = 'verification',
      error = 'coffin #' .. tostring(bid)
        .. ' burial read-back mismatch: allow_citizens='
        .. tostring(got_c) .. ' allow_pets=' .. tostring(got_p)}
    return
  end
  result = {ok = true, building_id = bid,
    allow_citizens = got_c, allow_pets = got_p,
    is_room = room_set and true or false}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
