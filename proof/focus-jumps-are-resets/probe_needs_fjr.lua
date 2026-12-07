-- probe_needs_fjr.lua: RAW game read of every citizen's needs.
-- Independent of the harness's units.lua rendering: reads
-- soul.personality.needs[].focus_level straight from the game,
-- plus each citizen's current job and labors, so a focus jump can
-- be attributed to the job the dwarf was doing. Prints one JSON
-- object via dfh_print (json.lua prelude is prepended by the
-- caller, same as observe.py).
local year_tick = df.global.cur_year_tick
local month = math.floor(year_tick / 33600) + 1
local day = math.floor((year_tick % 33600) / 1200) + 1
local citizens = dfh_arr()
for _, u in ipairs(df.global.world.units.active) do
  if dfhack.units.isCitizen(u, true)
      and not dfhack.units.isDead(u)
      and not dfhack.units.isGhost(u) then
    local soul = u.status.current_soul
    local needs = dfh_arr()
    if soul then
      for _, n in ipairs(soul.personality.needs) do
        needs[#needs + 1] = {
          need = tostring(df.need_type[n.id]),
          level = n.need_level,
          focus = n.focus_level,
        }
      end
    end
    local labors = dfh_arr()
    for k, v in pairs(u.status.labors) do
      if v then labors[#labors + 1] = tostring(k) end
    end
    table.sort(labors)
    local job = u.job.current_job
    citizens[#citizens + 1] = {
      id = u.id,
      name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
      labors = labors,
      job_type = job and tostring(df.job_type[job.job_type]) or nil,
      job_id = job and job.id or nil,
      needs = needs,
    }
  end
end
-- Active jobs with workers, for completion attribution: a job id
-- present in one sample and gone in the next completed (or was
-- cancelled) between them. world.jobs.list is a LINKED list, not
-- an array — walk node.item like jobs.lua does.
local jobs = dfh_arr()
local node = df.global.world.jobs.list
local guard = 0
while node ~= nil and guard < 100000 do
  guard = guard + 1
  local j = node.item
  if j ~= nil then
    -- The claiming worker's unit id: a job carries a UNIT_WORKER
    -- general_ref once a dwarf takes it (jobs.lua, LP-26 Run B).
    local worker = dfh_try(function()
      for _, ref in ipairs(j.general_refs) do
        if tostring(df.general_ref_type[ref:getType()])
            == 'UNIT_WORKER' then
          return ref.unit_id
        end
      end
      return nil
    end, nil)
    jobs[#jobs + 1] = {
      id = j.id,
      job_type = tostring(df.job_type[j.job_type]),
      worker = worker,
    }
  end
  node = node.next
end
dfh_print({
  ok = true,
  tick = df.global.world.frame_counter,
  year = df.global.cur_year,
  year_tick = year_tick,
  date = string.format('%d-%02d-%02d', df.global.cur_year, month, day),
  paused = df.global.pause_state,
  citizens = citizens,
  jobs = jobs,
})
