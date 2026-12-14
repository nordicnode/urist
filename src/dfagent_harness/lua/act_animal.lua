-- act_animal.lua — animal handling writes (R2-21).
-- PARAMS: op, unit_id, building_id (assign), enable (mark).
--   assign_pasture: put a tame animal in a pen/pasture civzone.
--     The assignment is TWO writes (masspit.rb precedent, live
--     2026-12-12): the zone's assigned_units gains the unit id
--     AND the unit gains a BuildingCivzoneAssigned general ref
--     naming the zone. Either alone is not an assignment the
--     game acts on. Any previous pasture assignment is removed
--     first (an animal has one pasture).
--   unassign_pasture: remove both halves.
--   mark_slaughter: set/clear flags2.slaughter (animal-control
--     .lua precedent). A pet (owned) animal is refused: the game
--     does not slaughter pets. Marking only designates; a
--     SlaughterAnimal job at a butcher's shop does the work.
--   mark_gelding: set/clear flags3.marked_for_gelding
--     (R2-21 remainder). Males only, not already gelded; the
--     GeldAnimal job at a farmer's workshop does the work and
--     sets flags3.gelded (sterile, calmer, more meat).
-- Every op validates before writing and reads back after.
-- Prints one JSON object; refusals carry kind='precondition'.
local function refuse(msg)
  result = {ok = false, kind = 'precondition', error = msg}
end
local ok, err = pcall(function()
  local u = df.unit.find(PARAMS.unit_id)
  if u == nil then
    refuse('no unit with id ' .. tostring(PARAMS.unit_id))
    return
  end
  local is_an = dfh_try(function()
    return dfhack.units.isAnimal(u) end, false)
  local is_tame = is_an and dfh_try(function()
    return dfhack.units.isTame(u) end, false)
  if not (is_an and is_tame) then
    refuse('unit ' .. u.id .. ' is not a tame animal')
    return
  end
  local race = df.global.world.raws.creatures.all[u.race]
    .creature_id
  local function clear_assignment()
    for _, b in ipairs(df.global.world.buildings.all) do
      if b:getType() == df.building_type.Civzone then
        for i = #b.assigned_units - 1, 0, -1 do
          if b.assigned_units[i] == u.id then
            b.assigned_units:erase(i)
          end
        end
      end
    end
    for i = #u.general_refs - 1, 0, -1 do
      if u.general_refs[i]:getType()
          == df.general_ref_type.BUILDING_CIVZONE_ASSIGNED then
        u.general_refs:erase(i)
      end
    end
  end
  local function read_assignment()
    local listed, ref = nil, nil
    for _, b in ipairs(df.global.world.buildings.all) do
      if b:getType() == df.building_type.Civzone then
        for _, uid in ipairs(b.assigned_units) do
          if uid == u.id then listed = b.id end
        end
      end
    end
    for _, r in ipairs(u.general_refs) do
      if r:getType()
          == df.general_ref_type.BUILDING_CIVZONE_ASSIGNED then
        ref = r.building_id
      end
    end
    return listed, ref
  end
  if PARAMS.op == 'assign_pasture' then
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      refuse('no building with id '
        .. tostring(PARAMS.building_id))
      return
    end
    if b:getType() ~= df.building_type.Civzone
        or not dfh_try(function()
          return b.zone_flags.pen_pasture end, false) then
      refuse('building ' .. b.id .. ' is not a pen/pasture zone'
        .. ' (create one with create_zone zone_type=pen_pasture)')
      return
    end
    if not dfh_try(function()
        return b.zone_flags.active end, false) then
      refuse('pasture zone ' .. b.id .. ' is not active')
      return
    end
    local before_listed, before_ref = read_assignment()
    clear_assignment()
    b.assigned_units:insert('#', u.id)
    local ref = df.general_ref_building_civzone_assignedst:new()
    ref.building_id = b.id
    u.general_refs:insert('#', ref)
    local listed, ref_id = read_assignment()
    if listed ~= b.id or ref_id ~= b.id then
      result = {ok = false, kind = 'verification',
        error = 'pasture assignment read-back mismatch: listed='
          .. tostring(listed) .. ' ref=' .. tostring(ref_id)
          .. ' want ' .. b.id}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, building_id = b.id,
      before_pasture = before_ref or before_listed,
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      zone_pos = dfh_arr({b.x1, b.y1, b.z}),
      zone_tiles = (b.x2 - b.x1 + 1) * (b.y2 - b.y1 + 1)}
  elseif PARAMS.op == 'unassign_pasture' then
    local before_listed, before_ref = read_assignment()
    clear_assignment()
    local listed, ref_id = read_assignment()
    if listed ~= nil or ref_id ~= nil then
      result = {ok = false, kind = 'verification',
        error = 'unassign read-back still assigned: listed='
          .. tostring(listed) .. ' ref=' .. tostring(ref_id)}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race,
      before_pasture = before_ref or before_listed}
  elseif PARAMS.op == 'mark_slaughter' then
    local enable = PARAMS.enable == true
    if enable then
      for _, other in ipairs(df.global.world.units.active) do
        local pet = dfh_try(function()
          return other.relationship_ids.Pet end, nil)
        if pet == u.id then
          refuse(race .. ' ' .. u.id .. ' is the pet of unit '
            .. other.id .. '; pets cannot be slaughtered')
          return
        end
      end
    end
    local before = u.flags2.slaughter == true
    u.flags2.slaughter = enable
    if (u.flags2.slaughter == true) ~= enable then
      result = {ok = false, kind = 'verification',
        error = 'slaughter flag read-back mismatch'}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, before = before, marked = enable}
  elseif PARAMS.op == 'mark_gelding' then
    local enable = PARAMS.enable == true
    if enable and u.sex ~= 1 then
      refuse(race .. ' ' .. u.id
        .. ' is female; only males are gelded')
      return
    end
    if enable and u.flags3.gelded then
      refuse(race .. ' ' .. u.id .. ' is already gelded')
      return
    end
    local before = u.flags3.marked_for_gelding == true
    u.flags3.marked_for_gelding = enable
    if (u.flags3.marked_for_gelding == true) ~= enable then
      result = {ok = false, kind = 'verification',
        error = 'gelding flag read-back mismatch'}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, before = before, marked = enable,
      gelded = u.flags3.gelded == true}
  else
    refuse('unknown animal op ' .. tostring(PARAMS.op))
  end
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
