-- probe_shrubs.lua — the gather-box field probe: every shrub on
-- every candidate ground level, in ONE plants.all scan, as one
-- compact string. PARAMS: levels (list of z), x0,y0,x1,y1 (rect).
-- Prints one JSON object {ok, probe='shrubs', field} where field
-- is "x,y,z,flags;..." with flags bits 1=marked (dig=Default),
-- 2=brewable (raw DRINK), 4=edible (STRUCTURAL EDIBLE_RAW),
-- 8=dead (tiletype special DEAD).
--
-- Why not probe_plants.lua per level (gather-box-cost,
-- 2026-12-12, scratch Zokunthob copy, tick 361371): that helper
-- returns one JSON object per shrub (pos/des/marked/species/
-- brewable/edible/dead); encoding 3,449 shrubs cost 19.0 CPU-s
-- inside DFHack's Lua (dfh_encode pairs+gsub per key) of a
-- 40-78 s wall probe, and the derivation paid it once PER
-- candidate level (z55 40 s + z54 29 s). The scan itself is
-- 0.04 CPU-s, classification uncached 0.78, tile-block reads
-- 1.02. This helper keeps the same classification semantics
-- (unknown raw = not brewable, not edible — fail closed;
-- unallocated tile = not marked, not dead — fail open) but
-- caches the species classification per material and the tile
-- block per 16x16 block, and emits the field as a single
-- string.format/concat string (~32 KB for the same field vs
-- 404 KB of JSON objects), so the Lua JSON encoder only ever
-- escapes one string.
local ok, err = pcall(function()
  local wanted = {}
  for _, z in ipairs(PARAMS.levels) do wanted[z] = true end
  local class_cache = {}
  local block_cache = {}
  local parts = {}
  for _, p in ipairs(df.global.world.plants.all) do
    -- pos.z first: the cheapest discriminator (measured
    -- 0.032 CPU-s for the full scan vs 0.042 flags-first).
    local z = p.pos.z
    if wanted[z] and p.flags.is_shrub
      and p.pos.x >= PARAMS.x0 and p.pos.x <= PARAMS.x1
      and p.pos.y >= PARAMS.y0 and p.pos.y <= PARAMS.y1 then
      local flags = class_cache[p.material]
      if flags == nil then
        flags = 0
        local raw = nil
        local ok_raw, raw_or_err = pcall(function()
          return df.global.world.raws.plants.all[p.material]
        end)
        if ok_raw then raw = raw_or_err end
        if raw ~= nil and raw.flags ~= nil
            and raw.flags.DRINK == true then
          flags = flags + 2
        end
        if raw ~= nil and raw.material ~= nil then
          for _, m in ipairs(raw.material) do
            if m.id == 'STRUCTURAL' and m.flags ~= nil
                and m.flags.EDIBLE_RAW == true then
              flags = flags + 4
              break
            end
          end
        end
        class_cache[p.material] = flags
      end
      -- Numeric block key + concat emit (measured: string.format
      -- cost ~1 CPU-s more than concat on this field; the
      -- designation/tiletype reads are the remaining ~2.4
      -- CPU-s and have no cheaper source — no plant flag bit
      -- carries dead/marked, verified live 2026-12-12).
      local bkey = (z * 12 + math.floor(p.pos.y / 16)) * 12
        + math.floor(p.pos.x / 16)
      local b = block_cache[bkey]
      if b == nil then
        b = dfhack.maps.getTileBlock(p.pos.x, p.pos.y, z) or false
        block_cache[bkey] = b
      end
      if b then
        local lx = p.pos.x % 16
        local ly = p.pos.y % 16
        if b.designation[lx][ly].dig
            == df.tile_dig_designation.Default then
          flags = flags + 1
        end
        local tt = b.tiletype[lx][ly]
        if df.tiletype.attrs[tt].special
            == df.tiletype_special.DEAD then
          flags = flags + 8
        end
      end
      parts[#parts + 1] = p.pos.x .. ',' .. p.pos.y .. ','
        .. z .. ',' .. flags .. ';'
    end
  end
  result = {ok = true, probe = 'shrubs',
    field = table.concat(parts)}
end)
if not ok then
  result = {ok = false, probe = 'shrubs', error = tostring(err)}
end
dfh_print(result)
