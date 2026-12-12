-- probe_justice.lua — observe reader: justice state (R2-16).
-- Prints JSON {ok, section='justice', justice={justice_active,
-- crimes, incidents, punishments, officers, guard, counts}}.
-- Route facts (verified live 2026-12-04, scratch fort, r8):
--   * df.global.ui.justice_active reads (false on a fort with no
--     sheriff); df.global.world.crimes is a crime_handlerst whose
--     list is .all (.order_load does NOT exist in r8);
--     df.global.world.mandates is a PLAIN vector (read by the
--     separate mandates.lua, slow cadence — NOT here);
--     df.global.world.incidents.all reads; df.global.ui.punishments
--     reads (empty on the clean base).
--   * df.crime_type has exactly 4 live values (NONE=-1, Bribery=0,
--     BringIntoNetwork=1, Corruption=2, Embezzlement=3) but those
--     names do NOT name fortress crimes (mode 0 is a production-
--     mandate violation live 2026-12-12, mode 5 is Disorderly
--     Conduct). The probe dumps mode as a RAW NUMBER only
--     (mode_name nil); the Python side names a mode only from
--     its live-crime map.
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
--
-- BOUNDED (justice-probe-timeout, 2026-12-11): crimes.all and
-- incidents.all are unbounded history (year-341 fort: this probe
-- hit the 30 s RPC timeout in the full collect AND the poller
-- lite collect). No consumer reads history: attention/snapshot
-- read OPEN crimes (flags.sentenced ~= true) + their linked
-- incidents, the event detector diffs crime ids (a new crime is
-- at the END of the vector, sentenced or not), sheriff/jail read
-- officers + justice_active + the ACTIVE punishments queue. So:
--   * crimes: one lean pass reading only flags.sentenced per
--     crime; full records only for the last MAX_OPEN_CRIMES open
--     crimes plus the last MAX_RECENT_CRIMES crimes overall (the
--     recent window is what lets a crime created AND sentenced
--     between polls still fire the new-crime event).
--   * incidents: one lean pass reading only id + crime_id; full
--     records only for incidents linked to a shown crime (by
--     crime_id, or by the crime's incident_id — summarize_case
--     joins on either), capped at MAX_INCIDENTS.
--   * punishments: full records for the first MAX_PUNISHMENTS
--     of the active queue (queue order: earliest sentence first,
--     the downgrade-urgent end).
--   * witnesses/victims per record capped at MAX_WITNESSES with
--     the true total in witness_count / victim_count.
-- Dropped history is EXPLICIT, never silent: justice.counts
-- carries {crimes_total, crimes_open_total, crimes_shown,
-- incidents_total, incidents_matched, incidents_shown,
-- punishments_total, punishments_shown, crimes_truncated,
-- incidents_truncated, punishments_truncated}. The lean passes
-- still walk both vectors (one pcall + one/two field reads per
-- element, no closures, no dfh_dump, no JSON) — that walk is the
-- floor until a live-verified length/index read exists for
-- these vectors; the expensive per-record work is bounded.
local MAX_OPEN_CRIMES = 100
local MAX_RECENT_CRIMES = 50
local MAX_INCIDENTS = 300
local MAX_PUNISHMENTS = 200
local MAX_WITNESSES = 20
local out = {ok = true, section = 'justice',
  justice = {justice_active = nil, crimes = dfh_arr(),
    incidents = dfh_arr(), punishments = dfh_arr(),
    officers = {}, guard = {squad_count = nil},
    counts = {crimes_total = 0, crimes_open_total = 0,
      crimes_shown = 0, incidents_total = 0,
      incidents_matched = 0, incidents_shown = 0,
      punishments_total = 0, punishments_shown = 0,
      crimes_truncated = false, incidents_truncated = false,
      punishments_truncated = false}}}
