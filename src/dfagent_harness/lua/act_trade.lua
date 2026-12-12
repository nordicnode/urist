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
--   request_trader  toggle trader request through the depot
--                   menu keys. Writing trade_flags directly does
--                   NOT post the TradeAtDepot job (live-verified
--                   2026-12-12, forced and natural caravans:
--                   flags read back set, no job for minutes; the
--                   menu toggle posted it in <10s).
--
-- Mechanism notes:
-- * Keys are fed with gui.simulateInput (in-game interface
--   keys, the embark feed's mechanism), never X11 keystrokes.
-- * DFHack Lua vectors are 0-based; ipairs yields the real index.
-- * Every field read is inside pcall: a structure that does not
--   match the expected shape fails the op by name, it never guesses.
-- * Screen transitions after a key feed (tradelist -> tradegoods,
--   LEAVESCREEN out of tradegoods) process on the next game tick,
--   not while paused (live-verified 2026-12-12); ops that feed
--   such keys return pending and the Python wrapper unpauses,
--   polls the read-back, and re-pauses.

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
  -- simulateInput lives in DFHack's gui.lua module, not on the
  -- dfhack.gui global (live-verified 2026-12-12: dfhack.gui has
  -- no simulateInput field; embark_confirm.lua requires it).
  local ok, err = pcall(function()
    require('gui').simulateInput(vs, key)
  end)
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
  -- unit.name itself can raise on a shape mismatch; the whole read
  -- is inside the pcall, not just the translate call.
  local ok, name = pcall(function()
    return dfhack.TranslateName(unit.name)
  end)
  if ok and type(name) == "string" then return name end
  return ""
end

-- A PARAMS id/count is untrusted: an integer in range, or the op
-- refuses before writing anything.
local function is_int(v)
  return type(v) == "number" and v == math.floor(v)
end

local function valid_id(v)
  return is_int(v) and v >= 0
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
  local out = dfh_arr()
  local ok = pcall(function()
    for _, ref in ipairs(b.contained_items) do
      if ref.item ~= nil then
        -- Ownership is the trade effect: both sides' goods stay
        -- in contained_items, flags.trader flips (live-verified
        -- 2026-12-12).
        local trader = nil
        pcall(function()
          trader = ref.item.flags.trader and true or false
        end)
        out[#out + 1] = {id = ref.item.id,
                         count = stack_count(ref.item),
                         trader = trader}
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

-- Merchants on the map, which of them stand at the depot, and
-- which FORT dwarves hold the TradeAtDepot job (the broker, or
-- anyone when anyone_can_trade). Live-verified 2026-12-12:
-- merchants at an AtDepot caravan stand in the depot with NO
-- job, so a merchant TradeAtDepot job never appears; the job
-- belongs to the fort trader, and traders_at_depot is that
-- list. A merchant's at_depot is positional (inside the depot
-- rect around the centre).
local function merchants(cx, cy, cz)
  local out = dfh_arr()
  local traders = dfh_arr()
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
      local dead = true
      -- unit_flags1 has no dead field (live-verified 2026-12-11:
      -- reading it excluded every merchant); isDead is the API
      -- the other helpers use. Unreadable stays dead (excluded).
      pcall(function() dead = dfhack.units.isDead(u) and true
                              or false end)
      local job = u.job ~= nil and u.job.current_job or nil
      local jt = ""
      if job ~= nil then
        pcall(function() jt = df.job_type[job.job_type] end)
      end
      if not is_merchant and not dead
         and jt == "TradeAtDepot" then
        local citizen = false
        pcall(function()
          citizen = dfhack.units.isCitizen(u) and true or false
        end)
        if citizen then traders[#traders + 1] = u.id end
      end
      if is_merchant and not dead then
        local at_depot = false
        if cx ~= nil then
          pcall(function()
            local dx = math.abs(u.pos.x - cx)
            local dy = math.abs(u.pos.y - cy)
            at_depot = dx <= 2 and dy <= 2 and u.pos.z == cz
          end)
        end
        -- The merchant's civilization entity: probe_depot
        -- attributes a merchant to the caravan of the SAME entity
        -- only. Unreadable means unattributed, never "every
        -- caravan's merchant".
        local entity = nil
        pcall(function()
          if type(u.civ_id) == "number" then entity = u.civ_id end
        end)
        out[#out + 1] = {unit_id = u.id, name = translated(u),
                         at_depot = at_depot and true or false,
                         job = jt, entity = entity}
      end
    end
  end)
  if not ok then error("could not walk the units list") end
  return out, traders
end

local function side_rows(items, selected, counts)
  local rows = dfh_arr()
  local ok, err = pcall(function()
    for i, item in ipairs(items) do
      -- The selected flag is load-bearing (the confirm gate reads
      -- it): unreadable is an error, never a default false. The
      -- count may honestly be nil; the Python verdict refuses an
      -- unread count instead of assuming one.
      -- The selected vectors are vector<char>: 0/1 numbers live
      -- (2026-12-12), never booleans. Anything else is a shape
      -- mismatch, not a default false.
      local sel = selected[i]
      if type(sel) == "number" and (sel == 0 or sel == 1) then
        sel = sel == 1
      elseif type(sel) ~= "boolean" then
        error("selected flag for item " .. tostring(item.id)
              .. " is not a boolean or 0/1")
      end
      local cnt = nil
      pcall(function() cnt = counts[i] end)
      -- The count vectors read 0 for an untouched row live
      -- (2026-12-12): 0 is "no quantity chosen", reported nil,
      -- never a count of zero items.
      if type(cnt) ~= "number" or cnt < 1 then cnt = nil end
      rows[#rows + 1] = {id = item.id, count = cnt,
                         selected = sel}
    end
  end)
  if not ok then
    error("could not read a trade-item list: " .. tostring(err))
  end
  return rows
end

-- A boolean viewscreen field, strictly: a shape mismatch fails the
-- dump by name instead of defaulting to false (a defaulted
-- has_traders=false reads as "no traders", a defaulted
-- has_offer=true reads as an offer that may not exist).
local function req_bool(vs, field)
  local ok, v = pcall(function() return vs[field] end)
  if not ok or type(v) ~= "boolean" then
    error("trade screen field " .. field .. " is not a boolean")
  end
  return v
end

local function screen_dump(vs)
  local s = tostring(vs)
  local out = {ok = true, is_trade_screen = false, focus = focus()}
  if not trade_screen(vs) then return out end
  local has_traders = req_bool(vs, "has_traders")
  local is_unloading = req_bool(vs, "is_unloading")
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
  -- has_offer is an int flag in the struct; nil (unreadable) is
  -- NOT an offer (nil ~= 0 is true in Lua, which is how a missing
  -- field used to read as has_offer=true).
  local has_offer = false
  local ok_offer, raw_offer = pcall(function()
    return vs.has_offer
  end)
  if ok_offer and type(raw_offer) == "number" then
    has_offer = raw_offer ~= 0
  elseif ok_offer and type(raw_offer) == "boolean" then
    has_offer = raw_offer
  else
    error("trade screen field has_offer is unreadable")
  end
  local in_right = req_bool(vs, "in_right_pane")
  local counter = dfh_arr()
  local ok_counter, counter_err = pcall(function()
    for _, item in ipairs(vs.counteroffer) do
      counter[#counter + 1] = item.id
    end
  end)
  if not ok_counter then
    error("could not read the counteroffer list: "
          .. tostring(counter_err))
  end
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
  local out = {ok = true, depots = dfh_arr(),
               caravans = dfh_arr(),
               traders_at_depot = dfh_arr()}
  local cx, cy, cz = nil, nil, nil
  for_each_depot(function(b)
    local x, y, z = centre(b)
    if cx == nil then cx, cy, cz = x, y, z end
    local items = depot_items(b)
    if items == nil then
      -- An unreadable depot is not an empty depot: reporting {}
      -- would let the confirm check "prove" goods left a depot
      -- nobody read.
      error("could not read the items of depot #"
            .. tostring(b.id))
    end
    local dep = {id = b.id, x = b.x1, y = b.y1, z = b.z,
                 center = dfh_arr({x, y, z}), items = items}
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
  for car_idx, car in ipairs(caravans()) do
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
    local mine = dfh_arr()
    for _, m in ipairs(all_merchants) do
      if m.entity ~= nil and m.entity == car.entity then
        mine[#mine + 1] = m
      end
    end
    -- caravan_state has no id field (live-verified 2026-12-11);
    -- the caravan's identity is its index in ui.caravans.
    local crec = {id = car_idx, entity = car.entity, race = race,
                  civ_name = civ, trade_state = state,
                  time_remaining = car.time_remaining,
                  merchants = mine}
    pcall(function() crec.time_remaining = car.time_remaining end)
    if type(crec.time_remaining) ~= "number" then
      error("caravan #" .. tostring(car_idx)
            .. " time_remaining is unreadable")
    end
    out.caravans[#out.caravans + 1] = crec
  end
  result = out

elseif op == "probe_screen" then
  result = screen_dump(top())

elseif op == "leave" then
  -- One LEAVESCREEN per call: the feed processes on the next
  -- game tick (paused, the focus does not move), so feeding
  -- more here only queues blind keys. The wrapper unpauses,
  -- polls, and calls again if another layer is up
  -- (tradegoods -> QueryBuilding -> Default live).
  local n = 0
  local f = focus()
  if trade_screen(top()) or f:find("tradelist") ~= nil
     or f:find("QueryBuilding") ~= nil then
    send(top(), "LEAVESCREEN")
    n = 1
  end
  result = {ok = true, focus = focus(),
            is_trade_screen = trade_screen(top()), feeds = n,
            pending = n == 1}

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
      local depot = nil
      if valid_id(PARAMS.depot_id) then
        depot = df.building.find(PARAMS.depot_id)
      end
      if depot == nil then
        result = {ok = false, kind = "precondition",
                  error = "no building #" .. tostring(PARAMS.depot_id)}
      elseif depot:getType() ~= df.building_type.TradeDepot then
        result = {ok = false, kind = "precondition",
                  error = "building #" .. tostring(PARAMS.depot_id)
                          .. " is not a trade depot"}
      else
        local x, y, z = centre(depot)
        -- The cursor move is verified, never swallowed: feeding
        -- BUILDJOB with the cursor elsewhere opens some other
        -- building's menu.
        -- Setting df.global.cursor alone does not select the
        -- building: the view must centre on it or D_BUILDJOB
        -- queries whatever building the stale cursor finds
        -- (live-verified 2026-12-12: cursor set to the depot,
        -- query opened with no building selected).
        local cursor_ok = pcall(function()
          dfhack.gui.revealInDwarfmodeMap({x = x, y = y, z = z},
                                         true)
          df.global.cursor.x = x
          df.global.cursor.y = y
          df.global.cursor.z = z
        end)
        local cursor_at = false
        pcall(function()
          cursor_at = df.global.cursor.x == x
                      and df.global.cursor.y == y
                      and df.global.cursor.z == z
        end)
        if not cursor_ok or not cursor_at then
          result = {ok = false, kind = "precondition",
                    error = "the cursor did not move to depot #"
                            .. tostring(depot.id) .. " at "
                            .. x .. "," .. y .. "," .. z
                            .. "; no keys were sent"}
        else
        send(top(), "D_BUILDJOB")
        local menu_focus = focus()
        -- The trade key goes only into the buildjob menu it
        -- belongs to, never into whatever screen happened to
        -- replace dwarfmode.
        -- The q menu focus is dwarfmode/QueryBuilding/Some/
        -- TradeDepot (live-verified 2026-12-12), never "buildjob".
        local opened = menu_focus:find("QueryBuilding") ~= nil
        if opened then
          send(top(), "BUILDJOB_DEPOT_TRADE")
        end
        -- BUILDJOB_DEPOT_TRADE opens viewscreen_tradelistst;
        -- tradegoods replaces it on the next game tick
        -- (live-verified 2026-12-12). Report pending; the
        -- wrapper unpauses and polls probe_screen.
        if opened and focus():find("tradelist") ~= nil then
          result = {ok = true, pending = "tradelist",
                    menu_focus = menu_focus, focus = focus()}
          return result
        end
        local after = top()
        local d = screen_dump(after)
        if d.is_trade_screen and d.has_traders
           and d.depot_id == depot.id then
          result = {ok = true, screen = d, menu_focus = menu_focus}
        else
          local why
          if not opened then
            why = "the depot menu did not open (focus "
                  .. menu_focus .. ")"
          elseif d.is_trade_screen and d.depot_id ~= depot.id then
            why = "the trade screen opened for depot #"
                  .. tostring(d.depot_id) .. ", not depot #"
                  .. tostring(depot.id)
          elseif d.is_trade_screen then
            why = "the trade screen opened with no traders at the "
                  .. "depot"
          else
            why = "the trade screen did not open (focus "
                  .. focus() .. ")"
          end
          -- A refused entry must not leave a modal up: the game
          -- clock stops behind it and every later action waits.
          -- Whatever non-dwarfmode screen our feeds raised is
          -- closed, not only trade/buildjob foci; an unreadable
          -- focus stops the feeds (never feed blind).
          local feeds = 0
          while feeds < 5 do
            local now_focus = focus()
            -- dwarfmode/QueryBuilding is a modal sidebar too;
            -- only dwarfmode/Default is clean.
            if now_focus == "" or now_focus == "dwarfmode/Default" then
              break
            end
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
    local mode = PARAMS.mode or "select"
    local list, selvec, cntvec
    if side == "sell" then
      list, selvec, cntvec = vs.broker_items, vs.broker_selected,
                             vs.broker_count
    elseif side == "buy" then
      list, selvec, cntvec = vs.trader_items, vs.trader_selected,
                             vs.trader_count
    end
    if list == nil then
      result = {ok = false, kind = "precondition",
                error = "PARAMS.side must be 'sell' or 'buy', got "
                        .. tostring(side)}
    elseif mode ~= "select" and mode ~= "clear" then
      result = {ok = false, kind = "precondition",
                error = "PARAMS.mode must be 'select' or 'clear', "
                        .. "got " .. tostring(mode)}
    elseif type(items) ~= "table" then
      result = {ok = false, kind = "precondition",
                error = "PARAMS.items must be a list"}
    else
      -- Dry pass: validate every spec (id, count, duplicates,
      -- presence, count within the stack) before anything is
      -- written. A count the stack cannot cover is a refusal
      -- here, not a clamped write the read-back then argues with.
      local index = {}
      for i, item in ipairs(list) do index[item.id] = i end
      local bad = dfh_arr()
      local seen = {}
      for _, spec in ipairs(items) do
        if type(spec) ~= "table" or not valid_id(spec.item_id) then
          bad[#bad + 1] = "bad item spec " .. tostring(
            type(spec) == "table" and spec.item_id or spec)
        elseif seen[spec.item_id] then
          bad[#bad + 1] = "item #" .. spec.item_id
                          .. " listed twice"
        elseif spec.count ~= nil
               and not (is_int(spec.count) and spec.count >= 1) then
          bad[#bad + 1] = "item #" .. spec.item_id
                          .. " count must be an int >= 1"
        elseif index[spec.item_id] == nil then
          bad[#bad + 1] = "item #" .. spec.item_id
                          .. " is not on the " .. side .. " list"
        elseif spec.count ~= nil then
          local stack = stack_count(list[index[spec.item_id]])
          if stack ~= nil and spec.count > stack then
            bad[#bad + 1] = "item #" .. spec.item_id .. " count "
                            .. spec.count .. " exceeds its stack "
                            .. stack
          end
        end
        if type(spec) == "table" and valid_id(spec.item_id) then
          seen[spec.item_id] = true
        end
      end
      if mode == "select" and #items == 0 then
        bad[#bad + 1] = "no items named to select"
      end
      if #bad > 0 then
        result = {ok = false, kind = "precondition",
                  error = "cannot select: "
                          .. table.concat(bad, "; ")}
      else
        -- Snapshot, write under pcall, roll back on any failure:
        -- a half-written selection is exactly the over-trade the
        -- confirm gate exists to refuse, so it must not be left
        -- behind by a failed select either.
        local targets = {}
        if mode == "clear" and #items == 0 then
          for i = 0, #list - 1 do targets[#targets + 1] = {i = i} end
        else
          for _, spec in ipairs(items) do
            targets[#targets + 1] = {i = index[spec.item_id],
                                     id = spec.item_id,
                                     count = spec.count}
          end
        end
        local snapshot = {}
        for _, tg in ipairs(targets) do
          snapshot[#snapshot + 1] = {i = tg.i, sel = selvec[tg.i],
                                     cnt = cntvec[tg.i]}
        end
        local written = dfh_arr()
        local wok, werr = pcall(function()
          for _, tg in ipairs(targets) do
            selvec[tg.i] = (mode == "select") and 1 or 0
            if tg.count ~= nil then
              cntvec[tg.i] = tg.count
            elseif mode == "select" then
              -- A count-less select means the whole stack; the
              -- count vector otherwise stays 0 (no quantity),
              -- which the confirm gate rightly refuses.
              local stack = stack_count(list[tg.i])
              if stack ~= nil and stack >= 1 then
                cntvec[tg.i] = stack
              end
            end
            if tg.id ~= nil then
              written[#written + 1] = tg.id
            end
          end
        end)
        if not wok then
          local restored = 0
          for _, snap in ipairs(snapshot) do
            local rok = pcall(function()
              selvec[snap.i] = snap.sel
              cntvec[snap.i] = snap.cnt
            end)
            if rok then restored = restored + 1 end
          end
          result = {ok = false, kind = "verification",
                    error = "the selection write failed ("
                            .. tostring(werr) .. "); rolled back "
                            .. restored .. " of " .. #snapshot
                            .. " row(s)"}
        else
          local d = screen_dump(vs)
          result = {ok = true, written = written, screen = d}
        end
      end
    end
  end

elseif op == "confirm" then
  local vs = top()
  if not trade_screen(vs) then
    result = {ok = false, kind = "precondition",
              error = "the trade screen is not open (focus "
                      .. focus() .. ")"}
  else
    -- Nothing selected on either side is not a trade to confirm;
    -- refuse before the key feed, not after it.
    local selected = 0
    local sok = pcall(function()
      -- vector<char>: 0 is truthy in Lua, so test the value.
      for i = 0, #vs.broker_items - 1 do
        local sel = vs.broker_selected[i]
        if sel == true or sel == 1 then
          selected = selected + 1
        end
      end
      for i = 0, #vs.trader_items - 1 do
        local sel = vs.trader_selected[i]
        if sel == true or sel == 1 then
          selected = selected + 1
        end
      end
    end)
    if not sok then
      result = {ok = false, kind = "verification",
                error = "could not read the selection before "
                        .. "confirming; no key was sent"}
    elseif selected == 0 then
      result = {ok = false, kind = "precondition",
                error = "nothing is selected on either side; "
                        .. "there is no offer to confirm"}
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
  end

elseif op == "dialog_ok" then
  -- DFHack's confirm plugin intercepts TRADE_TRADE with a
  -- "Confirm trade" dialog (Enter: Ok) that is not a
  -- viewscreen and not Lua-visible (live-verified 2026-12-12).
  -- The wrapper feeds this only when the reply is still
  -- Welcome after a settle, i.e. the dialog is what is up.
  local vs = top()
  if not trade_screen(vs) then
    result = {ok = false, kind = "precondition",
              error = "the trade screen is not open (focus "
                      .. focus() .. ")"}
  else
    send(vs, "SELECT")
    result = {ok = true, focus = focus()}
  end

elseif op == "move_goods" then
  local depot = nil
  if valid_id(PARAMS.depot_id) then
    depot = df.building.find(PARAMS.depot_id)
  end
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
    local bad = dfh_arr()
    if type(items) ~= "table" or #items == 0 then
      bad[#bad + 1] = {id = "none", why = "no items named"}
      items = {}
    end
    local seen = {}
    for i, spec in ipairs(items) do
      if type(spec) ~= "table" or not valid_id(spec.item_id) then
        bad[#bad + 1] = {id = tostring(
          type(spec) == "table" and spec.item_id or spec),
          why = "bad item spec"}
      elseif seen[spec.item_id] then
        bad[#bad + 1] = {id = spec.item_id, why = "listed twice"}
      elseif spec.count ~= nil then
        bad[#bad + 1] = {id = spec.item_id,
                         why = "count is not supported when moving "
                               .. "goods (the whole stack is hauled)"}
      else
      seen[spec.item_id] = true
      local item = df.item.find(spec.item_id)
      if item == nil then
        bad[#bad + 1] = {id = spec.item_id, why = "no such item"}
      else
        -- A canTrade failure is "unproven", never "tradeable".
        local okc, can = pcall(dfhack.items.canTrade, item)
        local tradeable = okc and can and true or false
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
        elseif not okc then
          bad[#bad + 1] = {id = spec.item_id,
                           why = "tradeability could not be "
                                 .. "verified"}
        elseif not tradeable then
          bad[#bad + 1] = {id = spec.item_id,
                           why = "cannot be traded"}
        else
          found[i] = item
        end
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
      local jobs = dfh_arr()
      local created = {}
      local x, y, z = centre(depot)
      local wok, werr = pcall(function()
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
          created[#created + 1] = job
          jobs[#jobs + 1] = {item_id = item.id, job_id = job.id}
        end
      end)
      if not wok then
        -- Roll back the jobs already created: a half-marked move
        -- reported as a failure would still haul half the goods.
        local removed = 0
        for _, job in ipairs(created) do
          local rok = pcall(function()
            for j = #depot.jobs - 1, 0, -1 do
              if depot.jobs[j] == job then
                depot.jobs:erase(j)
              end
            end
            dfhack.job.removeJob(job)
          end)
          if rok then removed = removed + 1 end
        end
        result = {ok = false, kind = "verification",
                  error = "creating the hauling jobs failed ("
                          .. tostring(werr) .. "); rolled back "
                          .. removed .. " of " .. #created
                          .. " job(s)"}
      else
        result = {ok = true, jobs = jobs,
                  depot_id = depot.id, center = dfh_arr({x, y, z})}
      end
    end
  end

elseif op == "request_trader" then
  local depot = nil
  if valid_id(PARAMS.depot_id) then
    depot = df.building.find(PARAMS.depot_id)
  end
  if depot == nil then
    result = {ok = false, kind = "precondition",
              error = "no building #" .. tostring(PARAMS.depot_id)}
  elseif depot:getType() ~= df.building_type.TradeDepot then
    result = {ok = false, kind = "precondition",
              error = "building #" .. tostring(PARAMS.depot_id)
                      .. " is not a trade depot"}
  elseif type(PARAMS.broker_only) ~= "boolean" then
    result = {ok = false, kind = "precondition",
              error = "PARAMS.broker_only must be a boolean, got "
                      .. tostring(PARAMS.broker_only)}
  elseif not focus():find("^dwarfmode") then
    result = {ok = false, kind = "precondition", focus = focus(),
              error = "another screen is up (" .. focus()
                      .. "); close it before requesting a trader"}
  else
    -- The menu toggle posts the TradeAtDepot job; writing
    -- trade_flags directly does not (live-verified 2026-12-12).
    -- Drive the depot menu keys and verify the flags read back.
    local broker_only = PARAMS.broker_only
    local want_anyone = not broker_only
    local x, y, z = centre(depot)
    local cursor_ok = pcall(function()
      dfhack.gui.revealInDwarfmodeMap({x = x, y = y, z = z}, true)
      df.global.cursor.x = x
      df.global.cursor.y = y
      df.global.cursor.z = z
    end)
    if not cursor_ok then
      result = {ok = false, kind = "precondition",
                error = "the cursor did not move to depot #"
                        .. tostring(depot.id) .. "; no keys sent"}
    else
      send(top(), "D_BUILDJOB")
      local menu_focus = focus()
      if menu_focus:find("QueryBuilding") == nil then
        result = {ok = false, kind = "verification",
                  focus = menu_focus,
                  error = "the depot menu did not open (focus "
                          .. menu_focus .. ")"}
      else
        local feeds = dfh_arr()
        local function flag(name)
          return depot.trade_flags[name] and true or false
        end
        if flag("anyone_can_trade") ~= want_anyone then
          send(top(), "BUILDJOB_DEPOT_BROKER_ONLY")
          feeds[#feeds + 1] = "BUILDJOB_DEPOT_BROKER_ONLY"
        end
        -- Cycle the request off/on when it was already set: a
        -- flag left set by a direct write has no job behind it,
        -- and only the toggle event posts one.
        if flag("trader_requested") then
          send(top(), "BUILDJOB_DEPOT_REQUEST_TRADER")
          feeds[#feeds + 1] = "BUILDJOB_DEPOT_REQUEST_TRADER(off)"
        end
        send(top(), "BUILDJOB_DEPOT_REQUEST_TRADER")
        feeds[#feeds + 1] = "BUILDJOB_DEPOT_REQUEST_TRADER"
        send(top(), "LEAVESCREEN")
        local read_requested = flag("trader_requested")
        local read_anyone = flag("anyone_can_trade")
        if not read_requested or read_anyone ~= want_anyone then
          result = {ok = false, kind = "verification",
                    focus = focus(), feeds = feeds,
                    error = "the trader request flags did not read "
                            .. "back as set (trader_requested "
                            .. tostring(read_requested)
                            .. ", anyone_can_trade "
                            .. tostring(read_anyone) .. ")"}
        else
          result = {ok = true, depot_id = depot.id,
                    trader_requested = read_requested,
                    anyone_can_trade = read_anyone,
                    feeds = feeds, focus = focus()}
        end
      end
    end
  end

else
  error("unknown act_trade op: " .. tostring(op))
end

return result
end

local pok, out = pcall(run)
if not pok then out = {ok = false, error = tostring(out)} end
dfh_print(out)
