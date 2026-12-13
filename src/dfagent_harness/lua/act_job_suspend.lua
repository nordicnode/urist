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
-- job already in progress.
--
-- dfhack.job.removeWorker(job, cooldown) is NOT a general
-- detach: the shipped Lua API doc says it "Removes the worker
-- from the specified workshop job" — the second argument is a
-- workshop cooldown in ticks, not a worker index. It returns
-- false and changes nothing for a non-workshop job. Live
-- 2026-12-12 (hunger-preemption track, scratch): Mestthos on
-- GatherPlants #89 at hunger 39041 (the live decision-698
-- shape: Kûbuk hunger 39041 mid-GatherPlants #586, suspend
-- ok=0 "flag set but worker still on it") — removeWorker
-- returned false, the UNIT_WORKER general_ref and
-- unit.job.current_job both still named the job, paused, so
-- no re-attach race: the detach simply never happened. Every
-- eat-suspend of a claimed GatherPlants job failed this way
-- (live decisions 509-511, 544-546, 698, 699); the earlier
-- ok=1 gather suspends were jobs whose worker ref was not yet
-- attached at the before-read. StoreItemInStockpile is
-- building-linked, so removeWorker worked there (VG-35
-- attempt 5) and masked the general case.
--
-- General detach, proven live on the same scratch job paused:
-- erase the job's UNIT_WORKER general_ref(s) and clear the
-- worker's unit.job.current_job when it points at this job.
-- getWorker then reads nil, the job stays listed suspended,
-- the dwarf goes idle (and chained to a new gather, then Eat
-- at hunger ~41k — the chain gap the planner re-suspends),
-- and resume_job later re-dispatched the same job #89 ok.
-- removeWorker is still tried first (workshop jobs get the
-- game's own detach + cooldown semantics); the manual unlink
-- runs only when a worker remains after it. The result names
-- the detach route and the worker still attached afterwards
-- (worker_after), so a detach that did not take fails loudly
-- in the Python verification instead of reading as ok.
-- Resume only clears the flag; the game re-dispatches the job.
--
-- NEVER remove the job: dfhack.job.removeJob does not remove an
-- unclaimed job (VG-21, proven live 2026-12-12: items detach,
-- listing and dispatch remain), and a manual unlink+delete of a
-- job struct crashed the game once. Erasing the UNIT_WORKER
-- ref is not deleting the job struct.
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
  local detach = nil
  local worker_after = nil
  if PARAMS.suspend then
    local worker = dfhack.job.getWorker(target)
    if worker ~= nil then
      worker_removed = worker.id
      -- Workshop jobs: the game's own detach (cooldown 0).
      -- Non-workshop jobs: returns false, worker stays — the
      -- manual unlink below is the general route.
      if dfhack.job.removeWorker(target, 0)
          and dfhack.job.getWorker(target) == nil then
        detach = 'removeWorker'
      else
        local ref_units = {}
        for i = #target.general_refs - 1, 0, -1 do
          local ref = target.general_refs[i]
          if tostring(df.general_ref_type[ref:getType()])
              == 'UNIT_WORKER' then
            ref_units[#ref_units + 1] = ref.unit_id
            target.general_refs:erase(i)
          end
        end
        for _, uid in ipairs(ref_units) do
          local u = df.unit.find(uid)
          if u ~= nil and u.job.current_job ~= nil
              and u.job.current_job.id == jid then
            u.job.current_job = nil
          end
        end
        detach = 'unlink'
      end
    end
    local after = dfhack.job.getWorker(target)
    worker_after = after ~= nil and after.id or nil
  end
  result = {ok = true, action = 'job-suspend', job_id = jid,
    job_type = tostring(df.job_type[target.job_type]),
    suspend = PARAMS.suspend, was = was,
    worker_removed = worker_removed, detach = detach,
    worker_after = worker_after}
end)
if not ok then
  result = {ok = false, action = 'job-suspend', error = tostring(err)}
end
dfh_print(result)
