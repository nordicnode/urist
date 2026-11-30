-- act_link_lever.lua — create a LinkBuildingToTrigger job (LEVER-1).
-- PARAMS: lever_id (int), target_id (int), mechanism_ids (array of
-- exactly 2 item ids: [lever-end, target-end]).
-- This is the ONE link route (Mikey, 2026-11-29): a real in-game job
-- a mechanic works. It NEVER moves items or writes refs itself —
-- this file contains no item-moving or ref-writing call.
-- The shape mirrors the commented-out makeJob call in
-- gui/advfort.lua LinkBuilding (~1073-1081) and its two helpers:
--   assign_link_refs (advfort.lua:1012-1019): holder ref to the
--     lever + triggertarget ref to the target.
--   assign_link_roles (advfort.lua:1020-1027): job.items[0].role =
--     LinkToTarget, job.items[1].role = LinkToTrigger.
-- The role-to-building mapping looks backwards and is NOT a bug:
-- the LinkToTarget item ends up IN THE LEVER carrying a
-- BUILDING_TRIGGERTARGET ref to the target; the LinkToTrigger item
-- ends up IN THE TARGET carrying a BUILDING_TRIGGER ref to the
-- lever, and is the entry in the lever's linked_mechanisms
-- (advfort.lua:1028-1049 is the record of that end state — the
-- read-back spec, never the construction route).
-- Hard-won act_job.lua lessons applied here: linkIntoWorld(job,
-- true) — the 1-arg call is a no-op that leaves a corrupt -1 id —
-- and the BUILDING_HOLDER ref with a fail-fast getHolder check
-- (a job without it segfaults the game when a dwarf claims it,
-- run #12/#13/#14, 2026-11-27). Job pos is the lever center.
-- PROVEN live 2026-11-30 on the scratch fort (Udibendok,
-- region5): job 1301 linked lever 8 to door 9, the link read
-- back complete, and two pulls moved the door closed→open→
-- closed (lever1-probe-redo/PROBE-REPORT.md). Prints one JSON
-- object.
local ok, err = pcall(function()
  local lever_id = PARAMS.lever_id
  local target_id = PARAMS.target_id
  local mech_ids = PARAMS.mechanism_ids
  if type(lever_id) ~= 'number' then error('lever_id must be an int') end
  if type(target_id) ~= 'number' then error('target_id must be an int') end
  if lever_id == target_id then error('lever_id and target_id must differ') end
  if type(mech_ids) ~= 'table' or #mech_ids ~= 2 then
    error('mechanism_ids must be an array of exactly 2 item ids')
  end
  local lever = df.building.find(lever_id)
  if lever == nil then error('no building #' .. tostring(lever_id)) end
  if lever:getType() ~= df.building_type.Trap then
    error('building #' .. tostring(lever_id) .. ' is not a trap building')
  end
  if lever:getSubtype() ~= df.trap_type.Lever then
    error('building #' .. tostring(lever_id) .. ' is not a lever')
  end
  if lever.jobs == nil then
    error('lever #' .. tostring(lever_id) .. ' takes no jobs')
  end
  local target = df.building.find(target_id)
  if target == nil then error('no building #' .. tostring(target_id)) end
  local mechs = {}
  for i = 1, 2 do
    local mid = mech_ids[i]
    if type(mid) ~= 'number' then error('mechanism_ids[' .. i .. '] must be an int') end
    local item = df.item.find(mid)
    if item == nil then error('no item #' .. tostring(mid)) end
    if item:getType() ~= df.item_type.TRAPPARTS then
      error('item #' .. tostring(mid) .. ' is not a mechanism (TRAPPARTS)')
    end
    if item.flags.in_job then
      error('item #' .. tostring(mid) .. ' is already in a job')
    end
    if item.flags.in_building then
      error('item #' .. tostring(mid) .. ' is already in a building')
    end
    mechs[i] = item
  end
  if mechs[1] == mechs[2] then
    error('mechanism_ids must be two distinct items')
  end
  local job = df.job:new()
  job.job_type = df.job_type.LinkBuildingToTrigger
  job.pos.x = lever.centerx
  job.pos.y = lever.centery
  job.pos.z = lever.z
  job.completion_timer = -1
  -- Job-item filters (advfort input_filter_defaults): two
  -- TRAPPARTS, quantity 1 each. The game assigns these to the
  -- job.items refs below; the filters are what the mechanic's
  -- claim logic matches against.
  for _ = 1, 2 do
    local ji = df.job_item:new()
    ji.item_type = df.item_type.TRAPPARTS
    ji.item_subtype = -1
    ji.mat_type = -1
    ji.mat_index = -1
    ji.quantity = 1
    ji.flags2.allow_artifact = true
    job.job_items:insert('#', ji)
  end
  -- Assigned items with roles (advfort assign_link_roles):
  -- items[0] LinkToTarget = the lever-end mechanism,
  -- items[1] LinkToTrigger = the target-end mechanism.
  -- DFHack Lua vectors are 0-based: job_item_idx 0 and 1.
  job.items:insert('#', {new=true, item=mechs[1],
    role=df.job_item_ref.T_role.LinkToTarget, job_item_idx=0})
  job.items:insert('#', {new=true, item=mechs[2],
    role=df.job_item_ref.T_role.LinkToTrigger, job_item_idx=1})
  -- General refs (advfort assign_link_refs): holder = the lever,
  -- triggertarget = the device. The holder ref is also the one
  -- act_job.lua proved a job needs or the game segfaults when a
  -- dwarf claims it.
  local holder = df.general_ref_building_holderst:new()
  holder.building_id = lever.id
  job.general_refs:insert('#', holder)
  local trig = df.general_ref_building_triggertargetst:new()
  trig.building_id = target.id
  job.general_refs:insert('#', trig)
  dfhack.job.linkIntoWorld(job, true)
  lever.jobs:insert('#', job)
  -- Fail fast: a link job without a holder is corrupt and will
  -- kill the game when a dwarf works it (see act_job.lua).
  local got = dfhack.job.getHolder(job)
  if got == nil or got.id ~= lever.id then
    error('job #' .. tostring(job.id) .. ' has no BUILDING_HOLDER ref')
  end
  result = {ok = true, action = 'link-lever',
    job_id = job.id, job_type = 'LinkBuildingToTrigger',
    lever_id = lever.id, target_id = target.id,
    mechanism_ids = dfh_arr({mechs[1].id, mechs[2].id}),
    roles = {LinkToTarget = mechs[1].id,
             LinkToTrigger = mechs[2].id}}
end)
if not ok then
  result = {ok = false, action = 'link-lever', error = tostring(err)}
end
dfh_print(result)
