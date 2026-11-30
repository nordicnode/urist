-- probe_link.lua — read back a lever link (LEVER-1).
-- PARAMS: lever_id (int), target_id (int).
-- Emits the link state for levers.verify_link_readback: each
-- building's contained items with their general refs, the lever's
-- linked_mechanisms, the lever state, and the door flag for
-- Door/Hatch targets. Read-only: it moves nothing, writes
-- nothing, creates no job. Prints one JSON object.
local ok, err = pcall(function()
  local function refs_of(item)
    local refs = dfh_arr()
    for _, ref in ipairs(item.general_refs) do
      refs[#refs+1] = {
        ref_type = tostring(df.general_ref_type[ref:getType()]),
        building_id = dfh_try(function() return ref.building_id end, nil),
      }
    end
    return refs
  end
  local function items_of(bld)
    local items = dfh_arr()
    for _, item in ipairs(bld.contained_items) do
      items[#items+1] = {
        item_id = item.item.id,
        item_type = tostring(df.item_type[item.item:getType()]),
        refs = refs_of(item.item),
      }
    end
    return items
  end
  local lever = df.building.find(PARAMS.lever_id)
  if lever == nil then error('no building #' .. tostring(PARAMS.lever_id)) end
  local target = df.building.find(PARAMS.target_id)
  if target == nil then error('no building #' .. tostring(PARAMS.target_id)) end
  local linked = dfh_arr()
  for _, item in ipairs(lever.linked_mechanisms) do
    linked[#linked+1] = {
      item_id = item.id,
      item_type = tostring(df.item_type[item:getType()]),
    }
  end
  local lever_jobs = dfh_arr()
  for _, job in ipairs(lever.jobs) do
    lever_jobs[#lever_jobs+1] = {
      id = job.id,
      type = tostring(df.job_type[job.job_type]),
      suspend = dfh_try(function() return job.flags.suspend end, nil),
    }
  end
  result = {ok = true, probe = 'link',
    lever = {
      id = lever.id,
      type = tostring(df.building_type[lever:getType()]),
      trap_type = dfh_try(function()
        return tostring(df.trap_type[lever:getSubtype()]) end, nil),
      state = dfh_try(function() return lever.state end, nil),
      center = dfh_arr({lever.centerx, lever.centery, lever.z}),
      linked_mechanisms = linked,
      contained_items = items_of(lever),
      jobs = lever_jobs,
    },
    target = {
      id = target.id,
      type = tostring(df.building_type[target:getType()]),
      trap_type = dfh_try(function()
        return tostring(df.trap_type[target:getSubtype()]) end, nil),
      center = dfh_arr({target.centerx, target.centery, target.z}),
      contained_items = items_of(target),
      door_flags_operated_by_mechanisms = dfh_try(function()
        return target.door_flags.operated_by_mechanisms end, nil),
    }}
end)
if not ok then
  result = {ok = false, probe = 'link', error = tostring(err)}
end
dfh_print(result)
