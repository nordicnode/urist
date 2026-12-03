-- probe_stair_extend.lua — set a dig designation on ONE tile WITHOUT
-- act_dig.lua's shape gate, to test whether the GAME accepts a
-- designation the harness's shape table rejects.
--
-- Live question (2026-12-02, Udibendok): a down-stair at (95,95,50)
-- opened z49 as an up-stair (passage). Extending the stairwell down
-- means designating a down-stair ON that up-stair tile — the DF UI
-- converts it to an up/down stair — but act_dig.lua only allows
-- DownStair on FLOOR, so designate_dig refuses. An up-down-stair
-- designated on the buried WALL below (95,95,48) was accepted by
-- act_dig but the game never spawned a job (no dwarf can reach a
-- buried tile). This probe sets the DownStair bit on (95,95,49)
-- exactly the way act_dig does (d.dig = value, block flag set) and
-- reports the tile shape + designation before/after, so the sweep's
-- answer (a CarveUpDownStaircase job, or nothing) decides whether
-- the shape gate is over-strict or the game agrees with it.
--
-- PARAMS: x, y, z, mode (a df.tile_dig_designation name, e.g.
-- 'DownStair'). Prints one JSON object: {ok, probe, tile, shape,
-- dig_before, dig_after, block_flagged}. Read-only except for the
-- single designation bit it sets (same write the UI performs).
local ok, err = pcall(function()
  local x, y, z = PARAMS.x, PARAMS.y, PARAMS.z
  local dig_val = df.tile_dig_designation[PARAMS.mode]
  if dig_val == nil then
    error('unknown dig mode: ' .. tostring(PARAMS.mode))
  end
  local b = dfhack.maps.getTileBlock(x, y, z)
  if b == nil then
    error('map block not allocated at ' .. x .. ',' .. y .. ',' .. z
      .. ' (outside the allocated map)')
  end
  local tt = b.tiletype[x % 16][y % 16]
  local shape = tostring(df.tiletype_shape[
    df.tiletype.attrs[tt].shape])
  local d = b.designation[x % 16][y % 16]
  local before = tostring(d.dig)
  d.dig = dig_val
  b.flags.designated = true
  dfh_print({ok = true, probe = 'stair_extend',
             tile = dfh_arr({x, y, z}), mode = PARAMS.mode,
             shape = shape, dig_before = before,
             dig_after = tostring(d.dig),
             block_flagged = true})
end)
if not ok then dfh_print({ok = false, probe = 'stair_extend',
                          error = tostring(err)}) end
