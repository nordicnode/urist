-- act_order.lua — create or remove a manager order.
-- PARAMS: mode ('create'|'remove'), job_type (df.job_type name, create
-- only), amount (create only), order_id (remove only),
-- mat_type / mat_index (create only, optional; default -1),
-- item_type (df.item_type NAME, e.g. 'WEAPON', create only,
-- optional) / item_subtype (create only, optional; default -1).
-- Create follows DFHack's own workorder.lua pattern: take the next id
-- from world.manager_order_next_id, fill a fresh df.manager_order, insert
-- it into world.manager_orders. Frequency is OneTime; validation is left
-- to the game (the manager noble validates orders on ticks — an order
-- with validated=false will not dispatch until then; see docs/ACTIONS.md).
-- Material specificity (live 2026-12-04, smelt-ore track): a SmeltOre
-- order with mat_index -1 dispatches as "Smelt unknown material Ore" —
-- it completes vacuously, consuming 1 fuel + 1 arbitrary boulder
-- (a hornblende) and producing NO bar. A working SmeltOre order names
-- the ore: mat_type 0 (inorganic), mat_index the ore's index in
-- raws.inorganics (0-based; the gold boulder's own mat_index is 189).
-- Item specificity (live 2026-12-04, full-industry-chain track): a
-- MakeWeapon order names its weapon — item_type the df.item_type
-- name ('WEAPON'), item_subtype the weapon's 0-based index in
-- raws.itemdefs.weapons (short sword is 3; resolve live, never
-- guess — a naive ipairs scan reads one too low). A bare MakeWeapon
-- order (item_subtype -1) names no weapon: the Python side refuses
-- it, like the bare SmeltOre order.
-- Prints one JSON object.
local ok, err = pcall(function()
  local w = df.global.world
  if PARAMS.mode == 'create' then
    local jt = df.job_type[PARAMS.job_type]
    if jt == nil then error('unknown job type: ' .. tostring(PARAMS.job_type)) end
    if PARAMS.amount == nil or PARAMS.amount < 1 then
      error('amount must be >= 1')
    end
    local id = w.manager_order_next_id
    w.manager_order_next_id = w.manager_order_next_id + 1
    local o = df.manager_order:new()
    o.id = id
    o.job_type = jt
    o.amount_left = PARAMS.amount
    o.amount_total = PARAMS.amount
    o.frequency = df.manager_order.T_frequency.OneTime
    if PARAMS.mat_type ~= nil then o.mat_type = PARAMS.mat_type end
    if PARAMS.mat_index ~= nil then o.mat_index = PARAMS.mat_index end
    if PARAMS.item_type ~= nil then
      local it = df.item_type[PARAMS.item_type]
      if it == nil then
        error('unknown item type: ' .. tostring(PARAMS.item_type))
      end
      o.item_type = it
    end
    if PARAMS.item_subtype ~= nil then
      -- A subtype outside the itemdefs table is the same abort
      -- shape as -1 (index before/past the table) when DF
      -- renders the order or the dispatched job. Validate
      -- against this world's raws before inserting anything.
      if type(PARAMS.item_subtype) ~= 'number'
          or PARAMS.item_subtype < 0 then
        error('item_subtype must be a 0-based raws index, got '
              .. tostring(PARAMS.item_subtype))
      end
      if PARAMS.item_type == nil then
        error('item_subtype without item_type names no item')
      end
      local nsub = dfhack.items.getSubtypeCount(o.item_type)
      if PARAMS.item_subtype >= nsub then
        error('item_subtype ' .. tostring(PARAMS.item_subtype)
              .. ' out of range for ' .. PARAMS.item_type
              .. ' (' .. tostring(nsub)
              .. ' subtypes in this world\'s raws)')
      end
      o.item_subtype = PARAMS.item_subtype
    end
    w.manager_orders:insert('#', o)
    result = {ok = true, action = 'order', mode = 'create', id = id,
      job_type = PARAMS.job_type,
      mat_type = o.mat_type, mat_index = o.mat_index,
      item_type = o.item_type, item_subtype = o.item_subtype,
      amount_left = o.amount_left, amount_total = o.amount_total}
  elseif PARAMS.mode == 'remove' then
    local idx = nil
    for i = 0, #w.manager_orders - 1 do
      if w.manager_orders[i].id == PARAMS.order_id then idx = i break end
    end
    if idx == nil then
      result = {ok = false, action = 'order', kind = 'precondition',
        error = 'no manager order with id ' .. tostring(PARAMS.order_id)}
      return
    end
    local gone = w.manager_orders[idx]
    local jt = tostring(df.job_type[gone.job_type])
    w.manager_orders:erase(idx)
    gone:delete()
    result = {ok = true, action = 'order', mode = 'remove',
      id = PARAMS.order_id, job_type = jt}
  else
    error('unknown mode: ' .. tostring(PARAMS.mode))
  end
end)
if not ok then
  result = {ok = false, action = 'order', error = tostring(err)}
end
dfh_print(result)
