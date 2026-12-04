-- act_build.lua — place a workshop via dfhack.buildings.constructBuilding.
-- PARAMS: type (df.building_type name, e.g. 'Workshop'),
-- subtype (e.g. 'Carpenters' — a df.workshop_type name — or
-- 'GlassFurnace', a df.furnace_type name when type is 'Furnace'),
-- x, y, z, width, height, mat_type, mat_index (EXPLICIT material
-- filter for the construction item — without it, constructBuilding
-- sometimes creates the building with mat NONE and a job that can
-- never be worked; seen live 2026-11-26 with carpenter #22).
-- (x,y,z) is the building's corner tile.
-- The building is created with a ConstructBuilding job; construction
-- itself happens on game ticks (the Python side waits for it).
-- Prints one JSON object.
local ok, err = pcall(function()
  local btype = df.building_type[PARAMS.type]
  if btype == nil then error('unknown building type: ' .. tostring(PARAMS.type)) end
  local subtype = -1
  if PARAMS.subtype ~= nil then
    -- The subtype enum depends on the building type: workshops
    -- use df.workshop_type, traps use df.trap_type (R2-13), and
    -- furnaces use df.furnace_type (R2-17: GlassFurnace is a
    -- furnace subtype, not a workshop subtype — the old
    -- workshop-only lookup errored "unknown workshop subtype"
    -- for furnaces). A subtype looked up in the wrong enum
    -- errors; the lookup must match the type.
    local enum = df.workshop_type
    if PARAMS.type == 'Trap' then enum = df.trap_type
    elseif PARAMS.type == 'Furnace' then enum = df.furnace_type end
    subtype = enum[PARAMS.subtype]
    if subtype == nil then
      error('unknown subtype for ' .. tostring(PARAMS.type) .. ': '
            .. tostring(PARAMS.subtype))
    end
  end
  local b, berr = dfhack.buildings.constructBuilding{
    pos = {x = PARAMS.x, y = PARAMS.y, z = PARAMS.z},
    type = btype, subtype = subtype,
    width = PARAMS.width, height = PARAMS.height,
    material = {mat_type = PARAMS.mat_type,
                mat_index = PARAMS.mat_index},
  }
  if not b then
    result = {ok = false, action = 'build',
      error = tostring(berr or 'constructBuilding failed')}
    return
  end
  result = {ok = true, action = 'build', id = b.id,
    center = dfh_arr({b.centerx, b.centery, b.z}),
    x1 = b.x1, y1 = b.y1, x2 = b.x2, y2 = b.y2, z = b.z,
    construction_stage = b.construction_stage}
end)
if not ok then
  result = {ok = false, action = 'build', error = tostring(err)}
end
dfh_print(result)
