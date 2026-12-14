-- units.lua — every citizen in full + hostile units + the other
-- classes (wildlife, visitors, livestock) as compact records.
-- World-model design §4. All classes come from the same iteration
-- over df.global.world.units.active; the fix is additive (new
-- lists), not a new scan. The reconciliation invariant: living
-- citizens + ghosts + dead-not-risen + hostiles + wildlife +
-- visitors + livestock = total_active_units (no unit is dropped
-- silently).
-- Prints one JSON object: {"ok": true, "section": "units", ...}
local ok, err = pcall(function()
  local citizens = dfh_arr()
  local hostiles = dfh_arr()
  local wildlife = dfh_arr()
  local visitors = dfh_arr()
  local livestock = dfh_arr()
  local ghosts = dfh_arr()
  local dead = dfh_arr()
  local citizen_pos = dfh_arr()
  -- Compact record for a non-citizen unit (design §4.1): five
  -- fields, ~15 tokens each. VG-14: ghosts get their own list
  -- (see below) and the compact record carries the profession
  -- so a ghost is nameable by the slab route. LP-13 (D1) added
  -- the profession so find_ghosts could see a ghost; the comment
  -- it replaced claimed "a ghost is not a citizen (isCitizen is
  -- false for the dead)" — REFUTED by LP-23 live data:
  -- isCitizen(u, true) counts ghosts (the 07-03 fort's "21
  -- citizens" were 19 ghosts + 1 living insane dwarf + 1 ghost
  -- baby). Ghosts are excluded here with dfhack.units.isGhost(u)
  -- (r8 Lua API: "The unit is a ghost"; isDead is
  -- isKilled-or-isGhost), never by the profession string — the
  -- "Ghostly " prefix exists only in announcement text, never
  -- on a unit record (slab.py). Additive field, the
  -- reconciliation invariant is untouched. VG-15: isCitizen(u,
  -- true) ALSO counts killed units that have not risen as ghosts
  -- (live 04-22 probe, 2026-11-30: 12 of the 21 isCitizen-passing
  -- units were killed, ghost=false, dead=true). A citizen is a
  -- LIVING citizen: the dead-not-risen get their own list (the
  -- dead branch below, isDead is isKilled-or-isGhost) and the
  -- citizen branch requires not isDead — so the citizen count is
  -- the living count and the dead are still reconciled, never
  -- dropped. Needs are NOT a liveness signal: the dead records'
  -- frozen counters (Rakust "hungry, very thirsty", Ral "very
  -- hungry") read as distress on a corpse.
  local function compact(u, kind, role)
    return {
      id = u.id,
      name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
      race = dfhack.units.getRaceName(u),
      profession = dfhack.units.getProfessionName(u),
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      kind = kind, role = role,
    }
  end
  -- Visitor role: merchant/diplomat flags first, then profession,
  -- then the generic fallback (the "remaining humanoid" cascade).
  -- Verified live 2026-11-26: flags1.merchant and flags1.diplomat
  -- read cleanly. No visitor is on the fort yet, so the role
  -- mapping is best-effort and is refined when one arrives.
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
  -- Histfig -> fort unit, built once per collect: the relations
  -- reader (dfh_relations) resolves a relation's histfig id to the
  -- fort unit carrying it, so a relation is marked in_fort with
  -- its unit id instead of just a name.
  local hf_to_unit = {}
  -- Pet reverse-scan, once per collect: owner unit id ->
  -- pet units (an animal's Pet slot holds its owner).
  local pets_of = {}
  for _, v in ipairs(df.global.world.units.active) do
    if v.hist_figure_id and v.hist_figure_id >= 0 then
      hf_to_unit[v.hist_figure_id] = v
    end
    local owner = dfh_try(function()
      return v.relationship_ids.Pet end, nil)
    if owner ~= nil and owner >= 0
        and not dfh_try(function()
          return dfhack.units.isDead(v) end, false) then
      pets_of[owner] = pets_of[owner] or {}
      pets_of[owner][#pets_of[owner] + 1] = v
    end
  end
  for _, u in ipairs(df.global.world.units.active) do
    -- VG-14: hostile first (unchanged), then the ghost /
    -- living-citizen partition. A ghost is never a citizen and
    -- never a visitor: it gets its own list, so the citizen
    -- count is the LIVING count and the reconciliation still
    -- sums to the game's total. The is_host local is hoisted
    -- (it was computed below for the neither-branch) so a unit
    -- opposed to life lands in hostiles only, never twice.
    -- A dead invader is not a hostile (shelter-sealing live
    -- 2026-12-13: goblin corpses kept the siege count at 4
    -- and the stand-down never fired).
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
      -- VG-14 (LP-23): isCitizen(u, true) counts ghosts, so
      -- the ghost check comes FIRST — a ghost is listed here
      -- and never reaches the citizen block below.
      ghosts[#ghosts+1] = compact(u, 'ghost', 'haunting')
    elseif not is_host and dfhack.units.isDead(u)
        and dfhack.units.isCitizen(u, true) then
      -- VG-15: isCitizen(u, true) ALSO counts dead units that
      -- have not risen as ghosts (isDead is isKilled-or-isGhost,
      -- so this branch catches the killed-not-risen; the ghost
      -- branch above already took the risen ones). A dead
      -- citizen is listed here and never reaches the citizen
      -- block below. The isCitizen gate keeps the bucket
      -- citizen-scoped: a dead animal/visitor still classifies
      -- below exactly as before.
      dead[#dead+1] = compact(u, 'dead', 'dead')
    elseif not is_host and dfhack.units.isCitizen(u, true)
        and not dfhack.units.isDead(u) then
      -- LP-21: isCitizen(u) alone is sane-only (DFHack 0.47.05-r8:
      -- the second parameter is ignore_sanity, and passing true
      -- identifies citizens regardless of sanity). The bare call
      -- dropped the sole citizen the moment he went insane, and
      -- every survival rule reads this list. VG-14 (LP-23): the
      -- true flag drops MORE than the sanity check — it also
      -- lets ghosts in (the 07-03 fort's "21 citizens" were 19
      -- ghosts + 1 living insane dwarf + 1 ghost baby), so the
      -- isGhost branch above runs first and this block only ever
      -- sees the living. VG-15: the true flag ALSO lets
      -- killed-but-not-risen units in (12 at 04-22), so this
      -- block additionally requires not isDead(u) — isDead is
      -- isKilled-or-isGhost, the single doc-grounded liveness
      -- test; the dead branch above runs first, so this is
      -- belt-and-braces against a reorder. The mood field below
      -- labels the insane dwarf (Melancholy/Raving/Berserk) so
      -- the planner can tell him from a sane citizen.
      citizen_pos[#citizen_pos+1] = {u.pos.x, u.pos.y, u.pos.z}
      local soul = u.status.current_soul
      local needs = dfh_arr()
      local stress_level, stress_category = nil, nil
      if soul then
        stress_level = soul.personality.stress_level
        stress_category = dfhack.units.getStressCategory(u)
        for _, n in ipairs(soul.personality.needs) do
          local entry = {
            need = tostring(df.need_type[n.id]),
            level = n.need_level,
            focus = n.focus_level,
          }
          -- PrayOrMeditate is per-deity (live-probed
          -- 2026-12-13: need.deity_id is the worshipped
          -- deity's histfig id; other needs carry -1). The
          -- intervention line names THIS deity — a temple
          -- to another deity does not serve the need. Emit
          -- only a real deity id.
          local deity_id = dfh_try(function()
            return n.deity_id end, nil)
          if deity_id ~= nil and deity_id >= 0 then
            entry.deity_id = deity_id
          end
          needs[#needs+1] = entry
        end
      end
      local skills = dfh_arr()
      if soul then
        for _, s in ipairs(soul.skills) do
          if s.rating > 0 then
            skills[#skills+1] = {
              skill = tostring(df.job_skill[s.id]),
              rating = tostring(df.skill_rating[s.rating]),
              rating_num = s.rating,
              experience = s.experience,
            }
          end
        end
      end
      local labors = dfh_arr()
      for k, v in pairs(u.status.labors) do
        if v then labors[#labors+1] = tostring(k) end
      end
      table.sort(labors)
      local wounds = dfh_arr()
      for _, w in ipairs(u.body.wounds) do
        wounds[#wounds+1] = {id = w.id, parts = #w.parts}
      end
      -- Healthcare request flags (unit_health_flags, live
      -- 2026-12-14): a wound alone is NOT a patient — the
      -- two wounded citizens on r2212-zok carry syndrome
      -- wounds with every rq_* flag false, so no diagnosis
      -- or treatment job will ever generate for them.
      -- Triage reads these flags; only true flags ride.
      local health_flags = dfh_arr()
      if u.health then
        for i = 0, 10 do
          if u.health.flags[i] then
            health_flags[#health_flags+1] =
              tostring(df.unit_health_flags[i])
          end
        end
      end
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
      local goal = nil
      local gt = dfh_try(function() return dfhack.units.getGoalType(u, 0) end, nil)
      if gt ~= nil then
        goal = {
          type = gt,
          name = dfh_try(function() return dfhack.units.getGoalName(u, 0) end, nil),
        }
      end
      local mood = u.mood
      -- R2-19 clothing (docs/CLOTHING.md §8.1): the worn
      -- clothing read — every inventory entry in Worn mode
      -- (df.unit_inventory_item.T_mode.Worn, live value 2,
      -- probed 2026-12-04), with its item type, subtype, and
      -- wear level (it.wear: 0 new, 1 x, 2 X, 3 XX — all
      -- embark clothes on the clean base read 0). Carried
      -- (Hauled/Weapon) items are not clothing worn, so they
      -- are excluded. The Python side maps type -> slot
      -- (ARMOR upper, PANTS lower, SHOES footwear, GLOVES
      -- hand, HELM head) and derives barefoot / uncovered /
      -- naked / tattered from this list; babies wear nothing
      -- and are excluded there by profession, not here.
      local clothing = dfh_arr()
      local worn_mode = dfh_try(function()
        return df.unit_inventory_item.T_mode.Worn
      end, 2)
      for _, inv in ipairs(u.inventory) do
        if inv.mode == worn_mode then
          local it = inv.item
          clothing[#clothing+1] = {
            type = tostring(df.item_type[it:getType()]),
            subtype = it:getSubtype(),
            wear = dfh_try(function() return it.wear end, 0),
          }
        end
      end
      citizens[#citizens+1] = {
        id = u.id,
        name = dfhack.TranslateName(dfhack.units.getVisibleName(u)),
        race = dfhack.units.getRaceName(u),
        profession = dfhack.units.getProfessionName(u),
        profession_id = u.profession,
        sex = u.sex,
        age = dfhack.units.getAge(u),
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
        needs = needs,
        skills = skills,
        labors = labors,
        relations = dfh_relations(u, hf_to_unit,
                                  pets_of[u.id]),
        social = dfh_social(u, hf_to_unit),
        traits = dfh_traits(u),
        emotions = dfh_emotions(u),
        wounds = wounds,
        wound_count = #wounds,
        health_flags = health_flags,
        goal = goal,
        clothing = clothing,
      }
    end
    -- Neither ghost, citizen, nor hostile: wildlife, visitor,
    -- or livestock. (isCitizen / isGhost are re-checked here;
    -- the calls are cheap C predicates and the citizen block
    -- above is long enough not to re-indent for the sake of
    -- hoisting them.)
    if not is_host and not dfhack.units.isGhost(u)
        and not dfhack.units.isCitizen(u, true) then
      -- (LP-21: the re-check passes true too, so an insane citizen
      -- is not misclassified as a visitor/wildlife. VG-14: the
      -- isGhost re-check keeps a ghost out of the visitor list
      -- it used to land in. VG-15: the isCitizen re-check keeps
      -- a dead-not-risen citizen out too — it passes isCitizen,
      -- so it never reaches this branch.)
      local is_an = dfh_try(
        function() return dfhack.units.isAnimal(u) end, false)
      if is_an then
        if dfh_try(function() return dfhack.units.isTame(u) end,
                   false) then
          local rec = compact(u, 'livestock', 'pet')
          -- Owner: the animal's own Pet slot holds its owner's
          -- unit id (live 2026-12-14, cat 10206 Pet=10205; a
          -- stray tame animal has -1). Carried so a pet death
          -- can name its owner (diary pet-death naming) — the
          -- compact record otherwise drops the relation.
          local owner = dfh_try(function()
            return u.relationship_ids.Pet end, nil)
          if owner ~= nil and owner >= 0 then
            rec.owner = owner
          end
          livestock[#livestock+1] = rec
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
  -- Distance from each wildlife unit to its nearest citizen
  -- (Chebyshev, +10 when the z differs — the same rule as the
  -- hostile threat distance). The exception list ("eagle 12 tiles
  -- from the woodcutter") reads this field.
  for _, w in ipairs(wildlife) do
    local best = nil
    for _, cp in ipairs(citizen_pos) do
      local d = math.max(math.abs(w.pos[1] - cp[1]),
                         math.abs(w.pos[2] - cp[2]))
      if w.pos[3] ~= cp[3] then d = d + 10 end
      if best == nil or d < best then best = d end
    end
    w.dist_nearest_citizen = best
  end
  -- Counts by race, for the per-tick push (counts, not lists).
  local function counts_by_race(list)
    local counts = {}
    for _, rec in ipairs(list) do
      counts[rec.race] = (counts[rec.race] or 0) + 1
    end
    local out = dfh_arr()
    for race, n in pairs(counts) do
      out[#out+1] = {race = race, count = n}
    end
    table.sort(out, function(a, b) return a.count > b.count end)
    return out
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
    wildlife_by_race = counts_by_race(wildlife),
    visitors = visitors,
    visitor_count = #visitors,
    livestock = livestock,
    livestock_count = #livestock,
    livestock_by_race = counts_by_race(livestock),
    total_active_units = total,
    -- Reconciliation: the class counts sum to the game's count.
    -- If this is false, a unit was dropped silently (a bug).
    reconciled = (#citizens + #ghosts + #dead + #hostiles + #wildlife + #visitors
                  + #livestock) == total,
    },
  }
end)
if not ok then
  result = {ok = false, section = 'units', error = tostring(err)}
end
dfh_print(result)