local ok, err = pcall(function()
  local world = df.global.world
  local ui = df.global.ui
  local counts = out.justice.counts
  out.justice.justice_active = dfh_try(
    function() return ui.justice_active end, nil)

  -- One full crime record (the pre-bound shape, plus
  -- witness_count). Only ever called for selected crimes.
  local function crime_record(c)
    local mode_name = nil  -- enum names misname fortress crimes
    local pun = {}
    pcall(function()
      pun.hammerstrikes = c.punishment.hammerstrikes
      pun.prison_time = c.punishment.prison_time
      pun.flags = dfh_dump(c.punishment.flags)
    end)
    local flags = dfh_try(function() return dfh_dump(c.flags) end, nil)
    local wits = dfh_arr()
    local witness_count = 0
    pcall(function()
      for _, w in ipairs(c.witnesses) do
        witness_count = witness_count + 1
        if witness_count <= MAX_WITNESSES then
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
      end
    end)
    return {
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
      witness_count = witness_count,
      agreement_id = dfh_try(function() return c.agreement_id end, nil),
      raw = dfh_dump(c),
    }
  end

  -- Crimes selection: lean pass. A crime whose sentenced flag
  -- cannot be read counts as OPEN (crime_is_open's rule: unknown
  -- is surfaced, never assumed closed). Queues keep the LAST N
  -- refs with a head pointer (no table.remove shifting, no #
  -- on a holed table — head/tail are tracked explicitly).
  local function read_sentenced(c) return c.flags.sentenced end
  -- Parallel refs/idxs arrays: no per-crime table allocation
  -- in the lean pass.
  local open_q = {head = 1, tail = 0, refs = {}, idxs = {}}
  local recent_q = {head = 1, tail = 0, refs = {}, idxs = {}}
  local function queue_push(q, cap, idx, ref)
    q.tail = q.tail + 1
    q.refs[q.tail] = ref
    q.idxs[q.tail] = idx
    if q.tail - q.head + 1 > cap then
      q.refs[q.head] = nil
      q.idxs[q.head] = nil
      q.head = q.head + 1
    end
  end
  for _, c in ipairs(world.crimes.all) do
    counts.crimes_total = counts.crimes_total + 1
    local idx = counts.crimes_total
    queue_push(recent_q, MAX_RECENT_CRIMES, idx, c)
    local read_ok, sentenced = pcall(read_sentenced, c)
    if not (read_ok and sentenced == true) then
      counts.crimes_open_total = counts.crimes_open_total + 1
      queue_push(open_q, MAX_OPEN_CRIMES, idx, c)
    end
  end
  -- Merge the two ascending queues, dedup by vector index, so
  -- shown crimes stay in vector (chronological) order.
  local selected = {}
  local seen_idx = {}
  for _, q in ipairs({open_q, recent_q}) do
    for i = q.head, q.tail do
      local idx = q.idxs[i]
      if idx ~= nil and not seen_idx[idx] then
        seen_idx[idx] = true
        selected[#selected + 1] = {idx = idx, ref = q.refs[i]}
      end
    end
  end
  table.sort(selected, function(a, b) return a.idx < b.idx end)
  local shown_crime_ids = {}
  local shown_incident_ids = {}
  for _, entry in ipairs(selected) do
    local record = crime_record(entry.ref)
    out.justice.crimes[#out.justice.crimes + 1] = record
    if record.id ~= nil then shown_crime_ids[record.id] = true end
    if record.incident_id ~= nil then
      shown_incident_ids[record.incident_id] = true
    end
  end
  counts.crimes_shown = #out.justice.crimes
  counts.crimes_truncated = counts.crimes_shown < counts.crimes_total

  -- Incidents: lean pass (id + crime_id only), full records
  -- only for incidents linked to a shown crime. An incident
  -- whose link fields cannot be read is not matched (it cannot
  -- be joined to a case anyway) but still counted in the total.
  local function read_link(inc) return inc.id, inc.crime_id end
  local matched = {}
  for _, inc in ipairs(world.incidents.all) do
    counts.incidents_total = counts.incidents_total + 1
    local read_ok, inc_id, crime_id = pcall(read_link, inc)
    if read_ok and ((crime_id ~= nil and shown_crime_ids[crime_id])
        or (inc_id ~= nil and shown_incident_ids[inc_id])) then
      counts.incidents_matched = counts.incidents_matched + 1
      if #matched < MAX_INCIDENTS then
        matched[#matched + 1] = inc
      end
    end
  end
  for _, inc in ipairs(matched) do
    local itype = dfh_try(function()
      return tostring(df.incident_type[inc.type]) end, nil)
    local iwits = dfh_arr()
    local witness_count = 0
    pcall(function()
      for _, w in ipairs(inc.witnesses) do
        witness_count = witness_count + 1
        if witness_count <= MAX_WITNESSES then
          iwits[#iwits + 1] = w
        end
      end
    end)
    out.justice.incidents[#out.justice.incidents + 1] = {
      id = dfh_try(function() return inc.id end, nil),
      type = dfh_try(function() return inc.type end, nil),
      type_name = itype,
      witnesses = iwits,
      witness_count = witness_count,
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
  counts.incidents_shown = #out.justice.incidents
  counts.incidents_truncated =
    counts.incidents_shown < counts.incidents_total

  -- Punishments: ui.punishments — the ACTIVE sentences queue
  -- (lawactionst): who is about to be punished, by whom, how,
  -- and at which restraint (chain = building id). First
  -- MAX_PUNISHMENTS shown; the total is always counted.
  for _, p in ipairs(ui.punishments) do
    counts.punishments_total = counts.punishments_total + 1
    if counts.punishments_total <= MAX_PUNISHMENTS then
      local victims = dfh_arr()
      local victim_count = 0
      pcall(function()
        for _, v in ipairs(p.victims) do
          victim_count = victim_count + 1
          if victim_count <= MAX_WITNESSES then
            victims[#victims + 1] = v
          end
        end
      end)
      out.justice.punishments[#out.justice.punishments + 1] = {
        criminal = dfh_try(function() return p.criminal end, nil),
        officer = dfh_try(function() return p.officer end, nil),
        beating = dfh_try(function()
          -- live field is an int counter (0 at sentencing,
          -- 10 during the beating phase, 2026-12-12), not a
          -- Lua bool: non-zero = beating phase
          return p.beating == true
            or (type(p.beating) == 'number' and p.beating ~= 0)
          end, nil),
        hammer_strikes = dfh_try(function() return p.hammer_strikes end, nil),
        prison_counter = dfh_try(function() return p.prison_counter end, nil),
        time_to_assign = dfh_try(function() return p.time_to_assign end, nil),
        chain = dfh_try(function() return p.chain end, nil),
        victims = victims,
        victim_count = victim_count,
        raw = dfh_dump(p),
      }
    end
  end
  counts.punishments_shown = #out.justice.punishments
  counts.punishments_truncated =
    counts.punishments_shown < counts.punishments_total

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
    -- first.name is a language_name struct: tostring() gave a
    -- pointer string live (2026-12-12). The alias is the
    -- player-visible squad name; fall back to the translated
    -- generated name, else nil — never a pointer.
    out.justice.guard.first_name = dfh_try(function()
      if first.alias ~= nil and first.alias ~= '' then
        return first.alias
      end
      local translated = dfhack.TranslateName(first.name)
      if translated ~= nil and translated ~= '' then
        return translated
      end
      return nil
    end, nil)
  end
end)
if not ok then
  out = {ok = false, section = 'justice', error = tostring(err)}
end
dfh_print(out)
