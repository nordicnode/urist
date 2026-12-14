-- act_zone.lua — create an activity zone (civzone) programmatically.
-- Same route as stockpiles: dfhack.buildings.constructBuilding with
-- type=Civzone and abstract=true (the docs: abstract=true is
-- "Required for stockpiles and civzones"). The zone's kind is TWO
-- parts (verified live 2026-11-26): the building's `type` field
-- must be df.civzone_type.ActivityZone (9 — constructBuilding
-- leaves it 0/Home), AND the kind flag in `zone_flags` must be set
-- (meeting_area, pen_pasture, pit_pond, hospital,
-- animal_training, fishing, garbage_dump, gather, clay, sand,
-- water_source), plus zone_flags.active = true. No construction
-- job: a civzone is abstract, it exists at once.
--
-- Registration (root-caused live 2026-12-14, hospital-zone track):
-- constructBuilding registers the building in the
-- world.buildings.other category vectors by its INITIAL type
-- (Home), so flipping `type`/flags afterwards leaves the zone
-- out of ACTIVITY_ZONE — the vector the game's zone logic
-- iterates. A lua hospital zone missing from ACTIVITY_ZONE was
-- inert: furnished, staffed, CMD appointed, supplies_needed set,
-- children linked, ANY_ZONE/ANY_HOSPITAL(-STORAGE) registered —
-- still zero StoreItemInHospital/healthcare jobs and cur_* all 0
-- over tens of thousands of ticks, while a UI-designated zone
-- beside it hauled supplies at once. Inserting the zone into
-- ACTIVITY_ZONE started supply hauling immediately. So: after
-- setting type/flags, insert into ACTIVITY_ZONE if absent.
--
-- UI defaults (full struct diff UI vs lua, live 2026-12-14,
-- every kind designated through the UI): is_room=true for ALL
-- kinds, gather_flags pick_trees/pick_shrubs/gather_fallen=true
-- for all kinds, and for hospital additionally
-- hospital.supplies_needed all true with
-- supply_recheck_timer=100. constructBuilding leaves all of
-- those false/0. Match the UI exactly.
-- PARAMS: x,y,z,width,height,zone_type (a zone_flags kind name,
-- e.g. meeting_area, pen_pasture, pit_pond, hospital)
-- [,is_pond]. A pit_pond zone with is_pond=true is a pond:
-- pit_flags.is_pond makes dwarves FillPond it with buckets
-- (live 2026-12-14); without it the zone is a pit. The pond
-- must sit over open space above the floor to be muddied — on
-- the floor itself FillPond cancels "Inappropriate building".
-- Prints JSON.
local ok, err = pcall(function()
  local zt = PARAMS.zone_type or 'meeting_area'
  local b, err2 = dfhack.buildings.constructBuilding{
    type = df.building_type.Civzone,
    pos = {x = PARAMS.x, y = PARAMS.y, z = PARAMS.z},
    width = PARAMS.width, height = PARAMS.height,
    abstract = true,
  }
  if not b then
    result = {ok = false, error = tostring(err2)}
    return
  end
  if b.zone_flags[zt] == nil then
    result = {ok = false, error = 'unknown zone kind '
      .. tostring(zt), building_id = b.id}
    return
  end
  if PARAMS.is_pond == true then
    if zt ~= 'pit_pond' then
      result = {ok = false, error = 'is_pond needs a pit_pond '
        .. 'zone, got ' .. zt, building_id = b.id}
      return
    end
    b.pit_flags.is_pond = true
  end
  b.type = df.civzone_type.ActivityZone
  b.zone_flags[zt] = true
  b.zone_flags.active = true
  b.is_room = true
  b.gather_flags.pick_trees = true
  b.gather_flags.pick_shrubs = true
  b.gather_flags.gather_fallen = true
  if zt == 'hospital' then
    for _, k in ipairs({'buckets', 'cloth', 'crutches',
        'plaster', 'soap', 'splints', 'thread'}) do
      b.hospital.supplies_needed[k] = true
    end
    b.hospital.supply_recheck_timer = 100
  end
  -- Register in ACTIVITY_ZONE (see header): constructBuilding
  -- categorized by the initial Home type, and the game iterates
  -- this vector for zone logic. Insert only if absent.
  local vec = df.global.world.buildings.other[
    df.buildings_other_id.ACTIVITY_ZONE]
  local registered = false
  for _, x in ipairs(vec) do
    if x.id == b.id then registered = true break end
  end
  if not registered then
    vec:insert('#', b)
    registered = true
  end
  dfhack.job.checkBuildingsNow()
  result = {ok = true, building_id = b.id,
    zone_type = zt, is_pond = b.pit_flags.is_pond == true,
    is_room = b.is_room == true,
    activity_zone_registered = registered,
    pos = {b.x1, b.y1, b.z},
    width = b.x2 - b.x1 + 1, height = b.y2 - b.y1 + 1}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
