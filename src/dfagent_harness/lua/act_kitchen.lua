-- act_kitchen.lua — set or clear one kitchen exclusion for a plant.
-- A kitchen exclusion forbids COOKING or BREWING one item key — it
-- does NOT stop a hungry dwarf eating the plant raw (that loss is a
-- supply/buffer problem, not a kitchen problem; see
-- INTEGRATION-VG52-KITCHEN.md). The exclusion key is the ITEM's own
-- fields, read off a live PLANT item of that species in stock —
-- never hardcoded: a plant's mat encoding is whatever the game says
-- it is (verified live 2026-12-01: a real seed item's (SEEDS, -1,
-- mat_type, mat_index) matched default row 93). With no live PLANT
-- item of the species in stock there is nothing to exclude and the
-- helper refuses (precondition) instead of guessing a key.
-- Mechanism (verified live 2026-12-01 on the scratch fort, DFHack
-- 0.47.05-r8; documented in the bundled DFHack docs, Lua API,
-- Kitchen module): dfhack.kitchen.findExclusion /
-- addExclusion / removeExclusion(type, item_type, item_subtype,
-- mat_type, mat_index). type is df.kitchen_exc_type.Cook (=1) or
-- Brew (=2); find returns -1 if absent, the vector index if
-- present; add/remove return true on success, false on failure
-- (e.g. adding an exclusion that already exists). State lives in
-- df.global.ui.kitchen's five parallel vectors (exc_types,
-- item_types, item_subtypes, mat_types, mat_indices), 0-indexed
-- in Lua. There is no `kitchen` console command and no
-- kitchen.plug.so — the Lua API is the only route.
-- The write is verified by read-back (findExclusion after the
-- mutation must agree with the requested state) and the action is
-- idempotent: setting an exclusion that already exists (or
-- clearing one that is already absent) succeeds without writing.
-- PARAMS: plant (plant raw id, e.g. MUSHROOM_HELMET_PLUMP),
-- plant_index (int, index into df.global.world.raws.plants.all),
-- exc_type ('cook'|'brew'), enable (bool: true = forbid, false =
-- allow). Prints one JSON object.
local ok, err = pcall(function()
  if type(PARAMS.plant_index) ~= 'number'
      or PARAMS.plant_index < 0
      or math.floor(PARAMS.plant_index) ~= PARAMS.plant_index then
    result = {ok = false, kind = 'precondition',
      error = 'bad plant_index ' .. tostring(PARAMS.plant_index)}
    return
  end
  local exc = nil
  if PARAMS.exc_type == 'cook' then
    exc = df.kitchen_exc_type.Cook
  elseif PARAMS.exc_type == 'brew' then
    exc = df.kitchen_exc_type.Brew
  else
    result = {ok = false, kind = 'precondition',
      error = 'bad exc_type ' .. tostring(PARAMS.exc_type)
        .. " (want 'cook' or 'brew')"}
    return
  end
  if type(PARAMS.enable) ~= 'boolean' then
    result = {ok = false, kind = 'precondition',
      error = 'bad enable ' .. tostring(PARAMS.enable)
        .. ' (want true or false)'}
    return
  end
  if dfhack.kitchen == nil then
    result = {ok = false, kind = 'precondition',
      error = 'dfhack.kitchen unavailable in this DFHack'}
    return
  end
  -- The key is the live item's own fields: find one PLANT item of
  -- this species in play and read getType / getSubtype /
  -- getMaterial / getMaterialIndex off it.
  local item_type, item_subtype, mat_type, mat_index = nil, nil, nil, nil
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if dfh_try(function() return it:getType() end, nil)
        == df.item_type.PLANT
        and dfh_try(function() return it:getMaterialIndex() end, nil)
        == PARAMS.plant_index then
      item_type = it:getType()
      item_subtype = it:getSubtype()
      mat_type = it:getMaterial()
      mat_index = it:getMaterialIndex()
      break
    end
  end
  if item_type == nil then
    result = {ok = false, kind = 'precondition',
      error = 'no PLANT item of ' .. tostring(PARAMS.plant)
        .. ' in stock — nothing to exclude (gather or grow the '
        .. 'plant first; the exclusion key is read from a live item)'}
    return
  end
  local before = dfhack.kitchen.findExclusion(
    exc, item_type, item_subtype, mat_type, mat_index)
  local already = false
  if PARAMS.enable then
    if before >= 0 then
      already = true
    else
      local added = dfhack.kitchen.addExclusion(
        exc, item_type, item_subtype, mat_type, mat_index)
      if not added then
        result = {ok = false,
          error = 'addExclusion refused for '
            .. tostring(PARAMS.plant) .. ' (' .. PARAMS.exc_type
            .. ') — the game rejected the write'}
        return
      end
    end
  else
    if before == -1 then
      already = true
    else
      local removed = dfhack.kitchen.removeExclusion(
        exc, item_type, item_subtype, mat_type, mat_index)
      if not removed then
        result = {ok = false,
          error = 'removeExclusion refused for '
            .. tostring(PARAMS.plant) .. ' (' .. PARAMS.exc_type
            .. ') — the game rejected the write'}
        return
      end
    end
  end
  -- Postcondition read-back: findExclusion must agree with the
  -- requested state, or the write did not stick.
  local after = dfhack.kitchen.findExclusion(
    exc, item_type, item_subtype, mat_type, mat_index)
  if PARAMS.enable and after < 0 then
    result = {ok = false,
      error = 'exclusion for ' .. tostring(PARAMS.plant) .. ' ('
        .. PARAMS.exc_type .. ') did not stick: findExclusion '
        .. 'reads -1 after addExclusion'}
    return
  end
  if not PARAMS.enable and after >= 0 then
    result = {ok = false,
      error = 'exclusion for ' .. tostring(PARAMS.plant) .. ' ('
        .. PARAMS.exc_type .. ') did not clear: findExclusion '
        .. 'reads ' .. tostring(after) .. ' after removeExclusion'}
    return
  end
  result = {ok = true, action = 'set-kitchen-exclusion',
    plant = PARAMS.plant, plant_index = PARAMS.plant_index,
    exc_type = PARAMS.exc_type, enabled = PARAMS.enable,
    already = already, before = before, after = after,
    key = {item_type = tostring(df.item_type[item_type]),
           item_type_id = item_type, item_subtype = item_subtype,
           mat_type = mat_type, mat_index = mat_index}}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
