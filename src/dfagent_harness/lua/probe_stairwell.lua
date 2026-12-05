-- probe_stairwell.lua — the next step to extend one stairwell column.
-- PARAMS: x, y (the stairwell column -- the daemon's derived dig
-- site stairs), z_top (surface), z_bottom (how far down to read).
-- Reads the column's shapes + dig bits, finds the deepest stair
-- tile, and names the next single-tile carve:
--   deepest stair is UP       -> down-stair on it (it becomes UPDOWN)
--   deepest stair is DOWN/UPDOWN -> up-stair on the tile below it
--     (the miner carves it from the stair above; the up-stair
--     check's second access path, proved live 2026-12-05)
-- A down-stair does NOT open the tile below (proved live: a
-- down-stair at (96,99,50) left (96,99,49) WALL), so every level
-- costs two carves -- down then up -- and the probe never
-- assumes otherwise. next is null when the column already
-- reaches z_bottom (the breach itself is judged by the thread
-- reach probe, not here) or when no stair exists in the column.
-- pending is true when the next tile already carries a dig
-- designation (the job is in flight; dig_to_completion's LP-13
-- dedupe would wait on it, so the rule abstains that tick).
-- Prints one JSON object.
local ok, err = pcall(function()
  local x, y = PARAMS.x, PARAMS.y
  local z_top, z_bottom = PARAMS.z_top, PARAMS.z_bottom
  local col = {}
  for z = z_top, z_bottom, -1 do
    local b = dfhack.maps.getTileBlock(x, y, z)
    if b == nil then
      col[#col + 1] = {z = z, shape = "unallocated", dig = 0}
    else
      local tt = b.tiletype[x % 16][y % 16]
      local shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
      local dig = b.designation[x % 16][y % 16].dig
      col[#col + 1] = {z = z, shape = shape, dig = dig}
    end
  end
  local function is_stair(shape)
    return shape == "STAIR_UP" or shape == "STAIR_DOWN"
      or shape == "STAIR_UPDOWN"
  end
  local zb, zb_shape, zb_dig = nil, nil, nil
  for _, e in ipairs(col) do
    if is_stair(e.shape) then
      if zb == nil or e.z < zb then
        zb, zb_shape, zb_dig = e.z, e.shape, e.dig
      end
    end
  end
  local next_step = nil
  local reason = nil
  local pending = false
  if zb == nil then
    reason = "no stair in column"
  elseif zb <= z_bottom then
    reason = "stairwell already at target level"
  elseif zb_shape == "STAIR_UP" then
    next_step = {mode = "down-stair", x = x, y = y, z = zb}
    pending = (zb_dig ~= 0)
  else
    next_step = {mode = "up-stair", x = x, y = y, z = zb - 1}
    for _, e in ipairs(col) do
      if e.z == zb - 1 then pending = (e.dig ~= 0) end
    end
  end
  result = {ok = true, probe = "stairwell", column = col,
    bottom_z = zb, bottom_shape = zb_shape, next = next_step,
    pending = pending, reason = reason}
end)
if not ok then
  result = {ok = false, probe = "stairwell", error = tostring(err)}
end
dfh_print(result)
