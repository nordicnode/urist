-- act_labor.lua — enable/disable a labor on one citizen.
-- PARAMS: unit_id (-1 = look up by name), name ('' = look up by id),
-- labor (df.unit_labor name, e.g. 'MINE'), on (bool).
-- Name lookup uses the translated visible name and fails when it matches
-- zero or more than one citizen. Prints one JSON object.
-- The sentinel is -1, not 0 (2026-11-27, external review Table 5
-- row 4): unit ids start at 0, so 0 as the by-name sentinel meant
-- unit id 0 could never be targeted by id.
local ok, err = pcall(function()
  if df.unit_labor[PARAMS.labor] == nil then
    error('unknown labor: ' .. tostring(PARAMS.labor))
  end
  local target = nil
  local matches = 0
  -- An insane citizen matches the snapshot's rule (the citizen
  -- list is sanity-ignoring, LP-21) but can never work, so the
  -- toggle must refuse him by name. He is tracked separately:
  -- a sane match wins (a name collision with a sane dwarf
  -- still toggles the sane one), and only an insane-only
  -- match reports the insanity — never "no such citizen".
  -- Ghosts and dead-not-risen also pass isCitizen(u, true)
  -- (VG-14/VG-15) but are not insane: the mood check (5/6/7,
  -- LP-21) plus the liveness guards keep them out of this
  -- branch, so they still read as "no such citizen".
  local insane_target = nil
  local insane_matches = 0
  for _, u in ipairs(df.global.world.units.active) do
    if dfhack.units.isCitizen(u, true) then
      local hit = false
      if PARAMS.unit_id ~= -1 then
        hit = u.id == PARAMS.unit_id
      else
        hit = dfhack.TranslateName(dfhack.units.getVisibleName(u)) == PARAMS.name
      end
      if hit then
        if dfhack.units.isCitizen(u) then
          target = u
          matches = matches + 1
        elseif not dfhack.units.isGhost(u)
            and not dfhack.units.isDead(u)
            and (u.mood == 5 or u.mood == 6 or u.mood == 7) then
          insane_target = u
          insane_matches = insane_matches + 1
        end
      end
    end
  end
  if matches == 0 and insane_matches > 0 then
    result = {ok = false, action = 'labor', kind = 'precondition',
      error = dfhack.TranslateName(
          dfhack.units.getVisibleName(insane_target))
        .. ' is ' .. tostring(df.mood_type[insane_target.mood])
        .. ' - insane dwarves cannot take labors'}
    return
  end
  if matches == 0 then
    result = {ok = false, action = 'labor', kind = 'precondition',
      error = 'no such citizen'}
    return
  end
  if matches > 1 then
    result = {ok = false, action = 'labor', kind = 'precondition',
      error = 'ambiguous citizen name (matches ' .. matches .. ')'}
    return
  end
  local before = target.status.labors[PARAMS.labor]
  target.status.labors[PARAMS.labor] = PARAMS.on
  local after = target.status.labors[PARAMS.labor]
  result = {ok = true, action = 'labor', id = target.id,
    name = dfhack.TranslateName(dfhack.units.getVisibleName(target)),
    labor = PARAMS.labor, before = before, after = after}
end)
if not ok then
  result = {ok = false, action = 'labor', error = tostring(err)}
end
dfh_print(result)
