-- act_stockpile.lua — create a stockpile programmatically.
-- The route (verified live 2026-11-26, building #8): dfhack.buildings.
-- constructBuilding with type=Stockpile and abstract=true, then set
-- the category flag on the stockpile's settings, then
-- dfhack.job.checkBuildingsNow() so the game re-checks buildings.
-- NEVER use dfhack.buildings.constructAbstract on a hand-built
-- building: it CRASHED the game live 2026-11-26 (see docs/PLANNER.md).
-- constructBuilding with abstract=true is a different call (one
-- call, no allocInstance) and is the route quickfort uses
-- (scripts/internal/quickfort/place.lua: constructBuilding +
-- stockpiles.import_settings('library/cat_<category>') +
-- dfhack.job.checkBuildingsNow()).
--
-- Sub-vectors (VG-35 attempt 5, live 2026-12-12): the category flag
-- alone does NOT make the stockpile accept anything. A wood
-- stockpile created flag-only spawned zero StoreItemInStockpile
-- jobs in 2000+ ticks with 123 loose logs; filling
-- settings.wood.mats (vector<char>, one entry per plant raw:
-- log mat_type 420, mat_index = plant index) spawned haul jobs
-- immediately. constructBuilding leaves every category sub-vector
-- empty and every bool sub-field false, so this script populates
-- the chosen category: each vector<char> is resized to the largest
-- raw count it could be indexed by (plants / inorganics /
-- creatures / itemdefs, read live from the raws — never hardcoded)
-- and filled with 1, each bool sub-field is set true, and each
-- quality bool[7] is set all-true. Oversizing a vector past its
-- own raw count is deliberate: the game bounds-checks the index
-- it looks up, and a single live-derived size covers plant-,
-- inorganic-, creature- and itemdef-indexed vectors alike without
-- a per-field table that would rot against the struct. The r8
-- stockpiles plugin has no import_settings / library files, so
-- there is no library preset to populate from instead.
--
-- Category quirks (live struct dump 2026-12-12): 'corpses' is a
-- settings flag with no sub-struct of its own — its vector is
-- settings.refuse.corpses. 'ore' is not a settings flag at all —
-- it is the stone flag plus settings.ore.mats (the ore sub-struct
-- exists; only the flag is shared with stone).
-- PARAMS: x,y,z,width,height,category (one of the settings.flags
-- names: food, wood, stone, refuse, furniture, ...). Prints JSON.
local ok, err = pcall(function()
  local cat = PARAMS.category or 'food'
  local b, err2 = dfhack.buildings.constructBuilding{
    type = df.building_type.Stockpile,
    pos = {x = PARAMS.x, y = PARAMS.y, z = PARAMS.z},
    width = PARAMS.width, height = PARAMS.height,
    abstract = true,
  }
  if not b then
    result = {ok = false, error = tostring(err2)}
    return
  end
  local s = b.settings
  -- 'ore' shares the stone flag; every other category is its own.
  local flag = (cat == 'ore') and 'stone' or cat
  if not (s and s.flags and s.flags[flag] ~= nil) then
    result = {ok = false, error = 'unknown stockpile category '
      .. tostring(cat), building_id = b.id}
    return
  end
  s.flags[flag] = true
  -- Barrels (food-buffer-rot, live scratch 2026-12-12):
  -- constructBuilding leaves max_barrels=0, so a food pile
  -- stores one loose stack per tile — a 3x3 pile held 5 stacks
  -- and gathered plants stayed on the ground rotting. Food
  -- (plants, meals, drink) barrels: allow one barrel per tile.
  if cat == 'food' then
    b.max_barrels = PARAMS.width * PARAMS.height
  end
  -- Largest raw count any sub-vector could be indexed by.
  local raws = df.global.world.raws
  local size = math.max(#raws.plants.all, #raws.inorganics, #raws.creatures.all, #raws.itemdefs.all)
  local populated = {}
  local function fill_vector(name, v)
    v:resize(size)
    for i = 0, size - 1 do v[i] = 1 end
    populated[#populated + 1] = name
  end
  local function populate(prefix, sub)
    for k, v in pairs(sub) do
      local t = type(v)
      if t == 'boolean' then
        sub[k] = true
        populated[#populated + 1] = prefix .. '.' .. k
      elseif t == 'userdata' then
        local desc = tostring(v)
        if desc:find('vector<char>', 1, true) then
          fill_vector(prefix .. '.' .. k, v)
        elseif desc:find('bool%[%]') then
          for i = 0, #v - 1 do v[i] = true end
          populated[#populated + 1] = prefix .. '.' .. k
        end
      end
    end
  end
  if cat == 'corpses' then
    fill_vector('refuse.corpses', s.refuse.corpses)
  elseif s[cat] ~= nil then
    populate(cat, s[cat])
  end
  dfhack.job.checkBuildingsNow()
  result = {ok = true, building_id = b.id,
    category = cat, flag_set = s.flags[flag],
    settings_populated = dfh_arr(populated), vector_size = size,
    max_barrels = b.max_barrels,
    pos = dfh_arr({b.x1, b.y1, b.z}),
    width = b.x2 - b.x1 + 1, height = b.y2 - b.y1 + 1}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
