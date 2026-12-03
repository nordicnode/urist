-- probe_stone_scan.lua — find diggable stone (or mineral) WALL tiles
-- at one z-level, so a surface dig can reach stone without a
-- multi-level stairwell descent.
-- PARAMS: x0, y0, x1, y1, z, step (default 1), max_hits (default 50).
-- A hit is a tile whose tiletype material is STONE or MINERAL and
-- whose shape is WALL (the shape mode 'dig' / Default designates).
-- Read-only: never writes designations or jobs. Prints one JSON
-- object: {ok, hits: [[x, y, material]], counts}.
local ok, err = pcall(function()
  local step = PARAMS.step or 1
  local max_hits = PARAMS.max_hits or 50
  local hits = dfh_arr()
  local counts = {stone = 0, mineral = 0, soil = 0, other = 0,
                  scanned = 0, unallocated = 0}
  for x = PARAMS.x0, PARAMS.x1, step do
    for y = PARAMS.y0, PARAMS.y1, step do
      counts.scanned = counts.scanned + 1
      local b = dfhack.maps.getTileBlock(x, y, PARAMS.z)
      if b == nil then
        -- Unallocated block: no tile to classify; count it
        -- separately so a deep scan stays honest about coverage.
        counts.unallocated = counts.unallocated + 1
      else
        local tt = b.tiletype[x % 16][y % 16]
        local mat = tostring(df.tiletype_material[
          df.tiletype.attrs[tt].material])
        local shape = tostring(df.tiletype_shape[
          df.tiletype.attrs[tt].shape])
        if mat == 'STONE' then counts.stone = counts.stone + 1
        elseif mat == 'MINERAL' then counts.mineral = counts.mineral + 1
        elseif mat == 'SOIL' then counts.soil = counts.soil + 1
        else counts.other = counts.other + 1 end
        if (mat == 'STONE' or mat == 'MINERAL')
            and (shape == 'WALL' or shape == 'FLOOR')
            and #hits < max_hits then
          hits[#hits+1] = dfh_arr({x, y, mat, shape})
        end
      end
    end
  end
  dfh_print({ok = true, probe = 'stone_scan', hits = hits,
             counts = counts})
end)
if not ok then dfh_print({ok = false, probe = 'stone_scan',
                          error = tostring(err)}) end
