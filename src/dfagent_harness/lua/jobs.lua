-- jobs.lua — queued jobs (linked-list walk) + manager orders.
-- Manager-order / job struct fields are dumped generically (dfh_dump):
-- no live instance existed on a fresh fort to probe field names against,
-- so named fields are read best-effort and the raw scalar dump is kept.
-- Prints one JSON object: {"ok": true, "section": "jobs", ...}
local ok, err = pcall(function()
  local list = dfh_arr()
  local by_type = {}
  local node = df.global.world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    local job = node.item
    if job ~= nil then
      local tname = tostring(df.job_type[job.job_type])
      by_type[tname] = (by_type[tname] or 0) + 1
      list[#list+1] = {
        id = job.id,
        type = tname,
        -- Numeric job_type + reaction_name, so the material
        -- fail-fast can count jobs already queued (a brew is
        -- CustomReaction + BREW_DRINK_FROM_PLANT; the name alone
        -- cannot tell a brew from a MAKE WOODEN BED). Without
        -- these the model queued 4 brews against 2 empty barrels
        -- (run #12): the Materials line said "enough for 2 brews"
        -- even after 2 were already queued.
        job_type = job.job_type,
        reaction = dfh_try(function() return job.reaction_name end,
                           nil),
        -- The job's display name (dfhack.job.getName — the same
        -- name the game prints in a cancellation announcement,
        -- e.g. "Brew drink from plant", "Make wooden bed"). The
        -- daemon matches a cancellation to the task's own job by
        -- this name: the job_type/reaction pair cannot do it (a
        -- brew and a bed are both CustomReaction, and the
        -- announcement never carries the job id).
        name = dfh_try(function() return dfhack.job.getName(job) end,
                       nil),
        pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z}),
        suspend = dfh_try(function() return job.flags.suspend end, nil),
        repeat_ = dfh_try(function() return job.flags.repeat_ end, nil),
        -- Bare-plain-jobs (2026-12-04): how many job_items the
        -- job carries (0 for a bare plain job). A plain job with
        -- no job_items runs its timer and vanishes producing
        -- nothing — the postcondition's task checks fail a queued
        -- job that carries 0 items instead of passing it as
        -- "queued", which is what masked the make_slab defect.
        -- Reaction jobs always carry their reagents' items.
        job_item_count = dfh_try(function()
          return #job.job_items
        end, nil),
        -- LP-26 Run B, 2026-12-02: the claiming worker's unit id
        -- (nil when no dwarf has taken the job). A job carries a
        -- UNIT_WORKER general_ref once a dwarf takes it — live:
        -- MakeCrafts/Fish/Drink/CustomReaction carried one while
        -- 219 of 220 GatherPlants jobs carried none. Without this
        -- field the harness could not tell "waiting for a hand"
        -- from "a dwarf is on it", so a 200-job pileup read as
        -- one stalled queue instead of 219 unclaimed jobs.
        worker = dfh_try(function()
          for _, ref in ipairs(job.general_refs) do
            if tostring(df.general_ref_type[ref:getType()])
                == 'UNIT_WORKER' then
              return ref.unit_id
            end
          end
          return nil
        end, nil),
      }
    end
    node = node.next
  end
  local counts = dfh_arr()
  for k, v in pairs(by_type) do counts[#counts+1] = {type = k, count = v} end
  table.sort(counts, function(a, b) return a.count > b.count end)
  local orders = dfh_arr()
  for _, o in ipairs(df.global.world.manager_orders) do
    local d = dfh_dump(o)
    d.job_type_name = dfh_try(function()
      return tostring(df.job_type[o.job_type])
    end, nil)
    orders[#orders+1] = d
  end
  result = {
    ok = true, section = 'jobs',
    jobs = {
      list = list,
      count = #list,
      counts_by_type = counts,
      manager_orders = orders,
      manager_order_count = #orders,
    },
  }
end)
if not ok then
  result = {ok = false, section = 'jobs', error = tostring(err)}
end
dfh_print(result)
