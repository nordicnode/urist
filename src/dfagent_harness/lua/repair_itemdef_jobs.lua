-- repair_itemdef_jobs.lua — remediate jobs/orders already in a save
-- whose item_type/item_subtype would make DF read
-- raws.itemdefs.<type>[-1] while rendering the job/order name and
-- abort (2026-12-08: garment jobs queued before the product_item
-- fix, ~8 s after every unpause). Fixing the queue path does not
-- heal a save that already carries such a job, so this scan runs
-- before the daemon first unpauses (and again whenever a fort
-- change makes it pending).
--
-- PARAMS: products (array of {job_type=int, item_type=NAME,
--   subtype=NAME} — the garment specs, from actions.JOB_SPECS, the
--   single source of truth; the subtype NAME is resolved against
--   this world's raws, never a cached index),
--   weapon_job_type (int, MakeWeapon).
--
-- Repair policy:
--   * garment job/order with an invalid product pair (wrong
--     item_type, subtype < 0 or >= subtype count): rewrite the
--     pair from the spec. The job type itself names the garment,
--     so the repair is exact, not a guess.
--   * MakeWeapon ORDER with an invalid pair: remove the order
--     (the act_order.lua erase+delete pattern). Which weapon it
--     meant is unknowable, and a bare order is the shape followed
--     by aborts live 2026-12-04; removing it loses only the order.
--   * MakeWeapon JOB with an invalid pair, or a garment job whose
--     subtype name is absent from this world's raws:
--     UNREPAIRABLE. The job is left untouched — removeJob leaves a
--     zombie listing that poisons workshop dispatch (VG-21) and
--     suspending does not stop the name render — and reported, so
--     the caller keeps the game paused instead of unpausing into
--     the abort.
-- A valid pair is never rewritten (a q-menu job for a different
-- garment of the same type keeps its own subtype).
-- No fort loaded (world.jobs nil) is a clean no-op scan, reported
-- as scanned 0 — the caller keeps the repair pending in that case
-- only if it knows a fort should be there.
-- Prints one JSON object.
local ok, err = pcall(function()
  local repaired = dfh_arr()
  local removed_orders = dfh_arr()
  local unrepairable = dfh_arr()
  local scanned_jobs, scanned_orders = 0, 0

  -- Resolve every spec product once, before touching anything: a
  -- name absent from this world's raws makes that job type
  -- unrepairable, never a guessed index.
  local by_job_type = {}
  for _, spec in ipairs(PARAMS.products or {}) do
    local entry = {item_type_name = spec.item_type,
                   subtype_name = spec.subtype}
    local itype = df.item_type[spec.item_type]
    if itype ~= nil then
      entry.item_type = itype
      local n = dfhack.items.getSubtypeCount(itype)
      entry.subtype_count = n
      for i = 0, n - 1 do
        local def = dfhack.items.getSubtypeDef(itype, i)
        if def ~= nil and tostring(def.name) == spec.subtype then
          entry.item_subtype = i
          break
        end
      end
    end
    by_job_type[spec.job_type] = entry
  end
  local weapon_jt = PARAMS.weapon_job_type

  local function pair_valid(item_type, item_subtype, want_type)
    if item_type ~= want_type then return false end
    if type(item_subtype) ~= 'number' or item_subtype < 0 then
      return false
    end
    return item_subtype < dfhack.items.getSubtypeCount(item_type)
  end

  local world = df.global.world
  if world ~= nil and world.jobs ~= nil and world.jobs.list ~= nil then
    local node = world.jobs.list
    local guard = 0
    while node ~= nil and guard < 100000 do
      guard = guard + 1
      local job = node.item
      if job ~= nil then
        scanned_jobs = scanned_jobs + 1
        local spec = by_job_type[job.job_type]
        if spec ~= nil then
          if not pair_valid(job.item_type, job.item_subtype,
                            spec.item_type) then
            if spec.item_type ~= nil
                and spec.item_subtype ~= nil then
              repaired[#repaired+1] = {
                kind = 'job', id = job.id,
                job_type = tostring(df.job_type[job.job_type]),
                was_item_type = job.item_type,
                was_item_subtype = job.item_subtype,
                item_type = spec.item_type_name,
                subtype = spec.subtype_name,
                item_subtype = spec.item_subtype}
              job.item_type = spec.item_type
              job.item_subtype = spec.item_subtype
            else
              unrepairable[#unrepairable+1] = {
                kind = 'job', id = job.id,
                job_type = tostring(df.job_type[job.job_type]),
                item_type = job.item_type,
                item_subtype = job.item_subtype,
                reason = 'no ' .. tostring(spec.item_type_name)
                  .. ' subtype named '
                  .. tostring(spec.subtype_name)
                  .. ' in this world\'s raws'}
            end
          end
        elseif job.job_type == weapon_jt then
          local wtype = df.item_type.WEAPON
          if not pair_valid(job.item_type, job.item_subtype,
                            wtype) then
            unrepairable[#unrepairable+1] = {
              kind = 'job', id = job.id,
              job_type = tostring(df.job_type[job.job_type]),
              item_type = job.item_type,
              item_subtype = job.item_subtype,
              reason = 'MakeWeapon job names no valid weapon; '
                .. 'which weapon it meant is unknowable'}
          end
        end
      end
      node = node.next
    end
  end

  if world ~= nil and world.manager_orders ~= nil then
    -- Walk backwards: removing a bare MakeWeapon order erases by
    -- index, which would shift every later order under a forward
    -- walk.
    for idx = #world.manager_orders - 1, 0, -1 do
      local o = world.manager_orders[idx]
      scanned_orders = scanned_orders + 1
      local spec = by_job_type[o.job_type]
      if spec ~= nil then
        if not pair_valid(o.item_type, o.item_subtype,
                          spec.item_type) then
          if spec.item_type ~= nil and spec.item_subtype ~= nil then
            repaired[#repaired+1] = {
              kind = 'order', id = o.id,
              job_type = tostring(df.job_type[o.job_type]),
              was_item_type = o.item_type,
              was_item_subtype = o.item_subtype,
              item_type = spec.item_type_name,
              subtype = spec.subtype_name,
              item_subtype = spec.item_subtype}
            o.item_type = spec.item_type
            o.item_subtype = spec.item_subtype
          else
            unrepairable[#unrepairable+1] = {
              kind = 'order', id = o.id,
              job_type = tostring(df.job_type[o.job_type]),
              item_type = o.item_type,
              item_subtype = o.item_subtype,
              reason = 'no ' .. tostring(spec.item_type_name)
                .. ' subtype named ' .. tostring(spec.subtype_name)
                .. ' in this world\'s raws'}
          end
        end
      elseif o.job_type == weapon_jt then
        if not pair_valid(o.item_type, o.item_subtype,
                          df.item_type.WEAPON) then
          removed_orders[#removed_orders+1] = {
            kind = 'order', id = o.id,
            job_type = tostring(df.job_type[o.job_type]),
            item_type = o.item_type,
            item_subtype = o.item_subtype,
            reason = 'bare MakeWeapon order names no weapon'}
          world.manager_orders:erase(idx)
          o:delete()
        end
      end
    end
  end

  result = {ok = true, action = 'repair-itemdef-jobs',
    scanned_jobs = scanned_jobs, scanned_orders = scanned_orders,
    repaired = repaired, removed_orders = removed_orders,
    unrepairable = unrepairable}
end)
if not ok then
  result = {ok = false, action = 'repair-itemdef-jobs',
            error = tostring(err)}
end
dfh_print(result)
