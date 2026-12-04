-- designations.lua — designation counts by type via a full map-block scan.
-- SLOW: ~4 s on a 192x192x58 embark (8352 blocks x 256 tiles). Only run
-- when explicitly requested (--section designations); the default observe
-- skips it. Prints one JSON object.
local ok, err = pcall(function()
  local t0 = os.clock()
  local dig_counts = {}
  -- designation.smooth is a plain integer (0 = none, 1 = smooth,
  -- 2 = engrave — quickfort/dig.lua values_run, proved live
  -- 2026-12-04), so the scan decodes it by value: smooth and
  -- engrave designations are distinguishable on re-read.
  local smooth_counts = {}
  local smooth = 0
  local total = 0
  for _, blk in ipairs(df.global.world.map.map_blocks) do
    for x = 0, 15 do
      for y = 0, 15 do
        local d = blk.designation[x][y]
        if d.dig ~= 0 then
          local name = tostring(df.tile_dig_designation[d.dig])
          dig_counts[name] = (dig_counts[name] or 0) + 1
          total = total + 1
        end
        if d.smooth ~= 0 then
          smooth = smooth + 1
          smooth_counts[d.smooth] = (smooth_counts[d.smooth] or 0) + 1
        end
      end
    end
  end
  local by_type = dfh_arr()
  for k, v in pairs(dig_counts) do
    by_type[#by_type+1] = {type = k, count = v}
  end
  table.sort(by_type, function(a, b) return a.count > b.count end)
  local smooth_by_value = dfh_arr()
  for k, v in pairs(smooth_counts) do
    smooth_by_value[#smooth_by_value+1] = {value = k, count = v}
  end
  table.sort(smooth_by_value, function(a, b) return a.value < b.value end)
  result = {
    ok = true, section = 'designations',
    designations = {
    dig_total = total,
    smooth_total = smooth,
    smooth_by_value = smooth_by_value,
    dig_by_type = by_type,
    scan_seconds = os.clock() - t0,
    },
  }
end)
if not ok then
  result = {ok = false, section = 'designations', error = tostring(err)}
end
dfh_print(result)
