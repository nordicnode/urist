-- probe_job_items.lua — dump a job's job_items in full.
-- PARAMS: job_type (name, e.g. 'ConstructBuilding') or job_id.
-- For each matching job: id, type, pos, worker, flags dump, and each
-- job_item dumped generically (dfh_dump) so mat/flags show as-is.
local ok, err = pcall(function()
  local out = dfh_arr()
  local node = df.global.world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    local job = node.item
    if job ~= nil then
      local match = false
      if PARAMS.job_id ~= nil and job.id == PARAMS.job_id then
        match = true
      elseif PARAMS.job_type ~= nil
        and tostring(df.job_type[job.job_type]) == PARAMS.job_type then
        match = true
      end
      if match then
        local items = dfh_arr()
        for _, ji in ipairs(job.job_items) do
          items[#items+1] = dfh_dump(ji)
        end
        local worker = nil
        for _, ref in ipairs(job.general_refs) do
          if tostring(df.general_ref_type[ref:getType()])
              == 'UNIT_WORKER' then
            worker = ref.unit_id
          end
        end
        out[#out+1] = {id = job.id,
          type = tostring(df.job_type[job.job_type]),
          pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z}),
          worker = worker,
          flags = dfh_dump(job.flags),
          job_items = items}
      end
    end
    node = node.next
  end
  result = {ok = true, probe = 'job_items', jobs = out}
end)
if not ok then
  result = {ok = false, probe = 'job_items', error = tostring(err)}
end
dfh_print(result)
