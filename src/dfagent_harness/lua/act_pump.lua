-- act_pump.lua — place a ScrewPump / set manual operation.
-- Build PARAMS: mode='build', x,y,z (INPUT tile), direction
-- (flow direction name), mat_type, mat_index (the BLOCK's
-- material filter, act_well.lua precedent). DFHack names the
-- orientation by where fluid comes FROM: flow east is
-- FromWest. Footprint is 2x1 (width 2 for east/west flow,
-- height 2 for north/south); pos is the footprint corner
-- constructBuilding anchors on — for east/west flow the
-- west tile, for north/south the north tile — so the anchor
-- is computed from the input tile here, never trusted from
-- the caller. Site/component verification is Python-side
-- before this runs (probe_pump_site.lua + probe_material.lua).
-- Operate PARAMS: mode='operate', building_id, manual (bool)
-- — sets building_screw_pumpst.pump_manually; the game then
-- posts OperatePump jobs for OPERATE_PUMP dwarves. Read-back
-- of the flag is returned; water movement is verified by
-- the caller re-reading depths, never claimed here.
-- Prints one JSON object.
local ok, err = pcall(function()
  if PARAMS.mode == 'operate' then
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      result = {ok = false, action = 'operate-pump',
        error = 'no building #' .. tostring(PARAMS.building_id)}
      return
    end
    if b:getType() ~= df.building_type.ScrewPump then
      result = {ok = false, action = 'operate-pump',
        error = 'building #' .. PARAMS.building_id .. ' is a '
          .. tostring(df.building_type[b:getType()])
          .. ', not a ScrewPump'}
      return
    end
    b.pump_manually = PARAMS.manual and true or false
    result = {ok = true, action = 'operate-pump',
      id = b.id, pump_manually = b.pump_manually,
      direction = tostring(df.screw_pump_direction[b.direction])}
    return
  end
  local FROM = {east = df.screw_pump_direction.FromWest,
                west = df.screw_pump_direction.FromEast,
                south = df.screw_pump_direction.FromNorth,
                north = df.screw_pump_direction.FromSouth}
  local dir = FROM[PARAMS.direction]
  if dir == nil then
    result = {ok = false, action = 'build-pump',
      error = 'unknown direction ' .. tostring(PARAMS.direction)}
    return
  end
  -- Anchor (footprint corner) from the input tile: flow east
  -- input is the west tile (anchor = input); flow west input
  -- is the east tile (anchor = input-1x); flow south input
  -- is the north tile; flow north input is the south tile.
  local ax, ay = PARAMS.x, PARAMS.y
  local width, height = 2, 1
  if PARAMS.direction == 'west' then ax = ax - 1
  elseif PARAMS.direction == 'south' then width, height = 1, 2
  elseif PARAMS.direction == 'north' then
    width, height = 1, 2
    ay = ay - 1
  end
  local b, berr = dfhack.buildings.constructBuilding{
    pos = {x = ax, y = ay, z = PARAMS.z},
    type = df.building_type.ScrewPump, subtype = -1,
    width = width, height = height, direction = dir,
    material = {mat_type = PARAMS.mat_type,
                mat_index = PARAMS.mat_index},
  }
  if not b then
    result = {ok = false, action = 'build-pump',
      error = tostring(berr or 'constructBuilding failed')}
    return
  end
  result = {ok = true, action = 'build-pump', id = b.id,
    x1 = b.x1, y1 = b.y1, x2 = b.x2, y2 = b.y2, z = b.z,
    direction = tostring(df.screw_pump_direction[b.direction]),
    construction_stage = b.construction_stage}
end)
if not ok then
  result = {ok = false, action = 'pump', error = tostring(err)}
end
dfh_print(result)
