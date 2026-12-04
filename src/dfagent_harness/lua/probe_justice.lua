-- probe_justice.lua — observe reader: justice state (R2-16).
-- Prints JSON {ok, section='justice', justice={justice_active,
-- crimes, incidents, punishments, officers, guard}}.
-- Route facts (verified live 2026-12-04, scratch fort, r8):
--   * df.global.ui.justice_active reads (false on a fort with no
--     sheriff); df.global.world.crimes is a crime_handlerst whose
--     list is .all (.order_load does NOT exist in r8);
--     df.global.world.mandates is a PLAIN vector (read by the
--     separate mandates.lua, slow cadence — NOT here);
--     df.global.world.incidents.all reads; df.global.ui.punishments
--     reads (empty on the clean base).
--   * df.crime_type has exactly 4 live values (NONE=-1, Bribery=0,
--     BringIntoNetwork=1, Corruption=2, Embezzlement=3). The probe
--     dumps mode as a RAW NUMBER plus the live-enum name when it
--     resolves; the Python side names a mode only from its live
--     map, never from a df-structures master table.
--   * Officers read the fortress entity's assignments_by_type for
--     LAW_ENFORCEMENT=1 and EXECUTIONS=13 (live numerics), the same
--     shape as probe_nobles.lua (which also reports them).
--   * The fortress guard is the first squad in ui.squads.list
--     (wiki); the probe reports the squad count + first squad, and
--     the Python side says so rather than claiming a read-back.
-- Vectors: never index [0] on a possibly-empty vector (DFHack
-- throws) and never use #vec (does not work on userdata vectors)
-- — count and iterate with ipairs, guarding the length first.
-- Every step is pcall-guarded; a failed read reports ok=false,
-- never a partial list presented as complete.
local out = {ok = true, section = 'justice',
  justice = {justice_active = nil, crimes = dfh_arr(),
    incidents = dfh_arr(), punishments = dfh_arr(),
    officers = {}, guard = {squad_count = nil}}}
