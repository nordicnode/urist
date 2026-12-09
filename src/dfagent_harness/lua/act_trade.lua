-- act_trade.lua — the caravan-leg trade helper (one file, ops by name).
--
-- Ops (PARAMS.op):
--   probe_depot     read every trade depot, caravan and trader
--                   (read-only; the fields are df-structures
--                   v0.47.05 building_tradedepotst / caravan_state).
--   probe_screen    read the open trade viewscreen
--                   (viewscreen_tradegoodsst: has_traders, lists,
--                   selected flags, counts, trade_reply).
--   enter           open the trade screen: cursor to the depot,
--                   BUILDJOB (the q menu), BUILDJOB_DEPOT_TRADE,
--                   then verify the focus. A screen that opens
--                   without traders is closed again and reported.
--   leave           close the trade screen (LEAVESCREEN).
--   select          set the selected flag (and optionally the count)
--                   on the broker (sell) or trader (buy) side.
--   confirm         feed TRADE_TRADE and read the reply enum.
--   move_goods      mark items for hauling to the depot by creating
--                   the game's own BringItemToDepot jobs (the recipe
--                   DFHack's 0.47 autotrade plugin uses).
--   request_trader  set the depot's trader_requested flag
--                   (building_tradedepotst.trade_flags).
--
-- Mechanism notes:
-- * Keys are fed with dfhack.gui.simulateInput (in-game interface
--   keys, the embark feed's mechanism), never X11 keystrokes.
-- * DFHack Lua vectors are 0-based; ipairs yields the real index.
-- * Every field read is inside pcall: a structure that does not
--   match the expected shape fails the op by name, it never guesses.
-- * This helper was NOT run against a live game in the worktree that
--   wrote it (no game there). The live steps are in
--   proof/trade-caravan-leg/PROOF.md; until they run, every result is
--   "the code says so", not "the game confirmed it".

local op = PARAMS.op

local function trade_screen(vs)
  return vs ~= nil and tostring(vs):find("tradegoods") ~= nil
end

local function focus()
  local ok, f = pcall(function() return dfhack.gui.getCurFocus() end)
  if not ok or f == nil then return "" end
  return tostring(f)
end

local function top()
  return dfhack.gui.getCurViewscreen()
end

local function send(vs, key)
  local ok, err = pcall(dfhack.gui.simulateInput, vs, key)
  if not ok then error("could not feed " .. tostring(key) .. ": "
                       .. tostring(err)) end
end

local function enum_name(tbl, value, fallback)
  local ok, name = pcall(function() return tbl[value] end)
  if ok and type(name) == "string" then return name end
  return fallback .. ":" .. tostring(value)
end

local function translated(unit)
  if unit == nil then return "" end
  local ok, name = pcall(dfhack.TranslateName, unit.name)
  if ok and type(name) == "string" then return name end
  return ""
end

-- The building's own centre; building_actual has centerx/centery.
local function centre(b)
  local cx = b.centerx
  local cy = b.centery
  if type(cx) ~= "number" or type(cy) ~= "number" then
    cx = math.floor((b.x1 + b.x2) / 2)
    cy = math.floor((b.y1 + b.y2) / 2)
  end
  return cx, cy, b.z
end

local function stack_count(item)
  -- A stack's size, whichever item API this DFHack build exposes.
  -- nil is honest: the post-trade check refuses to assume a count.
  local ok, n = pcall(function() return item:getStackSize() end)
  if ok and type(n) == "number" then return n end
  ok, n = pcall(function() return dfhack.items.getStackSize(item) end)
  if ok and type(n) == "number" then return n end
  return nil
end

local function depot_items(b)
  local out = {}
  local ok = pcall(function()
    for _, ref in ipairs(b.contained_items) do
      if ref.item ~= nil then
        out[#out + 1] = {id = ref.item.id,
                         count = stack_count(ref.item)}
      end
    end
  end)
  if not ok then return nil end
  return out
end

local function for_each_depot(fn)
  local ok = pcall(function()
    for _, b in ipairs(df.global.world.buildings.all) do
      if b ~= nil and b:getType() == df.building_type.TradeDepot then
        fn(b)
      end
    end
  end)
  if not ok then error("could not walk the buildings list") end
end

local function caravans()
  local list = nil
  pcall(function() list = df.global.ui.caravans end)
  if list == nil then
    pcall(function() list = df.global.plotinfo.caravans end)
  end
  if list == nil then error("no readable caravan list") end
  return list
end

-- Merchants on the map, and which of them stand at a depot centre.
local function merchants(cx, cy, cz)
  local out = {}
  local traders = {}
  local ok = pcall(function()
    for _, u in ipairs(df.global.world.units.all) do
      local is_merchant = false
      local okm, m = pcall(dfhack.units.isMerchant, u)
      if okm then
        is_merchant = m and true or false
      elseif u.flags1 ~= nil then
        pcall(function() is_merchant = u.flags1.merchant and true
                                 or false end)
      end
      if is_merchant and not u.flags1.dead then
        local job = u.job ~= nil and u.job.current_job or nil
        local jt = ""
        if job ~= nil then
          pcall(function() jt = df.job_type[job.job_type] end)
        end
        local at_depot = false
        if jt == "TradeAtDepot" and cx ~= nil then
          pcall(function()
            local dx = math.abs(u.pos.x - cx)
            local dy = math.abs(u.pos.y - cy)
            at_depot = dx <= 2 and dy <= 2 and u.pos.z == cz
          end)
        end
        out[#out + 1] = {unit_id = u.id, name = translated(u),
                         at_depot_job = at_depot and true or false,
                         job = jt}
        if at_depot then traders[#traders + 1] = u.id end
      end
    end
  end)
  if not ok then error("could not walk the units list") end
  return out, traders
end

local function side_rows(items, selected, counts)
  local rows = {}
  local ok = pcall(function()
    for i, item in ipairs(items) do
      local sel = false
      local cnt = nil
      pcall(function() sel = selected[i] and true or false end)
      pcall(function() cnt = counts[i] end)
      rows[#rows + 1] = {id = item.id, count = cnt,
                         selected = sel}
    end
  end)
  if not ok then error("could not read a trade-item list") end
  return rows
end

local function screen_dump(vs)
  local s = tostring(vs)
  local out = {ok = true, is_trade_screen = false, focus = focus()}
  if not trade_screen(vs) then return out end
  local has_traders = false
  pcall(function() has_traders = vs.has_traders and true or false end)
  local is_unloading = false
  pcall(function() is_unloading = vs.is_unloading and true or false end)
  local depot_id = nil
  pcall(function()
    if vs.depot ~= nil and vs.depot.id ~= nil then
      depot_id = vs.depot.id
    end
  end)
  local caravan_entity = nil
  pcall(function()
    if vs.caravan ~= nil and vs.caravan.entity ~= nil then
      caravan_entity = vs.caravan.entity
    end
  end)
  local trade_state = nil
  pcall(function()
    if vs.caravan ~= nil then
      trade_state = enum_name(df.caravan_state.T_trade_state,
                              vs.caravan.trade_state, "Unknown")
    end
  end)
  local reply = "Unknown"
  pcall(function()
    reply = enum_name(df.viewscreen_tradegoodsst.T_trade_reply,
                      vs.trade_reply, "Unknown")
  end)
  local has_offer = false
  pcall(function() has_offer = vs.has_offer ~= 0 end)
  local in_right = false
  pcall(function() in_right = vs.in_right_pane and true or false end)
  local counter = {}
  pcall(function()
    for _, item in ipairs(vs.counteroffer) do
      counter[#counter + 1] = item.id
    end
  end)
  out.is_trade_screen = true
  out.has_traders = has_traders
  out.is_unloading = is_unloading
  out.depot_id = depot_id
  out.caravan_entity = caravan_entity
  out.trade_state = trade_state
  out.trader_name = translated(vs.trader)
  out.broker_name = translated(vs.broker)
  out.trade_reply = reply
  out.has_offer = has_offer
  out.in_right_pane = in_right
  out.broker = side_rows(vs.broker_items, vs.broker_selected,
                         vs.broker_count)
  out.trader = side_rows(vs.trader_items, vs.trader_selected,
                         vs.trader_count)
  out.counteroffer = counter
  return out
end

local function run()
local result = nil

if op == "probe_depot" then
  local out = {ok = true, depots = {}, caravans = {},
               traders_at_depot = {}}
  local cx, cy, cz = nil, nil, nil
  for_each_depot(function(b)
    local x, y, z = centre(b)
    if cx == nil then cx, cy, cz = x, y, z end
    local dep = {id = b.id, x = b.x1, y = b.y1, z = b.z,
                 center = {x, y, z}, items = depot_items(b) or {}}
    pcall(function() dep.accessible = b.accessible end)
    pcall(function() dep.times_used = b.times_used end)
    pcall(function()
      dep.trader_requested =
        b.trade_flags.trader_requested and true or false
      dep.anyone_can_trade =
        b.trade_flags.anyone_can_trade and true or false
    end)
    dep.time_remaining = nil
    out.depots[#out.depots + 1] = dep
  end)
  local all_merchants, traders = merchants(cx, cy, cz)
  out.traders_at_depot = traders
  for _, car in ipairs(caravans()) do
    local ent = nil
    pcall(function() ent = df.historical_entity.find(car.entity) end)
    local race = "unknown"
    if ent ~= nil then
      pcall(function()
        local raw = df.creature_raw.find(ent.race)
        if raw ~= nil then race = raw.name[2] end
      end)
    end
    local civ = "unknown"
    if ent ~= nil then
      local okn, n = pcall(dfhack.TranslateName, ent.name)
      if okn and type(n) == "string" then civ = n end
    end
    local state = "unknown"
    pcall(function()
      state = enum_name(df.caravan_state.T_trade_state,
                        car.trade_state, "Unknown")
    end)
    local mine = {}
    for _, m in ipairs(all_merchants) do mine[#mine + 1] = m end
    local crec = {id = car.id, entity = car.entity, race = race,
                  civ_name = civ, trade_state = state,
                  time_remaining = car.time_remaining,
                  merchants = mine}
    pcall(function() crec.time_remaining = car.time_remaining end)
    if type(crec.time_remaining) ~= "number" then
      crec.time_remaining = 0
    end
    out.caravans[#out.caravans + 1] = crec
  end
  result = out

elseif op == "probe_screen" then
  result = screen_dump(top())

elseif op == "leave" then
  local n = 0
  while trade_screen(top()) and n < 3 do
    send(top(), "LEAVESCREEN")
    n = n + 1
  end
  result = {ok = true, focus = focus(),
            is_trade_screen = trade_screen(top()), feeds = n}

elseif op == "enter" then
  local vs = top()
  if trade_screen(vs) then
    local d = screen_dump(vs)
    d.already_open = true
    result = {ok = true, screen = d}
  else
    local f = focus()
    if not f:find("^dwarfmode") then
      result = {ok = false, kind = "precondition", focus = f,
                error = "another screen is up (" .. f .. "); close "
                        .. "it before entering the trade screen"}
    else
      local depot = df.building.find(PARAMS.depot_id)
      if depot == nil then
        result = {ok = false, kind = "precondition",
                  error = "no building #" .. tostring(PARAMS.depot_id)}
      else
        local x, y, z = centre(depot)
        pcall(function()
          df.global.cursor.x = x
          df.global.cursor.y = y
          df.global.cursor.z = z
        end)
        send(top(), "BUILDJOB")
        local menu_focus = focus()
        local opened = menu_focus ~= f
        if opened then
          send(top(), "BUILDJOB_DEPOT_TRADE")
        end
        local after = top()
        local d = screen_dump(after)
        if d.is_trade_screen and d.has_traders then
          result = {ok = true, screen = d, menu_focus = menu_focus}
        else
          local why
          if not opened then
            why = "the depot menu did not open (focus stayed "
                  .. menu_focus .. ")"
          elseif d.is_trade_screen then
            why = "the trade screen opened with no traders at the "
                  .. "depot"
          else
            why = "the trade screen did not open (focus "
                  .. focus() .. ")"
          end
          -- A refused entry must not leave a modal up: the game
          -- clock stops behind it and every later action waits.
          local feeds = 0
          while trade_screen(top()) and feeds < 3 do
            send(top(), "LEAVESCREEN")
            feeds = feeds + 1
          end
          while focus():find("buildjob") and feeds < 5 do
            send(top(), "LEAVESCREEN")
            feeds = feeds + 1
          end
          result = {ok = false,
                    kind = d.is_trade_screen and "precondition"
                           or "verification",
                    error = why, focus = focus(),
                    menu_focus = menu_focus, closed = feeds}
        end
      end
    end
  end

elseif op == "select" then
  local vs = top()
  if not trade_screen(vs) then
    result = {ok = false, kind = "precondition",
              error = "the trade screen is not open (focus "
                      .. focus() .. ")"}
  else
    local items = PARAMS.items or {}
    local side = PARAMS.side
    local list, selvec, cntvec
    if side == "sell" then
      list, selvec, cntvec = vs.broker_items, vs.broker_selected,
                             vs.broker_count
    elseif side == "buy" then
      list, selvec, cntvec = vs.trader_items, vs.trader_selected,
                             vs.trader_count
    else
      error("PARAMS.side must be 'sell' or 'buy'")
    end
    local mode = PARAMS.mode or "select"
    -- Dry pass: every id must exist before anything is written.
    local index = {}
    for i, item in ipairs(list) do index[item.id] = i end
    local missing = {}
    for _, spec in ipairs(items) do
      if index[spec.item_id] == nil then
        missing[#missing + 1] = spec.item_id
      end
    end
    if #missing > 0 then
      result = {ok = false, kind = "precondition",
                error = "item(s) not on the " .. side .. " list: "
                        .. table.concat(missing, ","),
                missing = missing}
    else
      local written = {}
      for _, spec in ipairs(items) do
        local i = index[spec.item_id]
        selvec[i] = (mode == "select")
        if spec.count ~= nil then cntvec[i] = spec.count end
        written[#written + 1] = spec.item_id
      end
      if mode == "clear" and #items == 0 then
        for i = 0, #list - 1 do selvec[i] = false end
      end
      local d = screen_dump(vs)
      result = {ok = true, written = written, screen = d}
    end
  end

elseif op == "confirm" then
  local vs = top()
  if not trade_screen(vs) then
    result = {ok = false, kind = "precondition",
              error = "the trade screen is not open (focus "
                      .. focus() .. ")"}
  else
    send(vs, "TRADE_TRADE")
    local after = top()
    local d = screen_dump(after)
    if not d.is_trade_screen then
      result = {ok = false, kind = "verification",
                error = "the trade screen closed without a readable "
                        .. "reply; the trade may or may not have "
                        .. "happened — re-read the depot before any "
                        .. "retry", focus = focus()}
    else
      result = {ok = true, screen = d}
    end
  end

elseif op == "move_goods" then
  local depot = df.building.find(PARAMS.depot_id)
  if depot == nil then
    result = {ok = false, kind = "precondition",
              error = "no building #" .. tostring(PARAMS.depot_id)}
  elseif depot:getType() ~= df.building_type.TradeDepot then
    result = {ok = false, kind = "precondition",
              error = "building #" .. tostring(PARAMS.depot_id)
                      .. " is not a trade depot"}
  else
    local items = PARAMS.items or {}
    -- Dry pass: find and check every item before creating a job.
    local found = {}
    local bad = {}
    for i, spec in ipairs(items) do
      local item = df.item.find(spec.item_id)
      if item == nil then
        bad[#bad + 1] = {id = spec.item_id, why = "no such item"}
      else
        local tradeable = true
        local okc, can = pcall(dfhack.items.canTrade, item)
        if okc then tradeable = can and true or false end
        if item.flags == nil then
          bad[#bad + 1] = {id = spec.item_id, why = "no item flags"}
        elseif item.flags.forbid then
          bad[#bad + 1] = {id = spec.item_id, why = "forbidden"}
        elseif item.flags.trader then
          bad[#bad + 1] = {id = spec.item_id,
                           why = "already owned by a trader"}
        elseif item.flags.in_job then
          bad[#bad + 1] = {id = spec.item_id, why = "already in a job"}
        elseif item.flags.in_building then
          bad[#bad + 1] = {id = spec.item_id,
                           why = "already in a building"}
        elseif not tradeable then
          bad[#bad + 1] = {id = spec.item_id,
                           why = "cannot be traded"}
        else
          found[i] = item
        end
      end
    end
    if #bad > 0 then
      local parts = {}
      for _, b in ipairs(bad) do
        parts[#parts + 1] = "#" .. tostring(b.id) .. " (" .. b.why
                            .. ")"
      end
      result = {ok = false, kind = "precondition",
                error = "cannot move goods to the depot: "
                        .. table.concat(parts, "; "), bad = bad}
    else
      local jobs = {}
      local x, y, z = centre(depot)
      for i, spec in ipairs(items) do
        local item = found[i]
        local holder = df.general_ref_building_holderst:new()
        holder.building_id = depot.id
        local job = df.job:new()
        job.job_type = df.job_type.BringItemToDepot
        job.pos.x = x
        job.pos.y = y
        job.pos.z = z
        -- The autotrade.cpp recipe: Hauled item ref + building
        -- holder + depot.jobs + linkIntoWorld. Without the holder
        -- the game kills itself when a dwarf claims the job.
        job.items:insert('#', {new = true, item = item,
                               role = df.job_item_ref.T_role.Hauled})
        depot.jobs:insert('#', job)
        job.general_refs:insert('#', holder)
        dfhack.job.linkIntoWorld(job, true)
        jobs[#jobs + 1] = {item_id = item.id, job_id = job.id}
      end
      result = {ok = true, jobs = jobs,
                depot_id = depot.id, center = {x, y, z}}
    end
  end

elseif op == "request_trader" then
  local depot = df.building.find(PARAMS.depot_id)
  if depot == nil then
    result = {ok = false, kind = "precondition",
              error = "no building #" .. tostring(PARAMS.depot_id)}
  elseif depot:getType() ~= df.building_type.TradeDepot then
    result = {ok = false, kind = "precondition",
              error = "building #" .. tostring(PARAMS.depot_id)
                      .. " is not a trade depot"}
  else
    local broker_only = PARAMS.broker_only and true or false
    depot.trade_flags.trader_requested = true
    depot.trade_flags.anyone_can_trade = not broker_only
    result = {ok = true, depot_id = depot.id,
              trader_requested =
                depot.trade_flags.trader_requested and true or false,
              anyone_can_trade =
                depot.trade_flags.anyone_can_trade and true or false}
  end

else
  error("unknown act_trade op: " .. tostring(op))
end

return result
end

local pok, out = pcall(run)
if not pok then out = {ok = false, error = tostring(out)} end
dfh_print(out)
