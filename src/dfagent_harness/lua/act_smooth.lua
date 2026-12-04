-- act_smooth.lua — set or clear smooth/engrave designations in a rectangle.
-- PARAMS (set by the Python side): x0,y0,z0,x1,y1,z1, kind.
-- kind is 'smooth' (designate smoothing), 'engrave' (designate
-- engraving), or 'clear' (remove smooth/engrave designations).
-- Mechanism (DFHack 0.47.05-r8, proved live 2026-12-04 on a scratch
-- fort): designation.smooth is a PLAIN INTEGER, not an enum — there
-- is no df.tile_smooth_designation (verified: the global is nil).
-- The values come from DFHack's own quickfort dig module
-- (hack/scripts/internal/quickfort/dig.lua, values_run):
--   0 = none, 1 = smooth, 2 = engrave.
-- quickfort writes flags.smooth the same way and sets the block
-- flag; the game's sweep only processes flagged blocks (the same
-- digging-gap rule act_dig.lua documents), then
-- dfhack.job.checkDesignationsNow() forces the check. The
-- designation is consumed when the game creates the DetailWall /
-- DetailFloor job (d.smooth reads back 0 afterwards), so the
-- Python-side verification reads the bits while paused, like dig.
-- Preconditions mirror the UI/quickfort rules (do_smooth /
-- do_engrave in quickfort/dig.lua) and are atomic: nothing is
-- written when any tile fails the check.
--   smooth: tile must be a natural-stone FLOOR or WALL (hard
--     material: STONE, FEATURE, LAVA_STONE, MINERAL,
--     FROZEN_LIQUID), not hidden, not a construction, not already
--     smooth (tiletype.special == SMOOTH).
--   engrave: tile must already be SMOOTH (special == SMOOTH), not
--     hidden, not a construction, and carry no engraving yet
--     (df.global.world.engravings). The game does NOT enforce the
--     smooth-first rule itself: smooth=2 on a rough tile spawns a
--     DetailFloor/DetailWall job that SMOOTHS the tile and never
--     engraves it (proved live 2026-12-04, job 94 on the scratch
--     fort) — so this action refuses a rough tile outright rather
--     than silently producing a smooth instead of an engrave.
--   clear: any tile; unallocated blocks are skipped, not refused
--     (same as act_dig.lua's clear path).
-- Prints one JSON object.
local ok, err = pcall(function()
  local kind = PARAMS.kind
  local value = nil
  if kind == 'smooth' then value = 1
  elseif kind == 'engrave' then value = 2
  elseif kind == 'clear' then value = 0
  else error('unknown smooth kind: ' .. tostring(kind)) end
  local hard = {STONE = true, FEATURE = true, LAVA_STONE = true,
                MINERAL = true, FROZEN_LIQUID = true}
  -- Existing engravings, by tile (engrave precondition only).
  local engraved = {}
  if kind == 'engrave' then
    for _, e in ipairs(df.global.world.engravings) do
      engraved[e.pos.x .. ',' .. e.pos.y .. ',' .. e.pos.z] = true
    end
  end
  if kind ~= 'clear' then
    local bad = dfh_arr()
    local unallocated_n = 0
    for x = PARAMS.x0, PARAMS.x1 do
      for y = PARAMS.y0, PARAMS.y1 do
        local b = dfhack.maps.getTileBlock(x, y, PARAMS.z0)
        local reason = nil
        if b == nil then
          reason = 'unallocated'
          unallocated_n = unallocated_n + 1
        else
          local tt = b.tiletype[x % 16][y % 16]
          local attrs = df.tiletype.attrs[tt]
          local shape = tostring(df.tiletype_shape[attrs.shape])
          local material = tostring(
            df.tiletype_material[attrs.material])
          local special = tostring(
            df.tiletype_special[attrs.special])
          local d = b.designation[x % 16][y % 16]
          if d.hidden then
            reason = 'hidden'
          elseif material == 'CONSTRUCTION' then
            reason = 'construction'
          elseif shape ~= 'FLOOR' and shape ~= 'WALL' then
            reason = 'not a floor or wall (' .. shape .. ')'
          elseif kind == 'smooth' then
            if not hard[material] then
              reason = 'not natural stone (' .. material .. ')'
            elseif special == 'SMOOTH' then
              reason = 'already smooth'
            end
          else -- engrave
            if special ~= 'SMOOTH' then
              reason = 'not smooth yet (smooth first)'
            elseif engraved[x .. ',' .. y .. ',' .. PARAMS.z0] then
              reason = 'already engraved'
            end
          end
        end
        if reason ~= nil then
          if #bad < 10 then
            bad[#bad+1] = dfh_arr({x, y, reason})
          end
        end
      end
    end
    if #bad > 0 then
      result = {ok = false, action = 'smooth', kind = 'precondition',
        error = 'not all tiles are valid for ' .. kind,
        bad_tiles = bad, unallocated_count = unallocated_n}
      return
    end
  end
  local set_n, cleared_n, skipped_unallocated = 0, 0, 0
  for x = PARAMS.x0, PARAMS.x1 do
    for y = PARAMS.y0, PARAMS.y1 do
      local b = dfhack.maps.getTileBlock(x, y, PARAMS.z0)
      if b == nil then
        -- Unallocated block: nothing to set or clear. Reached
        -- only on 'clear' — set kinds refuse nil blocks in the
        -- precondition above. Count it so the result stays honest.
        skipped_unallocated = skipped_unallocated + 1
      else
        local d = b.designation[x % 16][y % 16]
        if kind == 'clear' then
          if d.smooth ~= 0 then cleared_n = cleared_n + 1 end
          d.smooth = 0
          b.flags.designated = true
        else
          d.smooth = value
          b.flags.designated = true
          set_n = set_n + 1
        end
      end
    end
  end
  result = {ok = true, action = 'smooth', kind = kind,
    set = set_n, cleared = cleared_n,
    skipped_unallocated = skipped_unallocated}
end)
if not ok then
  result = {ok = false, action = 'smooth', error = tostring(err)}
end
dfh_print(result)
