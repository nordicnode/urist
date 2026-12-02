-- probe_job_dump.lua — full struct dump for jobs by id, to compare
-- an unclaimable job against a claimed one field by field.
-- PARAMS: job_ids (array of numbers). Prints one JSON object.
-- Read-only: never mutates jobs or designations.
local ok, err = pcall(function()
  local out = {ok = true, probe = 'job_dump', jobs = dfh_arr()}
  local wanted = {}
  for _, id in ipairs(PARAMS.job_ids) do wanted[id] = true end
  local node = df.global.world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    local job = node.item
    if job ~= nil and wanted[job.id] then
      local refs = dfh_arr()
      for _, ref in ipairs(job.general_refs) do
        refs[#refs+1] = {
          type = tostring(df.general_ref_type[ref:getType()]),
          unit_id = dfh_try(function() return ref.unit_id end, nil)}
      end
      local srefs = dfh_arr()
      for _, ref in ipairs(job.specific_refs) do
        srefs[#srefs+1] = tostring(df.specific_ref_type[ref:getType()])
      end
      local items = dfh_arr()
      for _, ji in ipairs(job.job_items) do
        items[#items+1] = dfh_dump(ji)
      end
      out.jobs[#out.jobs+1] = {
        id = job.id,
        type = tostring(df.job_type[job.job_type]),
        job_type_num = job.job_type,
        pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z}),
        fields = dfh_dump(job),
        flags = dfh_dump(job.flags),
        general_refs = refs,
        specific_refs = srefs,
        job_items = items,
        worker = dfh_try(function()
          local w = dfhack.job.getWorker(job)
          return w and w.id or nil
        end, nil),
      }
    end
    node = node.next
  end
  dfh_print(out)
end)
if not ok then dfh_print({ok = false, probe = 'job_dump',
                          error = tostring(err)}) end
