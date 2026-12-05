-- probe_thread_reach.lua — thread reachability from the loom.
-- PARAMS: lx, ly, lz (the loom's position; the weaver works there).
-- Stocks counts every THREAD item in the fort, including thread in
-- the caverns the weaver cannot walk to (the clothing-chain
-- finding: 2,345 thread, all at z=27-43, zero at the fort level,
-- while the snapshot said "chain clear"). This probe answers the
-- question stocks cannot: how much of that thread is actually
-- reachable from the loom?
--
-- Method: one pass over the items vector, grouped by z-level
-- (thread units are getStackSize(), the same count stocks.lua
-- reports, so total_units here agrees with the stocks headline).
-- Per z-level, test up to 4 spread samples with
-- dfhack.maps.canWalkBetween from the loom; a level counts as
-- reachable when ANY sample is reachable. reachable_units is the
-- sum of units on reachable levels.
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
-- when it is not. Prints one JSON object.
local ok, err = pcall(function()
  local lx, ly, lz = PARAMS.lx, PARAMS.ly, PARAMS.lz
  local from = {x = lx, y = ly, z = lz}
  local by_z = {}
  local total = 0
  for _, it in ipairs(df.global.world.items.all) do
    if it:getType() == df.item_type.THREAD then
      local z = it.pos.z
      local e = by_z[z]
      if not e then
        e = {units = 0, spots = dfh_arr()}
        by_z[z] = e
      end
      local q = it:getStackSize()
      e.units = e.units + q
      total = total + q
      e.spots[#e.spots + 1] = {it.pos.x, it.pos.y, it.pos.z}
    end
  end
  local levels = dfh_arr()
  local reachable_units = 0
  local zs = {}
  for z, _ in pairs(by_z) do zs[#zs + 1] = z end
  table.sort(zs)
  for _, z in ipairs(zs) do
    local e = by_z[z]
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
  result = {ok = true, probe = 'thread_reach',
    loom = {lx, ly, lz}, total_units = total,
    reachable_units = reachable_units, levels = levels}
end)
if not ok then
  result = {ok = false, probe = 'thread_reach', error = tostring(err)}
end
dfh_print(result)
