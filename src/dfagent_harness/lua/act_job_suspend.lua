-- act_job_suspend.lua — set or clear a job's suspend flag (VG-23).
-- PARAMS: job_id (int, the df.job id), suspend (bool).
-- Walks df.global.world.jobs.list for the job (the same walk
-- jobs.lua uses) and sets job.flags.suspend.
--
-- Suspending must also DETACH the worker (VG-35 attempt 5, live
-- 2026-12-12): the flag alone does not interrupt the dwarf on
-- the job. Rakust's StoreItemInStockpile jobs #88/#114/#135/#140
-- were each flag-suspended by rule 1e2 (journal decisions
-- 20/53/66/77, ok=1) and he worked every one to completion,
-- took the next haul instead of the pending mechanic
-- construction, and each completed job was pruned from the
-- resume map — the mechanic workshop sat at stage 0. The old
-- claim "the dwarf abandons it and goes idle" is false for a
-- job already in progress. dfhack.job.removeWorker(job, 0)
-- detaches the worker (index 0; a unit argument is rejected —
-- "integer expected", live 2026-12-12): after it, the job stays
-- listed suspended with no worker and Rakust took the pending
-- ConstructBuilding within 40 ticks. Resume only clears the
-- flag; the game re-dispatches the job.
--
-- NEVER remove the job: dfhack.job.removeJob does not remove an
-- unclaimed job (VG-21, proven live 2026-12-12: items detach,
-- listing and dispatch remain), and a manual unlink+delete of a
-- job struct crashed the game once.
-- Prints one JSON object.
local ok, err = pcall(function()
  local jid = PARAMS.job_id
  if type(jid) ~= 'number' then error('job_id must be an int') end
  if PARAMS.suspend ~= true and PARAMS.suspend ~= false then
    error('suspend must be a bool')
  end
  local target = nil
  local node = df.global.world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    local job = node.item
    if job ~= nil and job.id == jid then
      target = job
      break
    end
    node = node.next
  end
  if target == nil then
    result = {ok = false, action = 'job-suspend', kind = 'precondition',
      error = 'no job #' .. tostring(jid)}
    return
  end
  local was = target.flags.suspend
  target.flags.suspend = PARAMS.suspend
  local worker_removed = nil
  if PARAMS.suspend then
    local worker = dfhack.job.getWorker(target)
    if worker ~= nil then
      worker_removed = worker.id
      dfhack.job.removeWorker(target, 0)
    end
  end
  result = {ok = true, action = 'job-suspend', job_id = jid,
    job_type = tostring(df.job_type[target.job_type]),
    suspend = PARAMS.suspend, was = was,
    worker_removed = worker_removed}
end)
if not ok then
  result = {ok = false, action = 'job-suspend', error = tostring(err)}
end
dfh_print(result)
