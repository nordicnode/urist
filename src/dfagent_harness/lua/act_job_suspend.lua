-- act_job_suspend.lua — set or clear a job's suspend flag (VG-23).
-- PARAMS: job_id (int, the df.job id), suspend (bool).
-- Walks df.global.world.jobs.list for the job (the same walk
-- jobs.lua uses) and sets job.flags.suspend. Suspending is the
-- harness's established way to stop a job: the dwarf abandons it
-- and goes idle, and the job itself is untouched — it can be
-- resumed later with suspend=false. NEVER remove the job:
-- dfhack.job.removeJob does not remove an unclaimed job
-- (VG-21, proven live 2026-12-12: items detach, listing and
-- dispatch remain), and a
-- manual unlink+delete of a job struct crashed the game once.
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
  result = {ok = true, action = 'job-suspend', job_id = jid,
    job_type = tostring(df.job_type[target.job_type]),
    suspend = PARAMS.suspend, was = was}
end)
if not ok then
  result = {ok = false, action = 'job-suspend', error = tostring(err)}
end
dfh_print(result)
