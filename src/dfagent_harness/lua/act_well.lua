-- act_well.lua — place a Well via constructBuilding.
-- PARAMS: x, y, z, mat_type, mat_index (the BLOCK's material
-- filter, act_build.lua precedent: without an explicit
-- material the game can create a mat-NONE building whose job
-- never works). UNVERIFIED live: whether constructBuilding
-- for type Well demands block+bucket+chain+mechanism as the
-- ConstructBuilding job inputs and completes, and whether
-- the material filter binds the block (not another part).
-- Site/component verification is Python-side before this
-- runs (probe_well_site.lua + probe_material.lua); a refusal
-- here is reported named, never retried blind.
-- Prints one JSON object.
local ok, err = pcall(function()
  local b, berr = dfhack.buildings.constructBuilding{
    pos = {x = PARAMS.x, y = PARAMS.y, z = PARAMS.z},
    type = df.building_type.Well, subtype = -1,
    width = 1, height = 1,
    material = {mat_type = PARAMS.mat_type,
                mat_index = PARAMS.mat_index},
  }
  if not b then
    result = {ok = false, action = 'build-well',
      error = tostring(berr or 'constructBuilding failed')}
    return
  end
  result = {ok = true, action = 'build-well', id = b.id,
    center = dfh_arr({b.centerx, b.centery, b.z}),
    x1 = b.x1, y1 = b.y1, x2 = b.x2, y2 = b.y2, z = b.z,
    construction_stage = b.construction_stage}
end)
if not ok then
  result = {ok = false, action = 'build-well',
            error = tostring(err)}
end
dfh_print(result)
