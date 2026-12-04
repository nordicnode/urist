-- mood.lua — the strange-mood probe (R2-17, MOOD_DEMAND_SPEC).
-- Reads the moody dwarf's current StrangeMood*/SeekArtifact job's
-- job_items: the demanded materials in the order the dwarf takes
-- them, plus the workshop they claimed (the building whose job
-- list holds the mood job — the game links the claim there; the
-- job's own pos stays the -30000 null sentinel after a claim, so
-- a centre match on the job pos alone misses it. Seen live
-- 2026-12-04: the dwarf stood in the Masons workshop with
-- job_pos still null, job 87 in the building's job list).
-- PARAMS: unit_id (optional int). With no unit_id, the first
-- citizen in a mood (mood != -1, or a mood job) is probed.
-- Prints one JSON object:
--   {ok=true, probe='mood', active=true, dwarf_id, name,
--    mood, mood_name, job_type, job_id, job_pos,
--    claimed_workshop={id, type, subtype, center} | nil,
--    demands=[{item_type, item_subtype, material, quantity,
--              flags1, flags2, flags3}]}
-- with active=false (and no dwarf fields) when no dwarf is in a
-- mood. A unit_id that matches no unit returns ok=false,
-- kind='not_found'; a unit that exists but is not moody returns
-- active=false with its dwarf_id/name (so the caller can tell
-- "wrong dwarf" from "no mood at all").
-- Material is the dfhack.matinfo token (e.g. 'INORGANIC:IRON',
-- 'WOOD:OAK') or nil when the job_item carries no material — the
-- same token format stocks.lua's by_material uses, so the Python
-- have/need lookup can match it. item_subtype is the raw int
-- (df.job_item carries no subtype name); quantity is the units the
-- dwarf wants. flags1/2/3 are the raw whole values: the game
-- marks fetched items on the job_item flags, and the Python side
-- needs the raw values to learn which bits those are (live).
local ok, err = pcall(function()
  local MOOD_JOBS = {
    SeekArtifact = true,
    StrangeMoodCrafter = true,
    StrangeMoodJeweller = true,
    StrangeMoodForge = true,
    StrangeMoodMagmaForge = true,
    StrangeMoodBrooding = true,
    StrangeMoodFell = true,
    StrangeMoodCarpenter = true,
    StrangeMoodMason = true,
    StrangeMoodBowyer = true,
    StrangeMoodTanner = true,
    StrangeMoodWeaver = true,
    StrangeMoodGlassmaker = true,
    StrangeMoodMechanics = true,
  }
  local function is_mood_job(job)
    if job == nil then return false end
    return MOOD_JOBS[tostring(df.job_type[job.job_type])] == true
  end
  local target = nil
  if PARAMS.unit_id ~= nil then
    for _, u in ipairs(df.global.world.units.active) do
      if u.id == PARAMS.unit_id then target = u break end
    end
    if target == nil then
      result = {ok = false, probe = 'mood', kind = 'not_found',
        error = 'no unit with id ' .. tostring(PARAMS.unit_id)}
      return
    end
  else
    for _, u in ipairs(df.global.world.units.active) do
      if dfhack.units.isCitizen(u)
        and (u.mood ~= -1 or is_mood_job(u.job.current_job)) then
        target = u break
      end
    end
  end
  if target == nil then
    result = {ok = true, probe = 'mood', active = false}
    return
  end
  local u = target
  local cur = u.job.current_job
  if u.mood == -1 and not is_mood_job(cur) then
    result = {ok = true, probe = 'mood', active = false,
      dwarf_id = u.id,
      name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
      mood_name = 'none'}
    return
  end
  local job_type = nil
  local job_id = nil
  local job_pos = nil
  local demands = dfh_arr()
  if cur then
    job_type = tostring(df.job_type[cur.job_type])
    job_id = cur.id
    job_pos = dfh_arr({cur.pos.x, cur.pos.y, cur.pos.z})
    for _, ji in ipairs(cur.job_items) do
      local material = dfh_try(function()
        if ji.mat_type == -1 then return nil end
        local decoded = dfhack.matinfo.decode(ji.mat_type,
                                              ji.mat_index)
        if decoded == nil then return nil end
        return dfhack.matinfo.getToken(decoded)
      end, nil)
      demands[#demands+1] = {
        item_type = tostring(df.item_type[ji.item_type]),
        item_subtype = ji.item_subtype,
        material = material,
        quantity = ji.quantity,
        flags1 = dfh_try(function() return ji.flags1.whole end, nil),
        flags2 = dfh_try(function() return ji.flags2.whole end, nil),
        flags3 = dfh_try(function() return ji.flags3.whole end, nil),
      }
    end
  end
  -- Claimed workshop: the building whose job list holds the mood
  -- job (the game's claim link — the job's own pos stays the
  -- -30000 null sentinel after a claim, seen live 2026-12-04).
  -- Centre match on the job pos is only the fallback for a job
  -- whose pos is a real position. Subtype is read for Workshop
  -- (df.workshop_type) and Furnace (df.furnace_type) — a
  -- glassmaker claims a GlassFurnace, which is a furnace, not a
  -- workshop (buildings.lua only reads the workshop subtype).
  local function claimed_dict(b)
    local t = b:getType()
    local tname = tostring(df.building_type[t])
    local subtype = dfh_try(function()
      local st = b:getSubtype()
      if st == nil or st == -1 then return nil end
      if tname == 'Workshop' then
        return tostring(df.workshop_type[st])
      elseif tname == 'Furnace' then
        return tostring(df.furnace_type[st])
      end
      return nil
    end, nil)
    return {
      id = b.id,
      type = tname,
      subtype = subtype,
      center = dfh_arr({b.centerx, b.centery, b.z}),
    }
  end
  local claimed = nil
  if cur ~= nil then
    for _, b in ipairs(df.global.world.buildings.all) do
      local holds = false
      for _, j in ipairs(b.jobs) do
        if j.id == cur.id then holds = true break end
      end
      if holds then
        claimed = claimed_dict(b)
        break
      end
    end
    if claimed == nil and job_pos ~= nil then
      for _, b in ipairs(df.global.world.buildings.all) do
        if b.centerx == cur.pos.x and b.centery == cur.pos.y
          and b.z == cur.pos.z then
          claimed = claimed_dict(b)
          break
        end
      end
    end
  end
  result = {ok = true, probe = 'mood', active = true,
    dwarf_id = u.id,
    name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
    mood = u.mood,
    mood_name = u.mood == -1 and 'none'
      or tostring(df.mood_type[u.mood]),
    job_type = job_type,
    job_id = job_id,
    job_pos = job_pos,
    claimed_workshop = claimed,
    demands = demands}
end)
if not ok then
  result = {ok = false, probe = 'mood', error = tostring(err)}
end
dfh_print(result)
