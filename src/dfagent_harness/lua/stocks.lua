-- stocks.lua — fortress stocks (IN_PLAY items) + full item-type table.
-- Prints one JSON object with both "stocks" and "items" sections.
--
-- Trader goods are EXCLUDED: a visiting caravan's drink/food/wood
-- sits in merchant-held barrels and wagons but belongs to the
-- merchants, not the fort. Verified live 2026-11-26: raw counts read
-- drink 50u / food 211u / wood 15u while the fort's true stocks were
-- drink 0u / food 6u / wood 3u (all 50 drink and 205 food units were
-- in barrels held by merchant units 15390/15393). An item is
-- trader-held when its container (or itself) is held by a
-- non-citizen unit, or sits in a Wagon building. Items inside a
-- container report pos -30000, so position cannot tell them apart —
-- the container/holder walk is the only reliable test. (The
-- `category_stacks` counts below stay raw game-category counts.)
--
-- Construction material is EXCLUDED from the stone, wood, and
-- bed headlines: an item built into a building
-- (flags.in_building) is the building's own material, not stock
-- — no job can pick it up. Verified live 2026-12-02 on
-- Udibendok: the fort's ONLY boulder (id 22765, siltstone, at
-- the mason's workshop centre 80,92,50) is contained in
-- building #19 itself (in_building, on_ground false, in_job
-- false), yet the old count read stone 1 — a phantom that
-- suppressed the dig-for-stone goal while make_slab jobs queued
-- against it and vanished. The same class holds 5 logs built
-- into workshops (#7, #12, #13, #17, #18: willow/maple, same
-- in_building/on_ground-false/no-container signature), so wood
-- is excluded on the same rule; usable wood is 431, not 436.
-- Beds are excluded on the same rule, and additionally when
-- reserved by a job (in_job): a placed bed is the Bed
-- building's own item, and a bed being hauled or taken by a
-- Construct job cannot be placed — the bed rule's count is the
-- usable-bed headline (bed_units), not by_type BED. Verified
-- live 2026-12-02 on Udibendok: the fort's 3 BED items (ids
-- 4913/4921/4932) are all in_building in Bed buildings
-- #11/#9/#10, so the old count read 3 while the place-a-bed
-- action found 0 placeable (live decision 3806, tick 295115).
-- The `by_type` / `by_material` / total tables below stay raw
-- IN_PLAY-minus-trader inventory (a placed bed or slab still
-- shows there — the slab route's gating still reads by_type
-- SLAB, separate work; the bed rule reads bed_units); only the
-- stone/wood/bed headlines count usable stock. Seeds stored in
-- a box inside a building are NOT excluded: they sit in a
-- container (in_inventory) and a dwarf can take them —
-- in_building there is incidental, not construction.
-- (probe_material.lua already uses this rule for "accessible":
-- in_building items cannot be used by jobs.)
--
-- USABLE STOCK (stocks-forbidden-audit, 2026-12-13): every
-- headline below, every by_material row, and by_type's
-- usable_units/usable_stacks use ONE definition — an item a
-- dwarf can actually take and use: not forbidden, not rotten
-- (perishables), not construction material (in_building
-- without a container — a planted seed in a farm plot and a
-- placed bed share that signature; seeds in a box inside a
-- building are in_inventory and stay usable), and not inside
-- a forbidden container. Before this, only wood/blocks/well
-- parts/brewable plants excluded forbidden: live scratch
-- census (tick 373492) read drink 20u with 3u forbidden,
-- seeds 142 with 9 planted in the farm plot, barrels 41 with
-- 29 forbidden. in_job is NOT part of the general definition
-- (17 of those 20 drink units read in_job with no job in the
-- world referencing them — excluding in_job would zero the
-- drink stock); it stays only on the loose/placeable
-- headlines where live proof established it (bed, coffin,
-- well/pump parts, empty barrels). Stockpile residence is
-- likewise only an empty-barrel exclusion (the pile claim);
-- stock in a pile is normal usable stock for everything else.
-- by_type units/stacks and category_stacks stay RAW inventory
-- (postcondition deltas, wagon-seed suggestion); consumers
-- that gate on availability read usable_* / the headlines.
local ok, err = pcall(function()
  local by_type = {}
  local usable_by_type = {}
  local total_stacks, total_units = 0, 0
  local mat_breakdown = {}
  local empty_barrels = 0
  -- Picks (WEAPON subtype 7 = ITEM_WEAPON_PICK, verified live
  -- 2026-12-02 on Udibendok: weapons[7] is PICK by direct
  -- raw-index read; subtype 6 is CROSSBOW — the old "subtype 6 =
  -- PICK" was an off-by-one from a 0-based ipairs walk). The dig
  -- rule needs to see pick availability: a posted dig job no miner
  -- claims is the live Udibendok failure (job 9880 unclaimed for
  -- 90k+ ticks while the only working miner held a crossbow, not a
  -- pick). Counts are IN_PLAY only (trader-held items are skipped
  -- above, so a merchant's pick never counts as the fort's).
  local picks_in_play, picks_on_ground = 0, 0
  local picks_held, picks_forbidden = 0, 0
  -- Empty barrels (for brewing): a BARREL item with no contained
  -- items. Total barrels is NOT the brewing check — the fort had 15
  -- barrels with only 3 empty (2026-11-27), so a brew x5 against
  -- the total would queue 2 jobs that can never run. getContainedItems
  -- is verified live in this DFHack (r8).
  local function is_empty_barrel(it)
    local ok, cont = pcall(dfhack.items.getContainedItems, it)
    return ok and cont ~= nil and #cont == 0
  end
  -- Stockpile rects (brew-warn-priority, live scratch
  -- 2026-12-12): an empty barrel sitting in a stockpile is
  -- claimed by that pile — the food pile (max_barrels 9)
  -- hauls every new empty barrel in, and brews queued against
  -- the count cancelled with "Needs empty food storage item"
  -- while the only empty barrel (10387) sat idle inside pile
  -- #15. empty_barrels therefore means BREW-AVAILABLE: not
  -- forbidden, not in_job (claimed by a haul/store job), and
  -- not resident in any stockpile. The pile claim is bounded
  -- by max_barrels, so the planner's barrel floor saturates
  -- it and available empties then accumulate.
  local stockpile_rects = {}
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.Stockpile then
      stockpile_rects[#stockpile_rects + 1] =
        {b.x1, b.y1, b.x2, b.y2, b.z}
    end
  end
  local function in_stockpile(it)
    for _, r in ipairs(stockpile_rects) do
      if it.pos.z == r[5] and it.pos.x >= r[1]
          and it.pos.x <= r[3] and it.pos.y >= r[2]
          and it.pos.y <= r[4] then
        return true
      end
    end
    return false
  end
  -- Container-forbidden cache: contents of a forbidden barrel/
  -- bag cannot be taken even though the contents' own forbid
  -- flag is clear (live census: forbidden drink sat in an
  -- unforbidden barrel and vice versa is the same shape).
  -- Only in_inventory items can have a container, so the walk
  -- never touches the on-ground majority; verdict cached per
  -- container id like the trader walk's.
  local container_forbid_cache = {}
  local function container_forbidden(it)
    if not it.flags.in_inventory then return false end
    local cont = dfhack.items.getContainer(it)
    if cont == nil then return false end
    local cached = container_forbid_cache[cont.id]
    if cached == nil then
      cached = cont.flags.forbid and true or false
      container_forbid_cache[cont.id] = cached
    end
    return cached
  end
  -- The one usable definition (see header). perishable adds
  -- the rotten exclusion; corpses/garments call without it (a
  -- rotten corpse still needs burial, a worn rotten shirt
  -- still covers).
  local function usable(it, perishable)
    if it.flags.forbid then return false end
    if perishable and it.flags.rotten then return false end
    if it.flags.in_building and not it.flags.in_inventory then
      return false
    end
    if container_forbidden(it) then return false end
    return true
  end
  local perishable_types = {}
  for _, gated in ipairs({
    df.item_type.DRINK, df.item_type.FOOD, df.item_type.MEAT,
    df.item_type.FISH, df.item_type.FISH_RAW,
    df.item_type.PLANT, df.item_type.PLANT_GROWTH,
    df.item_type.CHEESE, df.item_type.EGG,
    df.item_type.SEEDS,
  }) do
    perishable_types[gated] = true
  end
  -- Justice-probe-timeout memoisation (stocks.lua 23 s on the
  -- year-341 fort): isCitizen is a pure function of the holder
  -- unit and the wagon verdict a pure function of the holder
  -- building, within one collect — yet both ran per IN_PLAY
  -- item (thousands of items share a handful of holders).
  -- Cache by holder/building id; verdicts identical by
  -- construction. The container/holder walks themselves are
  -- per-item and stay.
  local citizen_cache = {}
  local function holder_is_citizen(holder)
    local cached = citizen_cache[holder.id]
    if cached == nil then
      cached = dfhack.units.isCitizen(holder) and true or false
      citizen_cache[holder.id] = cached
    end
    return cached
  end
  local wagon_cache = {}
  local function building_is_wagon(hb)
    local cached = wagon_cache[hb.id]
    if cached == nil then
      cached = hb:getType() == df.building_type.Wagon
      wagon_cache[hb.id] = cached
    end
    return cached
  end
  -- Stocks-probe-timeout walk bound (stocks.lua 20756-30080 ms
  -- live on the year-341 fort, erroring stocks+items at the
  -- 30 s RPC timeout): the trader walk above ran 3-5 DFHack
  -- general-ref walks (getContainer / getHolderUnit /
  -- getHolderBuilding) for EVERY IN_PLAY item. Two bounds,
  -- both verdict-identical, plus explicit walk counters in
  -- the result (stocks.walk) so the bound is never silent:
  --
  -- 1. Container verdict cache: thousands of items share a
  --    handful of barrels/bins. The container-side verdicts
  --    (holder state, wagon) are pure functions of the
  --    container within one collect — the same assumption the
  --    citizen/wagon caches above already make — so they are
  --    computed once per container id. Item-side reads that
  --    can differ per item are kept per item: the item's own
  --    holder (only when the container has none, exactly as
  --    before) and the item's own holder building (which can
  --    be set independently of the container's — seeds in a
  --    box inside a building, header above — so the cached
  --    container wagon verdict only answers when the item
  --    has no holder building of its own, exactly as before).
  -- 2. Flag fast path: an item with neither in_inventory
  --    (held by a unit or inside a container — the seeds
  --    signature in the header) nor in_building (built into
  --    or contained in a building, wagon included) has no
  --    container, holder unit, or holder building for the
  --    walk to find, so it cannot be trader-held. This is
  --    the on-ground majority on a mature fort. Because the
  --    invariant is flag semantics, not construction, it
  --    self-verifies: every 64th fast-path item still runs
  --    the full walk, a mismatch is counted in
  --    stocks.walk.fast_path_mismatches, that item takes the
  --    full verdict, and the fast path disables itself for
  --    the rest of the collect. A broken invariant therefore
  --    surfaces in the snapshot instead of silently counting
  --    trader goods as the fort's.
  local walk_in_play, walk_trader_excluded = 0, 0
  local walk_fast_path, walk_full = 0, 0
  local walk_container_hits = 0
  local walk_fast_checked, walk_fast_mismatches = 0, 0
  local fast_path_disabled = false
  local container_cache = {}
  local function container_verdict(cont)
    local cached = container_cache[cont.id]
    if cached ~= nil then
      walk_container_hits = walk_container_hits + 1
      return cached
    end
    -- holder_state: 0 = no holder, 1 = citizen, 2 = trader.
    local holder = dfhack.items.getHolderUnit(cont)
    local holder_state = 0
    if holder ~= nil then
      holder_state = holder_is_citizen(holder) and 1 or 2
    end
    local hb = dfhack.items.getHolderBuilding(cont)
    cached = {
      holder_state = holder_state,
      wagon = hb ~= nil and building_is_wagon(hb) or false,
    }
    container_cache[cont.id] = cached
    return cached
  end
  local function trader_held_full(it)
    walk_full = walk_full + 1
    local cont = dfhack.items.getContainer(it)
    if cont ~= nil then
      local cv = container_verdict(cont)
      if cv.holder_state == 2 then
        return true
      end
      if cv.holder_state == 0 then
        local holder = dfhack.items.getHolderUnit(it)
        if holder ~= nil and not holder_is_citizen(holder) then
          return true
        end
      end
      local hb = dfhack.items.getHolderBuilding(it)
      if hb ~= nil then
        return building_is_wagon(hb)
      end
      return cv.wagon
    end
    local holder = dfhack.items.getHolderUnit(it)
    if holder ~= nil and not holder_is_citizen(holder) then
      return true
    end
    local hb = dfhack.items.getHolderBuilding(it)
    if hb ~= nil and building_is_wagon(hb) then
      return true
    end
    return false
  end
  local function is_trader_held(it)
    walk_in_play = walk_in_play + 1
    local verdict
    if not fast_path_disabled
      and not it.flags.in_inventory
      and not it.flags.in_building then
      walk_fast_path = walk_fast_path + 1
      if walk_fast_path % 64 == 0 then
        walk_fast_checked = walk_fast_checked + 1
        verdict = trader_held_full(it)
        if verdict then
          walk_fast_mismatches = walk_fast_mismatches + 1
          fast_path_disabled = true
        end
      else
        verdict = false
      end
    else
      verdict = trader_held_full(it)
    end
    if verdict then
      walk_trader_excluded = walk_trader_excluded + 1
    end
    return verdict
  end
  -- Tick-collect-latency memoisation: brewability is a pure
  -- function of the plant raw index, and this was re-walking
  -- the raw's material list for every PLANT stack (plus once
  -- per by_material entry). Cache per collect; the verdict is
  -- identical by construction.
  local brewable_cache = {}
  local function plant_is_brewable(it)
    -- A PLANT item is brewable iff its plant raw defines a DRINK
    -- material (verified live 2026-11-27: plump helmet, pig tail,
    -- cave wheat and sweet pod carry DRINK; quarry bush and dimple
    -- cup do not). The item's material index IS the plant raw index
    -- (a plump helmet PLANT item reads mat_index 172). The old
    -- Python rule matched the material token PLANT:...:DRINK,
    -- which is what brewed DRINK items carry — it counted the
    -- booze, never the plants (external review C3). The flag is
    -- computed here, where the raw is, so the Python side never
    -- has to guess brewability from a token again.
    local idx = dfh_try(function() return it:getMaterialIndex() end,
                        nil)
    if idx == nil then return false end
    local cached = brewable_cache[idx]
    if cached ~= nil then return cached end
    local verdict = dfh_try(function()
      local raw = df.global.world.raws.plants.all[idx]
      if raw == nil then return false end
      for _, m in ipairs(raw.material) do
        if m.id == "DRINK" then return true end
      end
      return false
    end, false)
    brewable_cache[idx] = verdict
    return verdict
  end
  -- Tick-collect-latency memoisation: the material token is a
  -- pure function of (item type, material, material index) —
  -- the BOULDER/ROUGH prefix strip depends only on itype — yet
  -- matinfo.decode + getToken ran for every gated stack
  -- (thousands on a mature fort). Cache per collect, false =
  -- decode failed (the old early return). Identical output.

  -- VG-17 edible-raw set + kitchen exclusions, built BEFORE
  -- add_mat/the IN_PLAY loop so every accumulator below reads
  -- the same populations. ANY_EDIBLE_RAW is the game's ground
  -- truth for "can eat now" (excludes rotten/forbidden; live
  -- 2026-11-30). Kitchen exclusions (ui.kitchen parallel
  -- vectors, kitchen.lua): a brew-excluded plant stack is NOT
  -- brewable stock and a cook-excluded stack is NOT cookable
  -- stock — the game cancels both jobs ("Needs unrotten
  -- DRINK_MAT-producing plants" / "Needs unrotten cookable
  -- solid item") exactly as it cancels rotten stock. Live
  -- Zokunthob 1051-11-20: the ONLY brewable stack was RYE 1u,
  -- brew-forbidden by the planner's own K2 rule, yet stocks
  -- read "1 more brews possible" and every brew cancelled.
  -- Excluded stacks are reported separately
  -- (brewable_excluded_stacks), never silently dropped.
  local edible_raw_set = {}
  for _, it in ipairs(df.global.world.items.other[df.items_other_id.ANY_EDIBLE_RAW]) do
    -- Prepared meals (FOOD) ARE in ANY_EDIBLE_RAW (live
    -- 2026-12-13: meal 10529, 3u, in the category) despite
    -- the name — counting them here double-counted eat-now
    -- (materials.eat_now_units adds meals separately) and
    -- read a cooked meal as a cookable raw stack. Raw means
    -- raw: FOOD never enters this set.
    if it:getType() ~= df.item_type.FOOD then
      edible_raw_set[it.id] = true
    end
  end
  local brew_excluded_plants = {}
  local cook_excluded_plants = {}
  do
    local k = dfh_try(function() return df.global.ui.kitchen end, nil)
    if k ~= nil then
      for i = 0, #k.exc_types - 1 do
        if k.item_types[i] == df.item_type.PLANT then
          if k.exc_types[i] == df.kitchen_exc_type.Brew then
            brew_excluded_plants[k.mat_indices[i]] = true
          elseif k.exc_types[i] == df.kitchen_exc_type.Cook then
            cook_excluded_plants[k.mat_indices[i]] = true
          end
        end
      end
    end
  end
  local function plant_mat_index(it)
    return dfh_try(function() return it:getMaterialIndex() end, nil)
  end
  local mat_token_cache = {}
  local function add_mat(itype, it)
    -- by_material rows are usable stock (header definition):
    -- a rotten/forbidden PLANT is not brewable stock (the game
    -- cancels its brew with "Needs unrotten DRINK_MAT-producing
    -- plants"), a forbidden BOULDER is not smeltable ore, a
    -- planted SEED is not plantable seed, forbidden charcoal
    -- is not fuel. Every by_material consumer gates a job or
    -- a shortage on these rows, so unusable units never reach
    -- them — the same population as the headlines below.
    if not usable(it, perishable_types[itype]) then
      return
    end
    -- Guarded like the decode below: a material read that
    -- raises skips this stack, never the whole section.
    local mat = dfh_try(function() return it:getMaterial() end, nil)
    local mat_idx = dfh_try(
      function() return it:getMaterialIndex() end, nil)
    if mat == nil or mat_idx == nil then return end
    local mat_key = itype .. '|' .. tostring(mat)
      .. '|' .. tostring(mat_idx)
    local mi = mat_token_cache[mat_key]
    if mi == nil then
      local decoded = dfh_try(function()
        return dfhack.matinfo.decode(mat, mat_idx)
      end, nil)
      if decoded == nil then
        mat_token_cache[mat_key] = false
        return
      end
      mi = dfh_try(function()
        return dfhack.matinfo.getToken(decoded)
      end, tostring(decoded))
      -- The prefix strip is part of the cached value (itype is
      -- in the key, so a BOULDER token never serves a BAR).
      if mi and (itype == df.item_type.BOULDER
                 or itype == df.item_type.ROUGH) then
        mi = string.gsub(mi, '^INORGANIC:', '')
      end
      mat_token_cache[mat_key] = mi or false
    end
    if mi then
      -- BOULDER / ROUGH tokens arrive here already stripped of
      -- the INORGANIC: prefix (see the cache fill above; the
      -- planner reads BOULDER|LIMESTONE, every other type keeps
      -- the full token, e.g. BAR|INORGANIC:GOLD).
      local key = tostring(df.item_type[itype]) .. '|' .. mi
      local e = mat_breakdown[key]
      if e == nil then
        e = {units = 0}
        if itype == df.item_type.PLANT then
          e.brewable = plant_is_brewable(it)
          -- Species traits the kitchen/food rules need: edible
          -- (a stack of this species is in ANY_EDIBLE_RAW — a
          -- dwarf can eat it raw, so brew-protecting it protects
          -- food; RYE/QUINOA/millets are brewable but NOT
          -- edible, live-probed 2026-12-12) and the kitchen
          -- bans on this species. Set on first sight; edible
          -- is OR-ed below as more stacks arrive.
          e.edible = edible_raw_set[it.id] == true
          e.brew_excluded =
            brew_excluded_plants[mat_idx] == true
          e.cook_excluded =
            cook_excluded_plants[mat_idx] == true
        end
        mat_breakdown[key] = e
      end
      if itype == df.item_type.PLANT
        and edible_raw_set[it.id] then
        e.edible = true
      end
      e.units = e.units + it:getStackSize()
    end
  end
  -- VG-17: the game's ANY_EDIBLE_RAW category is the ground truth
  -- for "can eat now" — it holds raw edibles (fruit, edible
  -- plants) AND prepared meals (live 2026-12-13, see the set
  -- build above; FOOD is filtered out there so this count is
  -- raw-only) and excludes rotten/forbidden items (live
  -- 2026-11-30: all 177 stacks unforbidden/unrotten; the old
  -- food counter read 19u of which only 2 were edible raw).
  -- Build the set BEFORE the IN_PLAY loop so the trader filter
  -- below applies to edible_raw exactly as to food. The Python
  -- eat-now helper adds usable meals from items.by_type
  -- instead (see materials.eat_now_units) — exactly once.
  local edible_raw_units, edible_raw_stacks = 0, 0
  -- Brewable stacks (2026-12-03): one brew job consumes one whole
  -- plant STACK (DF wiki, Still page: "A single stack of plants
  -- will be brewed for each task"), so the brewable UNIT count
  -- overstates the brews the plants support when one stack holds
  -- many units. Each PLANT item IS one stack (getStackSize is the
  -- units in it), so the count is the number of brewable PLANT
  -- items. Same population as the by_material brewable units
  -- (all IN_PLAY, trader-filtered above, no in_building filter —
  -- plants are never construction material), so units >= stacks
  -- always and the two numbers can never contradict each other.
  -- Only UNROTTEN, UNFORBIDDEN plants count (2026-12-05): the
  -- game cancels a brew on rotten stock with "Needs unrotten
  -- DRINK_MAT-producing plants", so rotten/forbidden stacks
  -- counted as brewable made the model plan brews that could
  -- never land (live: a scratch fort's 6 brewable stacks were
  -- all rotten plump helmets). They are reported separately
  -- below so the model can tell a rotten stock from an empty
  -- one. Classification matches the probe: rotten first, then
  -- forbidden (an item can be both; it reads as rotten).
  local brewable_stacks = 0
  local brewable_rotten_stacks = 0
  local brewable_forbidden_stacks = 0
  local brewable_excluded_stacks = 0
  -- Cookable stacks: what a PrepareMeal job can actually take
  -- — edible-raw stacks (ANY_EDIBLE_RAW, minus cook-excluded
  -- plant species) plus unrotten/unforbidden MEAT/FISH/CHEESE/
  -- EGG stacks. NOT raw_food_stacks (counts process-only and
  -- rotten plants: live Zokunthob raw 1 = RYE, cook cancelled
  -- daily) and NOT the ANY_COOKABLE category (391 on that fort,
  -- mostly seeds; it includes the same RYE stack the cook
  -- refused — the category is broader than meal ingredients).
  local cookable_stacks = 0
  -- Meal-value gate (relief-meal-value-gate, 2026-12-14):
  -- EatGoodMeal is satisfied by a meal worth OVER 20 per unit
  -- (or a preferred food; live proof/mood-meal-siege: 12/unit
  -- biscuits eaten, focus unmoved; >20/unit meal, focus
  -- -60000 -> +394). The relief cook route therefore needs to
  -- know (a) whether a good meal already exists to eat, and
  -- (b) whether any cookable stack can plausibly become one.
  -- A meal's per-unit value is the ingredient average plus the
  -- quality terms (valuation.compute_meal_value: meal part
  -- floor(main_mat x mult) + bonus, plus the ingredient
  -- average at the minced-quality multiplier). The predicted
  -- value here is at SUPERIOR quality (3: mult 4/3, bonus 10)
  -- from a single ingredient kind — the manager-order meal
  -- consumes one stack (live 2026-12-04). Calibration, live
  -- clean base 2026-12-14: plump helmet unit 4 / mat 2 ->
  -- predicted 17 (its finely-crafted meal read 12/unit live,
  -- the quality-2 prediction exactly); cheese unit 10 / mat 1
  -- -> 24; elephant meat unit 10 / mat 5 -> 29. A stack whose
  -- superior prediction is <= 20 crosses only on an
  -- exceptional-or-better roll (or a preference the collect
  -- does not read) — the relief route does not burn stock
  -- re-ordering on that lottery. getValue is the game's own
  -- stack total (probe_item_values.lua); an unreadable value
  -- counts as unknown, never as valuable or as cheap.
  -- stress_relief.GOOD_MEAL_UNIT_VALUE mirrors the 20.
  local good_meal_units, good_meal_stacks = 0, 0
  local valuable_cookable_stacks = 0
  local best_cookable_meal_value = 0
  local cookable_value_unknown_stacks = 0
  local function meal_value_read(it)
    local v = dfh_try(function()
      return dfhack.items.getValue(it) end, nil)
    if type(v) ~= 'number' or it.stack_size < 1 then
      return nil
    end
    return v / it.stack_size
  end
  -- Predicted value is a pure function of (type, subtype,
  -- material, quality) for a raw ingredient — memoise per
  -- collect so a fort holding hundreds of plump-helmet stacks
  -- pays one getValue, not hundreds (tick-collect latency).
  -- Prepared meals are NOT cached: their value rides on their
  -- ingredients, which the item key does not carry.
  local predicted_cache = {}
  local function predicted_meal_value(it, unit_value)
    local mat_value = dfh_try(function()
      local dec = dfhack.matinfo.decode(
        it:getMaterial(), it:getMaterialIndex())
      if dec == nil or dec.material == nil then return nil end
      return dec.material.material_value
    end, nil)
    if type(mat_value) ~= 'number' then mat_value = 0 end
    return math.floor(mat_value * 4 / 3) + 10
      + math.floor(unit_value * 4 / 3)
  end
  -- Usable stone/wood/beds (see header): only a boulder/rough/block,
  -- log, or bed a dwarf can actually pick up counts — construction
  -- material (in_building) never reaches these accumulators. A bed
  -- additionally needs not in_job: a bed reserved by a job (being
  -- hauled, or taken by a Construct job) is not placeable right
  -- now, and the place-a-bed action's own availability probe
  -- (probe_material.lua "accessible") applies the same two flags
  -- — the planner count and the action check agree by
  -- construction.
  local stone_units, stone_stacks = 0, 0
  local wood_units, wood_stacks = 0, 0
  local bed_units, bed_stacks = 0, 0
  -- G1/VG-37 burial: loose coffins (placeable, bed rule) and
  -- loose corpses (not in a building and not contained in a
  -- coffin item — burial contains the corpse, so this count
  -- falls on burial). There is NO item flag in_container in
  -- 0.47.05 (live probe 2026-12-12: reading it errors and
  -- crashed this collect on any fort holding a corpse);
  -- containment is dfhack.items.getContainer, the same read
  -- probe_item_values uses.
  local coffin_units, corpse_units = 0, 0
  -- R2-20 industries: blocks are the ashery's build material —
  -- the same usable-stock rule as stone/wood (in_building never
  -- counts: a block built into a building is not stock).
  local blocks_units, blocks_stacks = 0, 0
  -- R2-12 wells: loose well components (bed rule: not
  -- in_building, not in_job, not forbidden). Bucket must be
  -- EMPTY (wiki: lye/milk-free) via the contained-items
  -- read; mechanism is TRAPPARTS. Live-verified 2026-12-12
  -- against raw item counts at every production step.
  local chain_units, bucket_units, mechanism_units = 0, 0, 0
  -- R2-12 pumps: loose pump components, same usable rule.
  -- Corkscrew is TRAPCOMP subtype def name 'corkscrew'
  -- (ITEM_TRAPCOMP_ENORMOUSCORKSCREW, live 2026-12-12);
  -- resolved by name once, never a guessed index. A fort
  -- whose raws lack it counts 0, never errors the collect.
  local pipe_units, corkscrew_units = 0, 0
  -- Nest box items (R2-21 remainder, eggs): TOOL subtype def
  -- name 'nest box' (ITEM_TOOL_NEST_BOX, live 2026-12-13),
  -- loose usable count like the corkscrew — the planner's
  -- build-vs-make read. Resolved by name, never an index.
  local nest_box_units = 0
  -- R2-21 remainder3: lye / milk headlines. Both are
  -- LIQUID_MISC stacks inside buckets; the material token
  -- decides (lye token LYE, milk CREATURE:<race>:MILK —
  -- buffalo milk token live 2026-12-12, lye verified in
  -- proof/r2-21-remainder3). Usable stock only, like every
  -- headline: a forbidden lye bucket is not potash input.
  local lye_units, milk_units = 0, 0
  -- R2-21 milk-completion: cheese headline (the make_cheese
  -- outcome read). Usable stock only, like milk/lye.
  local cheese_units = 0
  local nest_box_subtype = nil
  do
    local n = dfhack.items.getSubtypeCount(df.item_type.TOOL)
    for i = 0, n - 1 do
      local def = dfhack.items.getSubtypeDef(
        df.item_type.TOOL, i)
      if def ~= nil and def.name == 'nest box' then
        nest_box_subtype = i
        break
      end
    end
  end
  local corkscrew_subtype = nil
  do
    local n = dfhack.items.getSubtypeCount(df.item_type.TRAPCOMP)
    for i = 0, n - 1 do
      local def = dfhack.items.getSubtypeDef(
        df.item_type.TRAPCOMP, i)
      if def ~= nil and def.name == 'corkscrew' then
        corkscrew_subtype = i
        break
      end
    end
  end
  -- R2-19 clothing garment accumulators (see the ARMOR split
  -- in the loop below).
  local armor_level_cache = {}
  local garments_upper_clothes, garments_upper_armor = 0, 0
  local garments_lower, garments_footwear = 0, 0
  local garments_hand, garments_head = 0, 0
  -- by_material gate as a set (stocks-probe-timeout): the old
  -- 15-way df.item_type comparison chain ran per IN_PLAY item
  -- (all 15 lookups for the ungated majority). One hash lookup
  -- now; the gated type list is unchanged — see the gate
  -- comments at the add_mat call in the loop.
  local mat_gate = {}
  for _, gated in ipairs({
    df.item_type.DRINK, df.item_type.FOOD, df.item_type.MEAT,
    df.item_type.FISH, df.item_type.PLANT, df.item_type.SEEDS,
    df.item_type.BAR, df.item_type.WOOD, df.item_type.CLOTH,
    df.item_type.THREAD, df.item_type.SKIN_TANNED,
    df.item_type.POWDER_MISC, df.item_type.BOULDER,
    df.item_type.ROUGH, df.item_type.WEAPON,
  }) do
    mat_gate[gated] = true
  end
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if is_trader_held(it) then
      goto continue
    end
    local t = it:getType()
    local qty = it:getStackSize()
    -- Usable-stock accumulators (header definition). The
    -- placeable headlines (bed/coffin) add not-in_job on top:
    -- a bed reserved by a job cannot be placed right now.
    local is_usable = usable(it, perishable_types[t])
    if is_usable then
      local ue = usable_by_type[t]
      if not ue then
        ue = {stacks = 0, units = 0}; usable_by_type[t] = ue
      end
      ue.stacks = ue.stacks + 1
      ue.units = ue.units + qty
      if t == df.item_type.BOULDER or t == df.item_type.ROUGH
        or t == df.item_type.BLOCKS then
        stone_units = stone_units + qty
        stone_stacks = stone_stacks + 1
      end
      -- R2-20 industries: blocks separately (the ashery's build
      -- material) — the same usable rule as stone above:
      -- blocks_units is also the well route's block count, and
      -- a forbidden block cannot be fetched by the
      -- ConstructBuilding job (wells live proof 2026-12-12;
      -- probe_material.lua applies the same forbid rule).
      if t == df.item_type.BLOCKS then
        blocks_units = blocks_units + qty
        blocks_stacks = blocks_stacks + 1
      end
      -- Wood-supply: forbidden logs are not usable stock —
      -- the carpenter cannot fetch them (probe_material
      -- "accessible" excludes forbid), so counting them read
      -- the reserve floor as met while barrel making stalled
      -- (live scratch 2026-12-13: 11 of 12 logs forbidden,
      -- wood_units read 12). Stone had the identical shape.
      if t == df.item_type.WOOD then
        wood_units = wood_units + qty
        wood_stacks = wood_stacks + 1
      elseif t == df.item_type.BED and not it.flags.in_job then
        bed_units = bed_units + qty
        bed_stacks = bed_stacks + 1
      end
      if t == df.item_type.COFFIN and not it.flags.in_job then
        coffin_units = coffin_units + qty
      end
      -- A forbidden corpse will not be hauled to a coffin, so
      -- it is not burial-ready stock; a rotten one still is
      -- (usable() without the perishable flag, by design).
      if t == df.item_type.CORPSE
        and dfhack.items.getContainer(it) == nil then
        corpse_units = corpse_units + qty
      end
      -- Well components: usable (above) and not in_job (a
      -- forbidden/reserved chain/bucket/mechanism cannot be
      -- fetched by the well's ConstructBuilding job; wells
      -- live proof 2026-12-12 — probe_material.lua agrees).
      if not it.flags.in_job then
        if t == df.item_type.CHAIN then
          chain_units = chain_units + qty
        elseif t == df.item_type.TRAPPARTS then
          mechanism_units = mechanism_units + qty
        elseif t == df.item_type.BUCKET
          and is_empty_barrel(it) then
          bucket_units = bucket_units + qty
        elseif t == df.item_type.PIPE_SECTION then
          pipe_units = pipe_units + qty
        elseif t == df.item_type.TRAPCOMP
          and corkscrew_subtype ~= nil
          and it:getSubtype() == corkscrew_subtype then
          corkscrew_units = corkscrew_units + qty
        elseif t == df.item_type.TOOL
          and nest_box_subtype ~= nil
          and it:getSubtype() == nest_box_subtype then
          nest_box_units = nest_box_units + qty
        end
      end
      if t == df.item_type.LIQUID_MISC then
        local tok = dfh_try(function()
          local mi = dfhack.matinfo.decode(
            it:getMaterial(), it:getMaterialIndex())
          if mi == nil then return nil end
          return dfhack.matinfo.getToken(mi)
        end, nil)
        if tok == 'LYE' then
          lye_units = lye_units + qty
        elseif type(tok) == 'string'
            and string.sub(tok, -5) == ':MILK' then
          milk_units = milk_units + qty
        end
      end
      if t == df.item_type.CHEESE and is_usable then
        cheese_units = cheese_units + qty
      end
    end
    -- ANY_EDIBLE_RAW already excludes rotten/forbidden; the
    -- usable check adds construction/container-forbidden so
    -- eat-now never counts food a dwarf cannot take.
    if edible_raw_set[it.id] and is_usable then
      edible_raw_units = edible_raw_units + qty
      edible_raw_stacks = edible_raw_stacks + 1
    end
    -- Forbidden empty barrels are NOT brewable capacity: the
    -- game cancels their brew ("Needs empty ..."), so counting
    -- them queues a doomed job instead of failing fast with the
    -- have/need shortage (task-live-proof G6 twin, 2026-12-12:
    -- both empty barrels forbidden, stocks still read 2, brew
    -- queued and cancelled). Same rule as brewable plants and
    -- the well components above.
    if t == df.item_type.BARREL and is_empty_barrel(it)
        and not it.flags.forbid and not it.flags.in_job
        and not in_stockpile(it) then
      empty_barrels = empty_barrels + 1
    end
    if t == df.item_type.PLANT and plant_is_brewable(it) then
      if it.flags.rotten then
        brewable_rotten_stacks = brewable_rotten_stacks + 1
      elseif it.flags.forbid or container_forbidden(it) then
        brewable_forbidden_stacks = brewable_forbidden_stacks + 1
      elseif brew_excluded_plants[plant_mat_index(it)] then
        brewable_excluded_stacks = brewable_excluded_stacks + 1
      else
        brewable_stacks = brewable_stacks + 1
      end
    end
    -- The cookable population, named once so the value read
    -- below covers exactly the stacks cookable_stacks counts.
    local is_cookable = false
    if edible_raw_set[it.id] and is_usable then
      if not (t == df.item_type.PLANT
          and cook_excluded_plants[plant_mat_index(it)]) then
        is_cookable = true
      end
    elseif (t == df.item_type.MEAT or t == df.item_type.FISH
        or t == df.item_type.CHEESE or t == df.item_type.EGG)
        and is_usable then
      is_cookable = true
    end
    if is_cookable then
      cookable_stacks = cookable_stacks + 1
      local cache_key = t .. '|' .. tostring(
        dfh_try(function() return it:getSubtype() end, -1))
        .. '|' .. tostring(
          dfh_try(function() return it:getMaterial() end, -1))
        .. '|' .. tostring(dfh_try(
          function() return it:getMaterialIndex() end, -1))
        .. '|' .. tostring(
          dfh_try(function() return it:getQuality() end, -1))
      local predicted = predicted_cache[cache_key]
      if predicted == nil then
        local unit_value = meal_value_read(it)
        if unit_value == nil then
          predicted = false
        else
          predicted = predicted_meal_value(it, unit_value)
        end
        predicted_cache[cache_key] = predicted
      end
      if predicted == false then
        cookable_value_unknown_stacks =
          cookable_value_unknown_stacks + 1
      else
        if predicted > best_cookable_meal_value then
          best_cookable_meal_value = predicted
        end
        if predicted > 20 then
          valuable_cookable_stacks =
            valuable_cookable_stacks + 1
        end
      end
    end
    -- A good meal already in stock satisfies EatGoodMeal when
    -- eaten: the relief route must not order another meal on
    -- top of it. Usable FOOD only (a forbidden/rotten meal is
    -- not eatable stock); an unreadable value never counts.
    if t == df.item_type.FOOD and is_usable then
      local unit_value = meal_value_read(it)
      if unit_value ~= nil and unit_value > 20 then
        good_meal_stacks = good_meal_stacks + 1
        good_meal_units = good_meal_units + qty
      end
    end
    local e = by_type[t]
    if not e then e = {stacks = 0, units = 0}; by_type[t] = e end
    e.stacks = e.stacks + 1
    e.units = e.units + qty
    total_stacks = total_stacks + 1
    total_units = total_units + qty
    if t == df.item_type.WEAPON and it:getSubtype() == 7 then
      picks_in_play = picks_in_play + 1
      -- Order matches digging.pick_census (forbid, then holder,
      -- then on_ground): the two paths feed the same planner
      -- fields and must agree by construction. An item cannot be
      -- both on the ground and in a dwarf's hands, so the order
      -- only matters for corrupt state — but it should not be a
      -- coin flip between the two sources.
      local holder = dfhack.items.getHolderUnit(it)
      if it.flags.forbid then
        picks_forbidden = picks_forbidden + 1
      elseif holder ~= nil and dfhack.units.isCitizen(holder) then
        picks_held = picks_held + 1
      elseif it.flags.on_ground then
        picks_on_ground = picks_on_ground + 1
      end
    end
    -- by_material breakdown (live 2026-12-04, smelt-ore track):
    -- BOULDER and ROUGH are in the gate. Before this fix the gate
    -- covered only the 12 food/drink/bar/wood/cloth types, so
    -- by_material NEVER carried a BOULDER row — and industries
    -- ore_on_hand / flux_have / ore_have_need / alloy ore reagents,
    -- which all read BOULDER rows, always returned unknown even
    -- with 7 native-gold boulders lying in the open on the fort
    -- (IN_PLAY, token INORGANIC:NATIVE_GOLD, verified live). The
    -- "ore before smelter" planner rule could never fire, and no
    -- smelt rule keyed on ore_on_hand could either.
    if mat_gate[t] then
      -- WEAPON is in the gate so a forged weapon reads back as
      -- WEAPON|INORGANIC:<metal> (make_weapon postcondition, live
      -- 2026-12-04: a gold short sword forged at the forge, but
      -- by_material carried no WEAPON row to prove it against).
      add_mat(t, it)
    end
    -- R2-19 clothing: garment counts by slot. ARMOR splits by
    -- armor level (raws.itemdefs.armor[subtype].armorlevel —
    -- the field is `armorlevel`, no underscore; probed live
    -- 2026-12-04: breastplate 3, mail shirt 2, leather armor 1,
    -- the nine soft items 0): level 0 is clothing, level 1+
    -- is armor. These are IN_PLAY totals — worn garments
    -- included — so the Python side subtracts the per-dwarf
    -- worn counts (units.lua clothing read) to get stock on
    -- hand. A lookup failure counts as armor, never as
    -- clothing: an unknown ARMOR item must not read as a
    -- shirt the fort can hand out.
    if t == df.item_type.ARMOR and is_usable then
      -- Armor level is a pure function of the subtype (raws
      -- do not change mid-collect); memoise instead of a
      -- dfh_try closure + raw walk per armor item. false =
      -- lookup failed (counts as armor, as before).
      local subtype = dfh_try(
        function() return it:getSubtype() end, nil)
      local lvl = nil
      if subtype ~= nil then
        lvl = armor_level_cache[subtype]
        if lvl == nil then
          lvl = dfh_try(function()
            return df.global.world.raws.itemdefs.armor[subtype].armorlevel
          end, false)
          armor_level_cache[subtype] = lvl
        end
        if lvl == false then lvl = nil end
      end
      if lvl == 0 then
        garments_upper_clothes = garments_upper_clothes + qty
      else
        garments_upper_armor = garments_upper_armor + qty
      end
    elseif t == df.item_type.PANTS and is_usable then
      garments_lower = garments_lower + qty
    elseif t == df.item_type.SHOES and is_usable then
      garments_footwear = garments_footwear + qty
    elseif t == df.item_type.GLOVES and is_usable then
      garments_hand = garments_hand + qty
    elseif t == df.item_type.HELM and is_usable then
      garments_head = garments_head + qty
    end
    ::continue::
  end
  local function get(t)
    local e = by_type[t]
    if e then return e end
    return {stacks = 0, units = 0}
  end
  -- Headlines read usable stock, never the raw by_type sums:
  -- a forbidden/rotten/planted/built-in item is inventory,
  -- not stock a job can take (see header).
  local function getu(t)
    local e = usable_by_type[t]
    if e then return e end
    return {stacks = 0, units = 0}
  end
  local drink = getu(df.item_type.DRINK)
  -- VG-17: PLANT_GROWTH (fruit) and FOOD (prepared meals) are
  -- food — the old sum missed 327 fruit units on the live fort
  -- (04-22, tick 126939) while counting 17 inedible units as
  -- food. PLANT stays in the sum (process-only plants count
  -- as food stock; only edible_raw tells the truth about what
  -- a dwarf can eat now), but rotten/forbidden units no
  -- longer do — usable stock only (see header).
  local food_units = getu(df.item_type.MEAT).units
    + getu(df.item_type.FISH).units + getu(df.item_type.FISH_RAW).units
    + getu(df.item_type.PLANT).units + getu(df.item_type.PLANT_GROWTH).units
    + getu(df.item_type.CHEESE).units
    + getu(df.item_type.EGG).units + getu(df.item_type.FOOD).units
  local food_stacks = getu(df.item_type.MEAT).stacks
    + getu(df.item_type.FISH).stacks + getu(df.item_type.FISH_RAW).stacks
    + getu(df.item_type.PLANT).stacks + getu(df.item_type.PLANT_GROWTH).stacks
    + getu(df.item_type.CHEESE).stacks
    + getu(df.item_type.EGG).stacks + getu(df.item_type.FOOD).stacks
  -- Raw food stacks: food_stacks minus prepared meals (FOOD).
  -- A manager-order meal consumes one RAW stack (live
  -- 2026-12-04: six meals, one raw stack each), and food_stacks
  -- counts meals too — a fort on 6 meals and 1 raw stack reads
  -- as 7 cookable and over-orders. The cook rules read this
  -- number, falling back to food_stacks on old collects.
  local raw_food_stacks = food_stacks - getu(df.item_type.FOOD).stacks
  -- stone_units / stone_stacks / wood_units / wood_stacks /
  -- bed_units / bed_stacks are the usable-stock accumulators
  -- from the loop above (NOT the raw by_type sums: those still
  -- count construction material and placed furniture).
  local items = dfh_arr()
  for t, e in pairs(by_type) do
    local ue = usable_by_type[t]
    items[#items+1] = {
      type = tostring(df.item_type[t]),
      stacks = e.stacks, units = e.units,
      usable_stacks = ue and ue.stacks or 0,
      usable_units = ue and ue.units or 0,
    }
  end
  table.sort(items, function(a, b) return a.units > b.units end)
  local mats = dfh_arr()
  for k, v in pairs(mat_breakdown) do
    local sep = string.find(k, '|', 1, true)
    local entry = {
      type = string.sub(k, 1, sep - 1),
      material = string.sub(k, sep + 1),
      units = v.units,
    }
    -- Only PLANT entries carry brewable (true iff the plant raw
    -- defines a DRINK material; see plant_is_brewable above).
    if v.brewable ~= nil then entry.brewable = v.brewable end
    if v.edible ~= nil then entry.edible = v.edible end
    if v.brew_excluded ~= nil then
      entry.brew_excluded = v.brew_excluded
    end
    if v.cook_excluded ~= nil then
      entry.cook_excluded = v.cook_excluded
    end
    mats[#mats+1] = entry
  end
  table.sort(mats, function(a, b) return a.units > b.units end)
  -- R2-20 industries: fuel + ash + anvil headlines. Fuel is
  -- charcoal + coke BARS, split out of the BAR total by material
  -- token (the undifferentiated BAR total also holds metal bars,
  -- ash, soap and pearlash — it is never fuel on its own).
  -- Tokens read live 2026-12-04 on the scratch fort: charcoal
  -- COAL:CHARCOAL (1 bar from make_charcoal in wood furnace
  -- #13), ash ASH (1 bar from make_ash). Coke COAL:COKE is the
  -- same COAL:<name> pattern but UNVERIFIED live — no coke
  -- exists on any fort yet; confirm it when the first
  -- LIGNITE_TO_COKE / BITUMINOUS_COAL_TO_COKE job completes.
  -- Pearlash is NOT furnace fuel and is not counted here.
  local function bar_mat_units(token)
    local e = mat_breakdown['BAR|' .. token]
    return e and e.units or 0
  end
  local charcoal_units = bar_mat_units('COAL:CHARCOAL')
  local coke_units = bar_mat_units('COAL:COKE')
  local ash_units = bar_mat_units('ASH')
  -- Potash bars (R2-21 remainder, fertilizer): BAR material
  -- token POTASH, same split as ash (live-verified in
  -- proof/r2-21-remainder).
  -- Raw `other` category counts for the headline categories DF players use.
  local cats = {}
  for _, name in ipairs({'ANY_GOOD_FOOD', 'ANY_COOKABLE', 'ANY_EDIBLE_RAW',
                         'ANY_DRINK', 'WOOD', 'BAR', 'CLOTH', 'SEEDS'}) do
    cats[name] = #df.global.world.items.other[df.items_other_id[name]]
  end
  result = {
    ok = true, section = 'stocks',
    stocks = {
      drink_stacks = drink.stacks, drink_units = drink.units,
      food_stacks = food_stacks, food_units = food_units,
      raw_food_stacks = raw_food_stacks,
      edible_raw_stacks = edible_raw_stacks,
      edible_raw_units = edible_raw_units,
      brewable_stacks = brewable_stacks,
      brewable_rotten_stacks = brewable_rotten_stacks,
      brewable_forbidden_stacks = brewable_forbidden_stacks,
      brewable_excluded_stacks = brewable_excluded_stacks,
      cookable_stacks = cookable_stacks,
      good_meal_units = good_meal_units,
      good_meal_stacks = good_meal_stacks,
      valuable_cookable_stacks = valuable_cookable_stacks,
      best_cookable_meal_value = best_cookable_meal_value,
      cookable_value_unknown_stacks =
        cookable_value_unknown_stacks,
      seeds_stacks = getu(df.item_type.SEEDS).stacks,
      seeds_units = getu(df.item_type.SEEDS).units,
      wood_stacks = wood_stacks,
      wood_units = wood_units,
      stone_units = stone_units,
      stone_stacks = stone_stacks,
      bed_units = bed_units,
      bed_stacks = bed_stacks,
      coffin_units = coffin_units,
      corpse_units = corpse_units,
      cloth_units = getu(df.item_type.CLOTH).units,
      thread_units = getu(df.item_type.THREAD).units,
      -- R2-19 clothing headlines (docs/CLOTHING.md §6.1/§8.3):
      -- leather (tanned skin) and dye powder, plus garment
      -- counts by slot (IN_PLAY totals, worn included — see
      -- the ARMOR-split comment in the loop).
      leather_units = getu(df.item_type.SKIN_TANNED).units,
      dye_units = getu(df.item_type.POWDER_MISC).units,
      -- R2-19 milling furniture (2026-12-04): a quern/millstone
      -- workshop build consumes one furniture item of that type,
      -- so the count belongs in the headlines next to leather/dye.
      quern_units = getu(df.item_type.QUERN).units,
      millstone_units = getu(df.item_type.MILLSTONE).units,
      garments = {
        upper_clothes = garments_upper_clothes,
        upper_armor = garments_upper_armor,
        lower = garments_lower,
        footwear = garments_footwear,
        hand = garments_hand,
        head = garments_head,
      },
      metal_bar_units = getu(df.item_type.BAR).units,
      metal_bar_stacks = getu(df.item_type.BAR).stacks,
      -- R2-20 industries (see the fuel comment above):
      -- charcoal + coke on hand against smelt/forge/glass/kiln
      -- jobs (1 fuel per job), split by kind; ash bars (soap
      -- input, also the lye chain's start); the anvil count (the
      -- trading never-sell list's "last anvil" read).
      fuel_units = charcoal_units + coke_units,
      fuel_by_kind = {charcoal = charcoal_units, coke = coke_units},
      ash_units = ash_units,
      potash_units = bar_mat_units('POTASH'),
      lye_units = lye_units,
      milk_units = milk_units,
      cheese_units = cheese_units,
      nest_box_units = nest_box_units,
      anvil_units = getu(df.item_type.ANVIL).units,
      barrels = getu(df.item_type.BARREL).stacks,
      empty_barrels = empty_barrels,
      bins = getu(df.item_type.BIN).stacks,
      buckets = getu(df.item_type.BUCKET).stacks,
      -- R2-20 industries: blocks are the ashery's build
      -- material (not logs/boulders) — the count the ashery
      -- fail-fast reads. (stone_units above counts BOULDER +
      -- ROUGH + BLOCKS together, so it cannot answer "how many
      -- blocks" on its own.) Usable-stock accumulator, like
      -- stone/wood/beds — never the raw by_type sum.
      blocks_units = blocks_units,
      blocks_stacks = blocks_stacks,
      chain_units = chain_units,
      bucket_units = bucket_units,
      mechanism_units = mechanism_units,
      pipe_units = pipe_units,
      corkscrew_units = corkscrew_units,
      category_stacks = cats,
      by_material = mats,
      -- Walk counters (stocks-probe-timeout): the bound is
      -- explicit, never silent. in_play = every IN_PLAY item
      -- seen; trader_excluded = skipped as trader-held;
      -- fast_path = flag-classified without the ref walk
      -- (includes the sampled checks); full_walk = items that
      -- ran the full walk (non-fast-path + sampled checks, so
      -- in_play = fast_path + full_walk - fast_path_checked);
      -- container_cache_hits = contained items served from
      -- the per-container verdict cache; fast_path_checked /
      -- fast_path_mismatches = sampled verification of the
      -- flag invariant (a mismatch also disabled the fast
      -- path for the rest of the collect). No truncation:
      -- every IN_PLAY item is classified and counted.
      walk = {
        in_play = walk_in_play,
        trader_excluded = walk_trader_excluded,
        fast_path = walk_fast_path,
        full_walk = walk_full,
        container_cache_hits = walk_container_hits,
        fast_path_checked = walk_fast_checked,
        fast_path_mismatches = walk_fast_mismatches,
      },
    },
    items = {
      total_stacks = total_stacks, total_units = total_units,
      by_type = items,
      picks = {
        in_play = picks_in_play,
        on_ground = picks_on_ground,
        held_by_citizen = picks_held,
        forbidden = picks_forbidden,
      },
    },
  }
end)
if not ok then
  result = {ok = false, section = 'stocks', error = tostring(err)}
end
dfh_print(result)
