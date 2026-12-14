-- act_irrigation.lua — pond-zone create/remove for the irrigate
-- action (R2-21 irrigation remainder).
-- PARAMS op='create_pond', x,y,z: construct a 1x1 civzone over
-- the open tile above one target floor tile, pit_pond + active
-- + pit_flags.is_pond (the pond flag is what makes dwarves
-- FillPond; without is_pond it is a pit). One tile at a time:
-- a multi-tile pond zone pours wherever the dwarf's edge is
-- (live 2026-12-14: a 3x3 zone muddied 6/9 tiles in ~27000
-- ticks and never reached the south row; the water spreads
-- 1/7 and evaporates, leaving mud where it flowed). Read-back
-- verified before success.
-- PARAMS op='remove_zone', building_id: deconstruct a pit_pond
-- civzone (dfhack.buildings.deconstruct, verified live on zone
-- #14) and verify it is gone. Refuses anything that is not a
-- pit_pond zone — irrigation cleanup must never delete a
-- pasture/meeting zone by a wrong id.
-- Prints one JSON object; refusals carry kind='precondition'.
local ok, err = pcall(function()
  if PARAMS.op == 'create_pond' then
    local b, berr = dfhack.buildings.constructBuilding{
      type = df.building_type.Civzone,
      pos = {x = PARAMS.x, y = PARAMS.y, z = PARAMS.z},
      width = 1, height = 1, abstract = true,
    }
    if not b then
      result = {ok = false, kind = 'precondition',
        error = 'pond zone construct failed: '
          .. tostring(berr)}
      return
    end
    b.type = df.civzone_type.ActivityZone
    b.zone_flags.pit_pond = true
    b.zone_flags.active = true
    b.pit_flags.is_pond = true
    dfhack.job.checkBuildingsNow()
    if not (b.zone_flags.pit_pond and b.zone_flags.active
        and b.pit_flags.is_pond) then
      result = {ok = false, kind = 'verification',
        error = 'pond flags did not stick on zone #' .. b.id,
        building_id = b.id}
      return
    end
    result = {ok = true, action = 'create-pond',
      building_id = b.id,
      pos = dfh_arr({b.x1, b.y1, b.z})}
  elseif PARAMS.op == 'remove_zone' then
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      result = {ok = true, action = 'remove-zone',
        building_id = PARAMS.building_id, already_gone = true}
      return
    end
    if b:getType() ~= df.building_type.Civzone
        or not b.zone_flags.pit_pond then
      result = {ok = false, kind = 'precondition',
        error = 'building #' .. tostring(PARAMS.building_id)
          .. ' is not a pit/pond zone; refusing to remove it'}
      return
    end
    dfhack.buildings.deconstruct(b)
    if df.building.find(PARAMS.building_id) ~= nil then
      result = {ok = false, kind = 'verification',
        error = 'pond zone #' .. tostring(PARAMS.building_id)
          .. ' still exists after deconstruct'}
      return
    end
    result = {ok = true, action = 'remove-zone',
      building_id = PARAMS.building_id, already_gone = false}
  else
    result = {ok = false, kind = 'precondition',
      error = 'unknown op ' .. tostring(PARAMS.op)}
  end
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
