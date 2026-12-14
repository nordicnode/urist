-- act_fertilize.lua — set/clear a farm plot's seasonal
-- fertilize flag (R2-21 remainder, fertilizer).
-- PARAMS: building_id, enable (bool).
-- The flag is farm_flags.seasonal_fertilize (live struct dump
-- 2026-12-13: plot #5 false, current_fertilization 0,
-- max_fertilization 3 on a 3x3). With it set, a PLANT-labor
-- dwarf hauls potash bars to the plot (FertilizeField job,
-- floor(tiles/4)+1 bars per season) and each bar raises
-- current_fertilization toward max; fertilized tiles yield
-- larger harvest stacks. The write is only trusted when the
-- read-back matches. Refuses non-farm-plot buildings.
-- Prints one JSON object; refusals carry kind='precondition'.
local ok, err = pcall(function()
  local b = df.building.find(PARAMS.building_id)
  if b == nil then
    result = {ok = false, kind = 'precondition',
      error = 'no building #' .. tostring(PARAMS.building_id)}
    return
  end
  if b:getType() ~= df.building_type.FarmPlot then
    result = {ok = false, kind = 'precondition',
      error = 'building #' .. tostring(PARAMS.building_id)
        .. ' is not a farm plot'}
    return
  end
  local enable = PARAMS.enable == true
  local before = b.farm_flags.seasonal_fertilize == true
  b.farm_flags.seasonal_fertilize = enable
  if (b.farm_flags.seasonal_fertilize == true) ~= enable then
    result = {ok = false, kind = 'verification',
      error = 'seasonal_fertilize read-back mismatch'}
    return
  end
  result = {ok = true, action = 'set-fertilize',
    building_id = b.id, before = before, enabled = enable,
    current_fertilization = b.current_fertilization,
    max_fertilization = b.max_fertilization,
    tiles = (b.x2 - b.x1 + 1) * (b.y2 - b.y1 + 1),
    pos = dfh_arr({b.centerx, b.centery, b.z})}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
