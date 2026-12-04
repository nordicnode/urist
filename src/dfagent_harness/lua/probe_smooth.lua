-- probe_smooth.lua — read-back for designate_smooth / designate_engrave:
-- count smooth designations in a rectangle, by value.
-- PARAMS: x0,y0,z0,x1,y1,z1.
-- designation.smooth is a plain integer (0 = none, 1 = smooth,
-- 2 = engrave — quickfort/dig.lua values_run, proved live
-- 2026-12-04), so the read-back CAN distinguish a smooth
-- designation from an engrave designation, and both from a dig
-- designation (which lives in d.dig, a different field).
-- Reads the same blk.designation structs the game and the UI use, so
-- a count here is the designation as the game sees it. Note the
-- designation is consumed when the game creates the DetailWall /
-- DetailFloor job, so a re-read after unpausing may show 0 even
-- though the job is running — the action verifies while paused.
-- Prints one JSON object.
local ok, err = pcall(function()
  local total = 0
  local smooth_n = 0
  local engrave_n = 0
  local unallocated = 0
  for x = PARAMS.x0, PARAMS.x1 do
    for y = PARAMS.y0, PARAMS.y1 do
      local b = dfhack.maps.getTileBlock(x, y, PARAMS.z0)
      if b == nil then
        -- Unallocated block: deep, unrevealed tiles have no map
        -- block (live S1 decisions 755/756). No tile exists to
        -- read, so it counts as 0 designations instead of
        -- erroring the whole read-back.
        unallocated = unallocated + 1
      else
        local s = b.designation[x % 16][y % 16].smooth
        if s ~= 0 then
          total = total + 1
          if s == 1 then smooth_n = smooth_n + 1
          elseif s == 2 then engrave_n = engrave_n + 1 end
        end
      end
    end
  end
  result = {ok = true, probe = 'smooth', smooth_total = total,
    smooth_count = smooth_n, engrave_count = engrave_n,
    unallocated = unallocated}
end)
if not ok then
  result = {ok = false, probe = 'smooth', error = tostring(err)}
end
dfh_print(result)
