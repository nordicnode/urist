-- probe_thread_reach.lua — textile reachability from the fort.
-- PARAMS: lx, ly, lz (the anchor: the loom when one stands,
-- else a fort building/citizen — where a dwarf starts walking).
-- Stocks counts every usable THREAD/CLOTH item in the fort,
-- including cavern webs no dwarf can walk to (the live census:
-- thread headline 1164u, all cavern webs z2-42, while the
-- snapshot read as weaveable stock — RR3-1). This probe answers
-- the question stocks cannot: how much of that thread/cloth is
-- actually reachable from the fort?
--
-- Population matches stocks.lua exactly, so total_units here
-- agrees with the stocks headline: IN_PLAY items, not
-- trader/wagon-held, and usable (not forbidden, not built-in
-- construction, not inside a forbidden container). The old
-- probe counted raw items.all thread — forbidden and
-- trader-held thread read as reachable weave stock.
--
-- Method: one pass over IN_PLAY, grouped by type and z-level
-- (units are getStackSize(), the stocks count). Per type and
-- z-level, test up to 4 spread samples with
-- dfhack.maps.canWalkBetween from the anchor; a level counts as
-- reachable when ANY sample is reachable. reachable_units is
-- the sum of units on reachable levels.
--
-- Semantics (deliberate): overcount direction — a level with
-- mixed pockets (one reachable pocket, one stranded) counts all
-- its units as reachable. That cannot fake weaveability: the
-- weaver takes a thread from the reachable pocket, so a weave
-- gated on reachable_units > 0 can proceed. Undercount direction
-- — a level whose sampled items all sit on tree tiles (BRANCH /
-- TWIG, not walkable) while floor thread exists — reads
-- pessimistic: the chain line names the strand and the planner
-- may dig unnecessarily, but it never claims a weave is possible
-- when it is not. Prints one JSON object; the thread fields keep
-- their original names, cloth rides alongside as cloth_*.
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
  -- a caravan's thread is not fort stock even when it stands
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
  local by_kind = {}
  by_kind[df.item_type.THREAD] = {by_z = {}, total = 0}
  by_kind[df.item_type.CLOTH] = {by_z = {}, total = 0}
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    local bucket = by_kind[it:getType()]
    if bucket and usable(it) and not trader_held(it) then
      local z = it.pos.z
      local e = bucket.by_z[z]
      if not e then
        e = {units = 0, spots = dfh_arr()}
        bucket.by_z[z] = e
      end
      local q = it:getStackSize()
      e.units = e.units + q
      bucket.total = bucket.total + q
      e.spots[#e.spots + 1] = {it.pos.x, it.pos.y, it.pos.z}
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
      else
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
  local thread = by_kind[df.item_type.THREAD]
  local cloth = by_kind[df.item_type.CLOTH]
  local thread_reach, thread_levels = measure(thread)
  local cloth_reach, cloth_levels = measure(cloth)
  result = {ok = true, probe = 'thread_reach',
    loom = {lx, ly, lz}, anchor = {lx, ly, lz},
    total_units = thread.total,
    reachable_units = thread_reach, levels = thread_levels,
    cloth_total_units = cloth.total,
    cloth_reachable_units = cloth_reach,
    cloth_levels = cloth_levels}
end)
if not ok then
  result = {ok = false, probe = 'thread_reach', error = tostring(err)}
end
dfh_print(result)
