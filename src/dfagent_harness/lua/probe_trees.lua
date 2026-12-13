-- probe_trees.lua — the chop-box field probe: every tree on
-- every candidate ground level, in ONE plants.all scan, as one
-- compact string. PARAMS: levels (list of z), x0,y0,x1,y1 (rect).
-- Prints one JSON object {ok, probe='trees', field} where field
-- is "x,y,z,flags;..." with flags bit 1=marked (the designation
-- tile's dig=Default). The tree test is tree_info ~= nil (the
-- probe_plants.lua classification: saplings have neither
-- tree_info nor is_shrub and are not choppable).
--
-- Why not probe_plants.lua kind='tree' over the whole map:
-- measured live on the Zokunthob scratch copy 2026-12-13
-- (tick 364643), 1,392 trees at z55 cost 44.9 s wall as one
-- JSON object per tree — the gather-box-cost lesson
-- (probe_shrubs.lua) applies unchanged. This helper emits the
-- field as one concat string and reads the mark at the plant
-- pos tile only: the designation tile (act_plants.lua
-- des_tile, the trunk tile) can sit a few tiles from pos, so
-- a marked tree may read unmarked here. That is safe: the
-- derivation's true "already designated" signal is the queued
-- FellTree job list applied fresh in Python (the game clears
-- the mark when the job spawns anyway), and designate_chop
-- re-probes its box with probe_plants.lua before marking, so
-- the worst case is a refused action, never a duplicate
-- designation of a jobbed tree.
local ok, err = pcall(function()
  local wanted = {}
  for _, z in ipairs(PARAMS.levels) do wanted[z] = true end
  local block_cache = {}
  local parts = {}
  for _, p in ipairs(df.global.world.plants.all) do
    local z = p.pos.z
    if wanted[z] and p.tree_info ~= nil
      and p.pos.x >= PARAMS.x0 and p.pos.x <= PARAMS.x1
      and p.pos.y >= PARAMS.y0 and p.pos.y <= PARAMS.y1 then
      local flags = 0
      local bkey = (z * 12 + math.floor(p.pos.y / 16)) * 12
        + math.floor(p.pos.x / 16)
      local b = block_cache[bkey]
      if b == nil then
        b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y, z) or false
        block_cache[bkey] = b
      end
      if b and b.designation[p.pos.x % 16][p.pos.y % 16].dig
          == df.tile_dig_designation.Default then
        flags = 1
      end
      parts[#parts + 1] = p.pos.x .. ',' .. p.pos.y .. ','
        .. z .. ',' .. flags .. ';'
    end
  end
  result = {ok = true, probe = 'trees',
    field = table.concat(parts)}
end)
if not ok then
  result = {ok = false, probe = 'trees', error = tostring(err)}
end
dfh_print(result)
