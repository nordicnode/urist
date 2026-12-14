-- probe_thread_reach.lua — stock reachability from the fort.
-- PARAMS: lx, ly, lz (the anchor: the loom when one stands,
-- else a fort building/citizen — where a dwarf starts walking).
-- Stocks counts every usable item in the fort, including
-- cavern stock no dwarf can walk to (thread: the live census
-- 1164u all cavern webs z2-42 while the snapshot read as
-- weaveable stock — RR3-1; RR4-4 generalises the same probe
-- to wood/stone/blocks/boulders/rough gems/corpses/garments,
-- which were still headline-counted: a cavern log read as
-- carpenter stock, a cavern boulder suppressed the dig, a
-- stranded corpse ordered coffins nobody could fill, a
-- cavern shirt read as clothing on hand). This probe answers
-- the question stocks cannot: how much of each headline is
-- actually reachable from the fort?
--
-- Population matches stocks.lua exactly, so each total here
-- agrees with its stocks headline: IN_PLAY items, not
-- trader/wagon-held, and usable (not forbidden, not built-in
-- construction, not inside a forbidden container). Per-kind
-- populations mirror the headline rules: stone = BOULDER +
-- ROUGH + BLOCKS (blocks/boulders/rough-gems also bucketed
-- separately — they are subsets, for the ashery/ore/gem
-- consumers), corpses = loose only (no container, the
-- burial headline), garments = loose only by slot (not worn
-- by a citizen: the clothing on-hand count is loose stock;
-- worn garments are already on a dwarf and the headline
-- includes them, so garment totals here are LOOSE totals,
-- named garments_loose_total, never the headline).
--
-- Method: one pass over IN_PLAY, grouped by kind and
-- z-level (units are getStackSize(), the stocks count).
-- Contained/held items report pos -30000, so the spot is
-- resolved through the container, then the holder unit —
-- thread in a bin at the fort is reachable stock, not
-- stranded. Per kind and z-level, test up to 4 spread
-- samples with dfhack.maps.canWalkBetween from the anchor;
-- a level counts as reachable when ANY sample is reachable.
-- reachable_units is the sum of units on reachable levels.
--
-- Semantics (deliberate): overcount direction — a level with
-- mixed pockets (one reachable pocket, one stranded) counts
-- all its units as reachable. That cannot fake usability
-- for a >0 gate: the worker takes an item from the reachable
-- pocket. It can overstate a count gate (want 10, reachable
-- pocket holds 2 of the level's 50) — the job then cancels
-- and the suspended-job diagnosis reads the same reachable
-- count, the pre-existing textile semantics. Undercount
-- direction — a level whose sampled items all sit on tree
-- tiles (BRANCH / TWIG, not walkable) while floor stock
-- exists — reads pessimistic: the planner may chop/dig
-- unnecessarily, but it never claims stock is usable when
-- it is not. Prints one JSON object; the thread fields keep
-- their original names, every other kind rides as <kind>_*
-- (cloth_*, wood_*, stone_*, blocks_*, boulder_*,
-- rough_gem_*, corpse_*), garments as garments_* tables.
local ok, err = pcall(function()
  local lx, ly, lz = PARAMS.lx, PARAMS.ly, PARAMS.lz
  local from = {x = lx, y = ly, z = lz}
  local container_forbid_cache = {}
  local function container_forbidden(it)
    if not it.flags.in_inventory then return false end
    local cont = dfhack.items.getContainer(it)
    if cont == nil then return false end
    local cached = container_forbid_cache[cont.id]
    if cached == nil then
      cached = cont.flags.forbid and true or false
      container_forbid_cache[cont.id] = cached
    end
    return cached
  end
  local function usable(it)
    if it.flags.forbid then return false end
    if it.flags.in_building and not it.flags.in_inventory then
      return false
    end
    if container_forbidden(it) then return false end
    return true
  end
  -- Trader/wagon-held, mirroring stocks.lua trader_held_full:
  -- a caravan's stock is not fort stock even when it stands
  -- reachable at the depot.
  local function trader_held(it)
    if not it.flags.in_inventory and not it.flags.in_building then
      return false
    end
    local cont = dfhack.items.getContainer(it)
    if cont ~= nil then
      local holder = dfhack.items.getHolderUnit(cont)
      if holder ~= nil and not dfhack.units.isCitizen(holder) then
        return true
      end
      if holder == nil then
        local h2 = dfhack.items.getHolderUnit(it)
        if h2 ~= nil and not dfhack.units.isCitizen(h2) then
          return true
        end
      end
      local hb = dfhack.items.getHolderBuilding(it)
      if hb ~= nil then
        return hb:getType() == df.building_type.Wagon
      end
      local chb = dfhack.items.getHolderBuilding(cont)
      return chb ~= nil
        and chb:getType() == df.building_type.Wagon
    end
    local holder = dfhack.items.getHolderUnit(it)
    if holder ~= nil and not dfhack.units.isCitizen(holder) then
      return true
    end
    local hb = dfhack.items.getHolderBuilding(it)
    if hb ~= nil and hb:getType() == df.building_type.Wagon then
      return true
    end
    return false
  end
  -- Where a dwarf would walk to take the item. On-ground
  -- items carry their pos; contained/held items report
  -- -30000 and resolve through container then holder.
  local function spot(it)
    if it.pos.x >= 0 then return it.pos.x, it.pos.y, it.pos.z end
    local cont = dfhack.items.getContainer(it)
    if cont ~= nil and cont.pos.x >= 0 then
      return cont.pos.x, cont.pos.y, cont.pos.z
    end
    local holder = dfhack.items.getHolderUnit(it)
    if holder == nil and cont ~= nil then
      holder = dfhack.items.getHolderUnit(cont)
    end
    if holder ~= nil and holder.pos.x >= 0 then
      return holder.pos.x, holder.pos.y, holder.pos.z
    end
    return nil
  end
  local function new_bucket() return {by_z = {}, total = 0} end
  local kinds = {}
  for _, name in ipairs({
      'thread', 'cloth', 'wood', 'stone', 'blocks', 'boulder',
      'rough_gem', 'corpse'}) do
    kinds[name] = new_bucket()
  end
  local garment_slots = {
    'upper_clothes', 'upper_armor', 'lower', 'footwear',
    'hand', 'head'}
  local garments = {}
  for _, slot in ipairs(garment_slots) do
    garments[slot] = new_bucket()
  end
  local function add(bucket, it, qty)
    local x, y, z = spot(it)
    local zz = z or -30000
    local e = bucket.by_z[zz]
    if not e then
      e = {units = 0, spots = dfh_arr()}
      bucket.by_z[zz] = e
    end
    e.units = e.units + qty
    bucket.total = bucket.total + qty
    if x ~= nil then
      e.spots[#e.spots + 1] = {x, y, z}
    end
  end
  -- ARMOR split by armor level, mirroring stocks.lua (level
  -- 0 clothing, 1+ armor; lookup failure counts as armor).
  local armor_level_cache = {}
  local function armor_slot(it)
    local subtype = dfh_try(
      function() return it:getSubtype() end, nil)
    local lvl = nil
    if subtype ~= nil then
      lvl = armor_level_cache[subtype]
      if lvl == nil then
        lvl = dfh_try(function()
          return df.global.world.raws.itemdefs.armor[subtype].armorlevel
        end, false)
        armor_level_cache[subtype] = lvl
      end
      if lvl == false then lvl = nil end
    end
    if lvl == 0 then return 'upper_clothes' end
    return 'upper_armor'
  end
  local garment_type_slot = {}
  garment_type_slot[df.item_type.PANTS] = 'lower'
  garment_type_slot[df.item_type.SHOES] = 'footwear'
  garment_type_slot[df.item_type.GLOVES] = 'hand'
  garment_type_slot[df.item_type.HELM] = 'head'
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if usable(it) and not trader_held(it) then
      local t = it:getType()
      local qty = it:getStackSize()
      if t == df.item_type.THREAD then
        add(kinds.thread, it, qty)
      elseif t == df.item_type.CLOTH then
        add(kinds.cloth, it, qty)
      elseif t == df.item_type.WOOD then
        add(kinds.wood, it, qty)
      elseif t == df.item_type.BOULDER then
        add(kinds.stone, it, qty)
        add(kinds.boulder, it, qty)
      elseif t == df.item_type.ROUGH then
        add(kinds.stone, it, qty)
        add(kinds.rough_gem, it, qty)
      elseif t == df.item_type.BLOCKS then
        add(kinds.stone, it, qty)
        add(kinds.blocks, it, qty)
      elseif t == df.item_type.CORPSE then
        if dfhack.items.getContainer(it) == nil then
          add(kinds.corpse, it, qty)
        end
      elseif t == df.item_type.ARMOR
          or garment_type_slot[t] ~= nil then
        -- Loose garments only: worn/held by a citizen is
        -- already on a dwarf, not stock on hand. In a bin
        -- (container, no holder) is loose stock.
        local holder = dfhack.items.getHolderUnit(it)
        if holder == nil then
          local cont = dfhack.items.getContainer(it)
          if cont ~= nil then
            holder = dfhack.items.getHolderUnit(cont)
          end
        end
        if holder == nil then
          local slot = garment_type_slot[t] or armor_slot(it)
          add(garments[slot], it, qty)
        end
      end
    end
  end
  local function measure(bucket)
    local levels = dfh_arr()
    local reachable_units = 0
    local zs = {}
    for z, _ in pairs(bucket.by_z) do zs[#zs + 1] = z end
    table.sort(zs)
    for _, z in ipairs(zs) do
      local e = bucket.by_z[z]
      local n = #e.spots
      local idxs = {}
      if n == 1 then
        idxs = {1}
      elseif n == 2 then
        idxs = {1, 2}
      elseif n == 3 then
        idxs = {1, 2, 3}
      elseif n > 3 then
        idxs = {1, math.floor(n / 3) + 1, math.floor(2 * n / 3) + 1, n}
      end
      local tested = 0
      local reachable = false
      local seen = {}
      for _, i in ipairs(idxs) do
        if not seen[i] then
          seen[i] = true
          local s = e.spots[i]
          tested = tested + 1
          if dfhack.maps.canWalkBetween(
              from, {x = s[1], y = s[2], z = s[3]}) then
            reachable = true
          end
        end
      end
      if reachable then reachable_units = reachable_units + e.units end
      levels[#levels + 1] = {z = z, units = e.units, tested = tested,
        reachable = reachable}
    end
    return reachable_units, levels
  end
  result = {ok = true, probe = 'thread_reach',
    loom = {lx, ly, lz}, anchor = {lx, ly, lz}}
  local thread_reach, thread_levels = measure(kinds.thread)
  result.total_units = kinds.thread.total
  result.reachable_units = thread_reach
  result.levels = thread_levels
  for _, name in ipairs({
      'cloth', 'wood', 'stone', 'blocks', 'boulder',
      'rough_gem', 'corpse'}) do
    local reach, levels = measure(kinds[name])
    result[name .. '_total_units'] = kinds[name].total
    result[name .. '_reachable_units'] = reach
    result[name .. '_levels'] = levels
  end
  local g_reachable = {}
  local g_loose_total = {}
  local g_reach_total, g_loose_sum = 0, 0
  for _, slot in ipairs(garment_slots) do
    local reach, _levels = measure(garments[slot])
    g_reachable[slot] = reach
    g_loose_total[slot] = garments[slot].total
    g_reach_total = g_reach_total + reach
    g_loose_sum = g_loose_sum + garments[slot].total
  end
  result.garments_reachable = g_reachable
  result.garments_loose_total = g_loose_total
  result.garments_reachable_units = g_reach_total
  result.garments_loose_total_units = g_loose_sum
end)
if not ok then
  result = {ok = false, probe = 'thread_reach', error = tostring(err)}
end
dfh_print(result)
