-- act_dig.lua — set or clear dig designations in a rectangle.
-- PARAMS (set by the Python side): x0,y0,z0,x1,y1,z1, mode.
-- mode is a df.tile_dig_designation name ('Default','Channel','Ramp',
-- 'UpStair','DownStair','UpDownStair') or 'clear'.
-- Mechanism (DFHack 0.47.05-r8, library/modules/Designations.cpp,
-- and verified live 2026-11-26): the game's designation sweep only
-- processes map blocks whose flags.designated is set. Setting a
-- tile's dig bit WITHOUT the block flag means the sweep skips the
-- block entirely — process_dig is consumed but no Dig job is ever
-- created (the digging gap: verified over ~6,000 ticks and a fresh
-- 12-burst run, designation bit stuck at 5, zero jobs, zero
-- postings). The UI sets the block flag when designating; Lua must
-- set it too. act_plants.lua already does this (which is why chop /
-- gather create jobs and dig did not). Both the set and the clear
-- paths set the flag, so the sweep re-scans the block either way.
-- shape the mode needs, and nothing is written when any tile fails
-- the check (atomic precondition). The shape is per-mode, not just
-- WALL (verified live 2026-11-26): a down-stair / channel is dug
-- down through a FLOOR (the ground surface a dwarf stands on), while
-- a regular dig / up-stair is dug into a WALL. Requiring WALL for
-- every mode rejected valid down-stairs on the floor and accepted
-- down-stairs on buried soil — which the game then never turns into
-- a Dig job (no dwarf can reach a buried tile to dig it).
-- Prints one JSON object.
local ok, err = pcall(function()
  local mode = PARAMS.mode
  local dig_val = nil
  if mode ~= 'clear' then
    dig_val = df.tile_dig_designation[mode]
    if dig_val == nil then error('unknown dig mode: ' .. tostring(mode)) end
  end
  -- Which tile shapes each mode may be designated on.
  -- DownStair also allows STAIR_UP: designating a down-stair on
  -- an existing up-stair is how a stairwell extends downward —
  -- the game converts it to an up/down stair and spawns a normal
  -- CarveDownwardStaircase job (proved live 2026-12-02 on
  -- Udibendok: (95,95,49) was STAIR_UP, the designation spawned
  -- job 12924, and the carve completed). Without this the
  -- stairwell stops after one level: DownStair on the buried WALL
  -- below is accepted by the shape table but the game never
  -- spawns a job for it (no dwarf can reach a buried tile), and
  -- the up-stair tile itself was rejected outright.
  local allowed = {
    Default = {WALL = true},
    Channel = {FLOOR = true},
    Ramp = {WALL = true, FLOOR = true},
    UpStair = {WALL = true},
    DownStair = {FLOOR = true, STAIR_UP = true},
    UpDownStair = {WALL = true, FLOOR = true},
  }
  if mode ~= 'clear' then
    local want = allowed[mode] or {}
    local bad = dfh_arr()
    local unallocated_n = 0
    for x = PARAMS.x0, PARAMS.x1 do
      for y = PARAMS.y0, PARAMS.y1 do
        local b = dfhack.maps.getTileBlock(x, y, PARAMS.z0)
        -- Unallocated block: no tile exists to check, so the
        -- shape is unknown — refuse with a named bad tile
        -- instead of erroring the whole action (live S1 755/756).
        local shape = 'unallocated'
        if b ~= nil then
          local tt = b.tiletype[x % 16][y % 16]
          shape = tostring(df.tiletype_shape[df.tiletype.attrs[tt].shape])
        end
        if not want[shape] then
          if shape == 'unallocated' then
            unallocated_n = unallocated_n + 1
          end
          if #bad < 10 then bad[#bad+1] = dfh_arr({x, y, shape}) end
        end
      end
    end
    if #bad > 0 then
      result = {ok = false, action = 'dig', kind = 'precondition',
        error = 'not all tiles are a valid shape for ' .. mode,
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
        -- only on 'clear' — set modes refuse nil blocks in the
        -- precondition above. Count it so the result stays honest.
        skipped_unallocated = skipped_unallocated + 1
      else
        local d = b.designation[x % 16][y % 16]
        if mode == 'clear' then
          if d.dig ~= 0 then cleared_n = cleared_n + 1 end
          d.dig = df.tile_dig_designation.No
          b.flags.designated = true
        else
          d.dig = dig_val
          b.flags.designated = true
          set_n = set_n + 1
        end
      end
    end
  end
  result = {ok = true, action = 'dig', mode = mode,
    set = set_n, cleared = cleared_n,
    skipped_unallocated = skipped_unallocated}
end)
if not ok then
  result = {ok = false, action = 'dig', error = tostring(err)}
end
dfh_print(result)
