-- probe_nobles.lua — read noble appointments (read-only).
-- Returns, per responsibility, the assigned histfig id and (when the
-- unit is still a citizen) the unit id + name. Responsibilities:
-- MANAGE_PRODUCTION (manager), ACCOUNTING (bookkeeper), TRADE
-- (broker), MEET_WORKERS (expedition leader), MILITARY_GOALS
-- (militia commander). LAW_ENFORCEMENT (sheriff / captain of the
-- guard, responsibility 1) and EXECUTIONS (hammerer, 13) are the
-- justice officers (R2-16, live numerics verified 2026-12-04);
-- probe_justice.lua reports the same two. Verified live 2026-11-26:
-- the UI appointment writes assignments_by_type (manager: {id:6,
-- position_id:10, histfig:38919}). Verified live 2026-12-04
-- (R2-16 resume, scratch fort): the programmatic appointment DOES
-- register — fill the existing vacant row (histfig = histfig2 =
-- holder hf id) and insert the row pointer into
-- assignments_by_type[<responsibility>]; the nobles screen lists
-- the appointee. The old "hand-written assignment with a guessed
-- id does NOT register" finding was a NEW-row insert, not this
-- route. Caveat: df.new cannot construct the histfig position
-- link, so getNoblePositions stays blind to a programmatic
-- appointee — this probe (assignments_by_type) is the read-back,
-- not that function. See ADVANCED_MECHANICS.md §8.
-- Prints one JSON object.
local ok, err = pcall(function()
  local ent = df.global.ui.main.fortress_entity
  local out = {}
  local names = {'MANAGE_PRODUCTION', 'ACCOUNTING', 'TRADE',
    'MEET_WORKERS', 'MILITARY_GOALS', 'MILITARY_STRATEGY',
    'LAW_ENFORCEMENT', 'EXECUTIONS'}
  for _, key in ipairs(names) do
    local resp = df.entity_position_responsibility[key]
    local list = {}
    local vec = ent.assignments_by_type[resp]
    if vec ~= nil then
      for _, a in ipairs(vec) do
        local entry = {id = a.id, position_id = a.position_id,
          histfig_id = a.histfig}
        local hf = df.historical_figure.find(a.histfig)
        if hf ~= nil and hf.unit_id ~= -1 then
          local u = df.unit.find(hf.unit_id)
          if u ~= nil then
            entry.unit_id = u.id
            entry.name = dfhack.TranslateName(dfhack.units.getVisibleName(u))
          end
        end
        table.insert(list, entry)
      end
    end
    out[key] = list
  end
  -- Living citizen count (status.lua definition: insane count,
  -- ghosts/dead do not): ensure_manager_office gates the office
  -- requirement on it (manager validates without an office
  -- below population 20, wiki Position token / live 2026-12-14).
  local citizens = 0
  for _, u in ipairs(df.global.world.units.active) do
    if dfhack.units.isCitizen(u, true)
        and not dfhack.units.isDead(u)
        and not dfhack.units.isGhost(u) then
      citizens = citizens + 1
    end
  end
  result = {ok = true, nobles = out, citizens = citizens}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
