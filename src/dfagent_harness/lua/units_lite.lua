-- units_lite.lua — cheap citizen/hostile summary for the event poller.
-- Same shape as units.lua's "units" section but only the fields the
-- diff detector reads: id, name, race, profession, pos, idle, job,
-- mood_name, stress, counters, wound_count. Needs, skills, labors,
-- sex, age and goals are omitted — the full units.lua section has
-- them and the poller only needs the full dump when the daemon asks
-- for it. (Full units.lua costs ~0.9 s; this one exists to make the
-- 2 s fast poll affordable — see docs/EVENTS.md for measured costs.)
-- Prints one JSON object: {"ok": true, "section": "units", ...}
local ok, err = pcall(function()
  local citizens = dfh_arr()
  local ghosts = dfh_arr()
  local dead = dfh_arr()
  local hostiles = dfh_arr()
  local wildlife = dfh_arr()
  local visitors = dfh_arr()
  local livestock = dfh_arr()
  local function compact(u, kind, role)
    return {
      id = u.id,
      name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
      race = dfhack.units.getRaceName(u),
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      kind = kind, role = role,
    }
  end
  local function visitor_role(u)
    if dfh_try(function() return u.flags1.merchant end, false) then
      return 'merchant', 'trading'
    end
    if dfh_try(function() return u.flags1.diplomat end, false) then
      return 'diplomat', 'diplomacy'
    end
    local prof = dfhack.units.getProfessionName(u)
    if prof == 'Performer' or prof == 'Bard' then
      return 'performer', 'performing'
    end
    if prof == 'Scholar' then return 'scholar', 'studying' end
    if prof == 'Mercenary' then return 'mercenary', 'mercenary work' end
    return 'visitor', 'visiting'
  end
  for _, u in ipairs(df.global.world.units.active) do
    -- VG-14: same ghost / living-citizen partition as units.lua
    -- (LP-23: isCitizen(u, true) counts ghosts). The is_host
    -- local is hoisted so a unit opposed to life lands in
    -- hostiles only, never twice. Ghost records carry the
    -- profession (this file's compact() does not) so the slab
    -- route can name them. VG-15: the same isCitizen(u, true)
    -- also counts killed-but-not-risen units (12 at 04-22), so
    -- the dead-not-risen get their own list between the ghost
    -- and citizen branches (isDead is isKilled-or-isGhost), and
    -- the citizen branch requires not isDead.
    -- Dead invaders are not hostiles (see units.lua).
    local is_host = not dfhack.units.isDead(u)
      and (dfhack.units.isOpposedToLife(u)
        or dfh_try(function()
          return u.flags1.active_invader end, false))
    if is_host then
      hostiles[#hostiles+1] = {
        id = u.id,
        name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
        race = dfhack.units.getRaceName(u),
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
        -- Building-destroyer level from the caste raw
        -- (seal-limits, live-probed 2026-12-13:
        -- caste.misc.buildingdestroyer is 2 for troll /
        -- FORGOTTEN_BEAST_1 / DEMON_1 / NIGHT_CREATURE_*,
        -- 1 for CROCODILE_CAVE, 0 for goblin). Race names
        -- cannot flag generated destroyers (forgotten
        -- beasts, demons, night creatures); the raw can.
        building_destroyer = dfh_try(function()
          return df.global.world.raws.creatures.all[u.race]
            .caste[u.caste].misc.buildingdestroyer
        end, 0),
      }
    end
    if dfhack.units.isGhost(u) and not is_host then
      ghosts[#ghosts+1] = {
        id = u.id,
        name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
        race = dfhack.units.getRaceName(u),
        profession = dfhack.units.getProfessionName(u),
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      }
    elseif not is_host and dfhack.units.isDead(u)
        and dfhack.units.isCitizen(u, true) then
      dead[#dead+1] = {
        id = u.id,
        name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
        race = dfhack.units.getRaceName(u),
        profession = dfhack.units.getProfessionName(u),
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      }
    elseif not is_host and dfhack.units.isCitizen(u, true)
        and not dfhack.units.isDead(u) then
      -- LP-21: the true flag counts insane citizens (see
      -- units.lua) — the poller's lite collect went blind on the
      -- same tick as the full one. VG-14: it also counts ghosts,
      -- so the isGhost branch above runs first. VG-15: it also
      -- counts killed-not-risen units, so the isDead branch
      -- above runs first and this block requires not isDead.
      local soul = u.status.current_soul
      local stress_level, stress_category = nil, nil
      if soul then
        stress_level = soul.personality.stress_level
        stress_category = dfhack.units.getStressCategory(u)
      end
      local wounds = 0
      for _, _ in ipairs(u.body.wounds) do wounds = wounds + 1 end
      local job = nil
      local cur = u.job.current_job
      if cur then
        job = {
          type = tostring(df.job_type[cur.job_type]),
          id = cur.id,
          pos = dfh_arr({cur.pos.x, cur.pos.y, cur.pos.z}),
          -- Numeric job_type + reaction, so the fail-fast and the
          -- snapshot can count jobs already in progress: a
          -- claimed job leaves the world job list (jobs.lua
          -- only ever sees the unassigned), and without these
          -- the model over-queued brews against stacks already
          -- held by dwarves brewing (2026-12-05).
          job_type = cur.job_type,
          reaction = dfh_try(function() return cur.reaction_name end,
                             nil),
        }
      end
      local mood = u.mood
      citizens[#citizens+1] = {
        id = u.id,
        name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
        race = dfhack.units.getRaceName(u),
        profession = dfhack.units.getProfessionName(u),
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
        idle = cur == nil,
        job = job,
        mood = mood,
        mood_name = mood == -1 and 'none' or tostring(df.mood_type[mood]),
        stress = {level = stress_level, category = stress_category},
        counters = {
          hunger = u.counters2.hunger_timer,
          thirst = u.counters2.thirst_timer,
          sleepiness = u.counters2.sleepiness_timer,
        },
        wound_count = wounds,
      }
    end
    -- Neither ghost, citizen, nor hostile: wildlife, visitor,
    -- or livestock.
    if not is_host and not dfhack.units.isGhost(u)
        and not dfhack.units.isCitizen(u, true) then
      -- (LP-21: true, as above. VG-14: the isGhost re-check keeps
      -- a ghost out of the visitor list it used to land in.
      -- VG-15: the isCitizen re-check keeps a dead-not-risen
      -- citizen out too — it passes isCitizen.)
      local is_an = dfh_try(
        function() return dfhack.units.isAnimal(u) end, false)
      if is_an then
        if dfh_try(function() return dfhack.units.isTame(u) end,
                   false) then
          livestock[#livestock+1] = compact(u, 'livestock', 'pet')
        else
          wildlife[#wildlife+1] = compact(u, 'wildlife', 'wild')
        end
      else
        local role, purpose = visitor_role(u)
        local rec = compact(u, 'visitor', role)
        rec.purpose = purpose
        visitors[#visitors+1] = rec
      end
    end
  end
  local total = #df.global.world.units.active
  result = {
    ok = true, section = 'units',
    units = {
    citizens = citizens,
    citizen_count = #citizens,
    ghosts = ghosts,
    ghost_count = #ghosts,
    dead = dead,
    dead_count = #dead,
    hostiles = hostiles,
    hostile_count = #hostiles,
    wildlife = wildlife,
    wildlife_count = #wildlife,
    visitors = visitors,
    visitor_count = #visitors,
    livestock = livestock,
    livestock_count = #livestock,
    total_active_units = total,
    reconciled = (#citizens + #ghosts + #dead + #hostiles + #wildlife + #visitors
                  + #livestock) == total,
    },
  }
end)
if not ok then
  result = {ok = false, section = 'units', error = tostring(err)}
end
dfh_print(result)