local ok, err = pcall(function()
  local world = df.global.world
  local ui = df.global.ui
  out.justice.justice_active = dfh_try(
    function() return ui.justice_active end, nil)

  -- Crimes: world.crimes.all (crime_handlerst). One record per
  -- crime: named fields best-effort plus the raw scalar dump, so
  -- the first live crime's mode number is visible even before
  -- any name is mapped.
  for _, c in ipairs(world.crimes.all) do
    local mode_name = dfh_try(function()
      return tostring(df.crime_type[c.mode]) end, nil)
    local pun = {}
    pcall(function()
      pun.hammerstrikes = c.punishment.hammerstrikes
      pun.prison_time = c.punishment.prison_time
      pun.flags = dfh_dump(c.punishment.flags)
    end)
    local flags = dfh_try(function() return dfh_dump(c.flags) end, nil)
    local wits = dfh_arr()
    pcall(function()
      for _, w in ipairs(c.witnesses) do
        local wtype = dfh_try(function()
          return tostring(df.witness_type[w.type]) end, nil)
        wits[#wits + 1] = {
          incident_id = dfh_try(function() return w.incident_id end, nil),
          crime_id = dfh_try(function() return w.crime_id end, nil),
          type = wtype,
          year = dfh_try(function() return w.year end, nil),
          year_tick = dfh_try(function() return w.year_tick end, nil),
          witness_id = dfh_try(function() return w.witness_id end, nil),
          accused_id = dfh_try(function() return w.accused_id end, nil),
          reported_year = dfh_try(function() return w.reported_year end, nil),
          reported_year_tick = dfh_try(
            function() return w.reported_year_tick end, nil),
          raw = dfh_dump(w),
        }
      end
    end)
    out.justice.crimes[#out.justice.crimes + 1] = {
      id = dfh_try(function() return c.id end, nil),
      mode = dfh_try(function() return c.mode end, nil),
      mode_name = mode_name,
      punishment = pun,
      criminal = dfh_try(function() return c.criminal end, nil),
      accused = dfh_try(function() return c.accused end, nil),
      victim = dfh_try(function() return c.victim end, nil),
      criminal_hf = dfh_try(function() return c.criminal_hf end, nil),
      accused_hf = dfh_try(function() return c.accused_hf end, nil),
      victim_hf = dfh_try(function() return c.victim_hf end, nil),
      flags = flags,
      incident_id = dfh_try(function() return c.incident_id end, nil),
      event_year = dfh_try(function() return c.event_year end, nil),
      event_time = dfh_try(function() return c.event_time end, nil),
      discovered_year = dfh_try(function() return c.discovered_year end, nil),
      discovered_time = dfh_try(function() return c.discovered_time end, nil),
      site = dfh_try(function() return c.site end, nil),
      entity = dfh_try(function() return c.entity end, nil),
      item_id = dfh_try(function() return c.item_id end, nil),
      witnesses = wits,
      agreement_id = dfh_try(function() return c.agreement_id end, nil),
      raw = dfh_dump(c),
    }
  end

  -- Incidents: world.incidents.all — the case record behind a
  -- crime (type 1 = Crime, linked by crime_id). Verified live on
  -- a real Death incident (type 0, crime_id -1).
  for _, inc in ipairs(world.incidents.all) do
    local itype = dfh_try(function()
      return tostring(df.incident_type[inc.type]) end, nil)
    local iwits = dfh_arr()
    pcall(function()
      for _, w in ipairs(inc.witnesses) do iwits[#iwits + 1] = w end
    end)
    out.justice.incidents[#out.justice.incidents + 1] = {
      id = dfh_try(function() return inc.id end, nil),
      type = dfh_try(function() return inc.type end, nil),
      type_name = itype,
      witnesses = iwits,
      last_witness_year = dfh_try(
        function() return inc.last_witness_year end, nil),
      last_witness_year_tick = dfh_try(
        function() return inc.last_witness_year_tick end, nil),
      victim = dfh_try(function() return inc.victim end, nil),
      criminal = dfh_try(function() return inc.criminal end, nil),
      -- incident_hf is a compound, not an int: read its hfid
      -- (live 2026-12-04: the bare struct stringifies to
      -- '<incident_hfid: 0x...>' and killed the whole section).
      victim_hf = dfh_try(function() return inc.victim_hf.hfid end, nil),
      criminal_hf = dfh_try(function() return inc.criminal_hf.hfid end, nil),
      victim_race = dfh_try(function() return inc.victim_race end, nil),
      victim_caste = dfh_try(function() return inc.victim_caste end, nil),
      criminal_race = dfh_try(function() return inc.criminal_race end, nil),
      criminal_caste = dfh_try(function() return inc.criminal_caste end, nil),
      crime_id = dfh_try(function() return inc.crime_id end, nil),
      site = dfh_try(function() return inc.site end, nil),
      entity = dfh_try(function() return inc.entity end, nil),
      event_year = dfh_try(function() return inc.event_year end, nil),
      event_time = dfh_try(function() return inc.event_time end, nil),
      flags = dfh_try(function() return dfh_dump(inc.flags) end, nil),
      death_cause = dfh_try(function() return inc.death_cause end, nil),
      conflict_level = dfh_try(function() return inc.conflict_level end, nil),
      world_x = dfh_try(function() return inc.world_x end, nil),
      world_y = dfh_try(function() return inc.world_y end, nil),
      world_z = dfh_try(function() return inc.world_z end, nil),
      raw = dfh_dump(inc),
    }
  end

  -- Punishments: ui.punishments — the ACTIVE sentences queue
  -- (lawactionst): who is about to be punished, by whom, how,
  -- and at which restraint (chain = building id).
  for _, p in ipairs(ui.punishments) do
    local victims = dfh_arr()
    pcall(function()
      for _, v in ipairs(p.victims) do victims[#victims + 1] = v end
    end)
    out.justice.punishments[#out.justice.punishments + 1] = {
      criminal = dfh_try(function() return p.criminal end, nil),
      officer = dfh_try(function() return p.officer end, nil),
      beating = dfh_try(function() return p.beating end, nil),
      hammer_strikes = dfh_try(function() return p.hammer_strikes end, nil),
      prison_counter = dfh_try(function() return p.prison_counter end, nil),
      time_to_assign = dfh_try(function() return p.time_to_assign end, nil),
      chain = dfh_try(function() return p.chain end, nil),
      victims = victims,
      raw = dfh_dump(p),
    }
  end

  -- Officers: LAW_ENFORCEMENT (sheriff / captain of the guard)
  -- and EXECUTIONS (hammerer), from the fortress entity's
  -- assignments_by_type. VACANT when the list is empty — never
  -- a guess.
  local ent = df.global.ui.main.fortress_entity
  for _, resp in ipairs({{key = 'LAW_ENFORCEMENT', num = 1},
                        {key = 'EXECUTIONS', num = 13}}) do
    local list = dfh_arr()
    local vec = dfh_try(function()
      return ent.assignments_by_type[resp.num] end, nil)
    if vec ~= nil then
      for _, a in ipairs(vec) do
        local entry = {id = a.id, position_id = a.position_id,
          histfig_id = a.histfig}
        local hf = dfh_try(function()
          return df.historical_figure.find(a.histfig) end, nil)
        if hf ~= nil and hf.unit_id ~= -1 then
          local u = dfh_try(function()
            return df.unit.find(hf.unit_id) end, nil)
          if u ~= nil then
            entry.unit_id = u.id
            entry.name = dfhack.TranslateName(
              dfhack.units.getVisibleName(u))
          end
        end
        list[#list + 1] = entry
      end
    end
    out.justice.officers[resp.key] = list
  end

  -- Fortress guard: the first squad in ui.squads.list (wiki).
  -- The probe reports the count + first squad; whether the
  -- first squad IS the guard is the wiki's rule, said so.
  local squads = dfh_try(function()
    return ui.squads.list end, nil)
  local n = 0
  local first = nil
  if squads ~= nil then
    for _, s in ipairs(squads) do
      n = n + 1
      if first == nil then first = s end
    end
  end
  out.justice.guard.squad_count = n
  if first ~= nil then
    out.justice.guard.first_id = dfh_try(
      function() return first.id end, nil)
    out.justice.guard.first_name = dfh_try(
      function() return tostring(first.name) end, nil)
  end
end)
if not ok then
  out = {ok = false, section = 'justice', error = tostring(err)}
end
dfh_print(out)
