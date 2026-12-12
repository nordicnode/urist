-- repair_workshop_jobs.lua — heal a building whose jobs list is
-- headed by a job nobody in the fort can claim (VG-21).
--
-- Mechanism, proven live 2026-12-12 (proof/vg21-zombie/PROOF.md):
-- workshop dispatch is head-of-line. An unclaimable head job
-- blocks every valid job behind it indefinitely (FireCatapult
-- head at a Carpenters workshop: make_bed behind it unclaimed
-- for 9,124 ticks with the carpenter idle; the same bed claimed
-- within one poll once the head was erased). A suspended head
-- does NOT block (dispatch skips it), and a mismatched-but-
-- claimable head (ConstructMechanisms at Carpenters) clears
-- itself, and a FireCatapult head clears if a SIEGEOPERATE
-- dwarf exists (migrant Zasit claimed three in leg 5) — the
-- poison is a head nobody present can claim: the original
-- fort and probe 2 had no siege operator, so it blocked
-- indefinitely. A siege job never belongs on a workshop
-- queue regardless (q-menu/manager cannot create one there;
-- only a harness bug can), so erasing it is exact.
--
-- dfhack.job.removeJob does NOT remove such a job: it is the
-- job cancel vmethod — it detaches attached items (claimed
-- bed job items 1 -> 0, then the worker re-fetched and
-- completed it) but leaves the job in BOTH building.jobs and
-- world.jobs.list, fully listed and still blocking (zero
-- scalar diff on an unclaimed job, paused). The original
-- VG-21 "zombie" reading (removeJob deletes the struct, the
-- listing lingers) is wrong: nothing was deleted, the
-- FireCatapult jobs were simply never claimable at a
-- Mechanics workshop and removeJob never took them off the
-- list. The repair is the cancel the q-menu performs: erase
-- the building.jobs entry AND unlink the world-list node.
-- The struct is deliberately NOT deleted (manual unlink+delete
-- crashed DF once, 2026-11-25/26); the leaked struct is inert
-- — live-proven dispatch resumes and no crash followed.
--
-- Poison criteria (strict; a legit queued job is never erased):
--   * a siege-engine job (LoadCatapult/LoadBallista/
--     FireCatapult/FireBallista — live ids 137-140) listed on
--     a building that is not a SiegeEngine (FireCatapult
--     live-proven blocking with no SIEGEOPERATE dwarf; the
--     other three are the same siege-engine family), or
--   * a building.jobs entry whose job id is absent from
--     world.jobs.list (a true zombie listing).
-- A poison entry with a worker (UNIT_WORKER ref) or attached
-- items is reported unrepairable and left untouched: erasing
-- under a dwarf could strand its current_job/items. The
-- caller journals it and retries on a later scan.
-- No fort loaded is a clean no-op scan (scanned 0); the caller
-- keeps the repair pending in that case.
-- Prints one JSON object.
local ok, err = pcall(function()
  local removed = dfh_arr()
  local unrepairable = dfh_arr()
  local scanned_buildings, scanned_jobs = 0, 0
  local world = df.global.world
  if world == nil or world.jobs == nil
      or world.buildings == nil then
    result = {ok = true, action = 'repair-workshop-jobs',
      scanned_buildings = 0, scanned_building_jobs = 0,
      removed = removed, unrepairable = unrepairable}
    return
  end
  -- World-list membership + node per job id, for the zombie
  -- test and the unlink.
  local node_by_id = {}
  local node = world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    if node.item ~= nil then node_by_id[node.item.id] = node end
    node = node.next
  end
  local siege_jobs = {
    [df.job_type.LoadCatapult] = true,
    [df.job_type.LoadBallista] = true,
    [df.job_type.FireCatapult] = true,
    [df.job_type.FireBallista] = true}
  for _, b in ipairs(world.buildings.all) do
    local has_jobs, njobs = pcall(function() return #b.jobs end)
    if has_jobs and njobs ~= nil then
      scanned_buildings = scanned_buildings + 1
      local btype = b:getType()
      -- Backwards: erasing by index shifts later entries.
      for idx = njobs - 1, 0, -1 do
        local job = b.jobs[idx]
        if job ~= nil then
          scanned_jobs = scanned_jobs + 1
          local reason = nil
          if siege_jobs[job.job_type]
              and btype ~= df.building_type.SiegeEngine then
            reason = 'siege-engine job on a non-siege building'
          elseif node_by_id[job.id] == nil then
            reason = 'building job absent from world jobs list'
          end
          if reason ~= nil then
            local worker = nil
            for _, ref in ipairs(job.general_refs) do
              if tostring(df.general_ref_type[ref:getType()])
                  == 'UNIT_WORKER' then
                worker = ref.unit_id
              end
            end
            local entry = {
              building_id = b.id,
              building_type = tostring(df.building_type[btype]),
              job_id = job.id,
              job_type = tostring(df.job_type[job.job_type]),
              reason = reason,
              was_suspended = job.flags.suspend == true}
            if worker ~= nil or #job.items > 0 then
              entry.reason = reason .. ' but claimed (worker '
                .. tostring(worker) .. ', items '
                .. tostring(#job.items) .. ')'
              unrepairable[#unrepairable + 1] = entry
            else
              b.jobs:erase(idx)
              local wnode = node_by_id[job.id]
              if wnode ~= nil then
                if wnode.prev ~= nil then
                  wnode.prev.next = wnode.next
                end
                if wnode.next ~= nil then
                  wnode.next.prev = wnode.prev
                end
                node_by_id[job.id] = nil
              end
              removed[#removed + 1] = entry
            end
          end
        end
      end
    end
  end
  result = {ok = true, action = 'repair-workshop-jobs',
    scanned_buildings = scanned_buildings,
    scanned_building_jobs = scanned_jobs,
    removed = removed, unrepairable = unrepairable}
end)
if not ok then
  result = {ok = false, action = 'repair-workshop-jobs',
            error = tostring(err)}
end
dfh_print(result)
