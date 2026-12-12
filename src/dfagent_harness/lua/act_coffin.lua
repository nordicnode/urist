-- act_coffin.lua — enable one built coffin for burial (G1/VG-37).
-- Wiki (Coffin): a built coffin buries nobody until burial is
-- enabled for citizens and/or pets; enabling auto-assigns it to
-- the next creature in the burial queue. In 0.47.05 burial is
-- the tomb room designated from the coffin (q-menu), not the
-- 50.x tomb zone.
-- Live-verified field shape (2026-12-12 burial proof, coffin
-- building dump): burial_mode is {allow_burial, no_pets,
-- no_citizens} — NOT allow_citizens/allow_pets (the invented
-- shape failed named on first live enable). Citizen burial =
-- allow_burial true + no_citizens false; pets likewise via
-- no_pets. Every write is guarded: an absent field refuses
-- BEFORE writing, and success requires read-back.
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
      or dfh_try(function() return mode.allow_burial end,
                 nil) == nil
      or dfh_try(function() return mode.no_citizens end,
                 nil) == nil
      or dfh_try(function() return mode.no_pets end,
                 nil) == nil then
    result = {ok = false, kind = 'precondition',
      error = 'coffin #' .. tostring(bid)
        .. ' has no readable burial_mode.allow_burial/'
        .. 'no_citizens/no_pets (live shape 2026-12-12 — '
        .. 'dump the coffin struct and fix act_coffin.lua)'}
    return
  end
  local want_c = PARAMS.allow_citizens and true or false
  local want_p = PARAMS.allow_pets and true or false
  mode.allow_burial = want_c or want_p
  mode.no_citizens = not want_c
  mode.no_pets = not want_p
  -- NOT a tomb room: is_room=true on an unowned coffin
  -- BLOCKS the burial queue (live 2026-12-12: enabled +
  -- is_room, no assignment for ~7000 ticks; is_room=false,
  -- owner_id assigned to the dead citizen and the corpse
  -- hauled in within one tick advance). DFHack's own
  -- burial.lua sets only allow_burial/no_pets on unowned
  -- coffins. Clear is_room so a prior room designation
  -- cannot strand the queue.
  local room_set = dfh_try(function()
    target.is_room = false
    return target.is_room == false
  end, false)
  dfhack.job.checkBuildingsNow()
  local got_c = dfh_try(function()
    return target.burial_mode.allow_burial
      and not target.burial_mode.no_citizens end, nil)
  local got_p = dfh_try(function()
    return target.burial_mode.allow_burial
      and not target.burial_mode.no_pets end, nil)
  if got_c ~= want_c or got_p ~= want_p then
    result = {ok = false, kind = 'verification',
      error = 'coffin #' .. tostring(bid)
        .. ' burial read-back mismatch: allow_citizens='
        .. tostring(got_c) .. ' allow_pets=' .. tostring(got_p)}
    return
  end
  result = {ok = true, building_id = bid,
    allow_citizens = got_c, allow_pets = got_p,
    is_room = false, room_cleared = room_set}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
