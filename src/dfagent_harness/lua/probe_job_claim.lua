-- probe_job_claim.lua — read-only job-claim census (LP-26 Run B):
-- for every queued job, is a dwarf actually working it? A job is
-- CLAIMED when one of its general_refs is a UNIT_WORKER ref (live:
-- MakeCrafts/Fish/Drink/CustomReaction carry one; GatherPlants
-- carries none — the 2026-12-02 stall is 200+ unclaimed jobs, not
-- suspended ones). For each GatherPlants job also report whether
-- the target shrub still exists at the job tile and whether the
-- tile is still designated, so a stale job (plant gone) reads as
-- stale instead of "waiting for a herbalist". NOTE: `designated`
-- is normally false for a queued job — the game clears a shrub's
-- gather designation when the GatherPlants job spawns (live:
-- 13 shrubs x 14 duplicate jobs, all unmarked), so a false there
-- is the healthy state, not a stale job; the job list, not the
-- designation flag, is the "already designated" signal.
-- No PARAMS. Prints one JSON object.
local ok, err = pcall(function()
  -- Shrub positions, hashed once: "x,y,z" -> {species, brewable}.
  local shrubs = {}
  for _, p in ipairs(df.global.world.plants.all) do
    if p.flags.is_shrub then
      local key = p.pos.x .. ',' .. p.pos.y .. ',' .. p.pos.z
      local raw = dfh_try(function()
        return df.global.world.raws.plants.all[p.material] end, nil)
      shrubs[key] = {
        species = raw and raw.id or nil,
        brewable = raw ~= nil and raw.flags ~= nil
          and raw.flags.DRINK == true,
      }
    end
  end
  local by_type = {}
  local gather = dfh_arr()
  local node = df.global.world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    local job = node.item
    if job ~= nil then
      local tname = tostring(df.job_type[job.job_type])
      local entry = by_type[tname]
      if entry == nil then
        entry = {type = tname, total = 0, claimed = 0, worker_ids = {}}
        by_type[tname] = entry
      end
      entry.total = entry.total + 1
      local worker = nil
      for _, ref in ipairs(job.general_refs) do
        local rt = dfh_try(function()
          return tostring(df.general_ref_type[ref:getType()]) end, nil)
        if rt == 'UNIT_WORKER' then
          worker = dfh_try(function() return ref.unit_id end, nil)
          break
        end
      end
      if worker ~= nil then
        entry.claimed = entry.claimed + 1
        local seen = false
        for _, w in ipairs(entry.worker_ids) do
          if w == worker then seen = true break end
        end
        if not seen then entry.worker_ids[#entry.worker_ids+1] = worker end
      end
      if tname == 'GatherPlants' then
        local key = job.pos.x .. ',' .. job.pos.y .. ',' .. job.pos.z
        local shrub = shrubs[key]
        local designated = dfh_try(function()
          local b = dfhack.maps.getTileBlock(job.pos.x, job.pos.y,
                                             job.pos.z)
          return b.designation[job.pos.x % 16][job.pos.y % 16].dig
            == df.tile_dig_designation.Default
        end, nil)
        gather[#gather+1] = {
          id = job.id,
          pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z}),
          suspend = dfh_try(function()
            return job.flags.suspend end, nil),
          worker = worker,
          plant_present = shrub ~= nil,
          species = shrub and shrub.species or nil,
          brewable = shrub and shrub.brewable or nil,
          designated = designated,
        }
      end
    end
    node = node.next
  end
  local types = dfh_arr()
  for _, e in pairs(by_type) do
    table.sort(e.worker_ids)
    types[#types+1] = e
  end
  table.sort(types, function(a, b) return a.total > b.total end)
  -- Citizens: who is doing what right now, and which survival
  -- labors they hold — the other half of "why is nothing claimed".
  local citizens = dfh_arr()
  for _, u in ipairs(df.global.world.units.active) do
    if dfhack.units.isCitizen(u, true) and not dfhack.units.isDead(u)
        and not dfhack.units.isGhost(u) then
      local cur = u.job.current_job
      local labs = dfh_arr()
      for _, l in ipairs({'HERBALIST', 'PLANT', 'COOK', 'BREWER',
                          'MINE'}) do
        if u.status.labors[l] then labs[#labs+1] = l end
      end
      citizens[#citizens+1] = {
        id = u.id,
        name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
        job = cur and tostring(df.job_type[cur.job_type]) or nil,
        job_id = cur and cur.id or nil,
        idle = cur == nil,
        stress_category = dfh_try(function()
          return dfhack.units.getStressCategory(u) end, nil),
        labors = labs,
      }
    end
  end
  result = {ok = true, probe = 'job_claim',
    tick = df.global.cur_year_tick, year = df.global.cur_year,
    by_type = types, gather = gather, citizens = citizens}
end)
if not ok then
  result = {ok = false, probe = 'job_claim', error = tostring(err)}
end
dfh_print(result)
