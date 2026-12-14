-- probe_animals.lua — the fort's tame animals + pen/pasture zones
-- (R2-21 animal handling breadth; docs/ANIMAL_HUSBANDRY.md §17.2).
-- Per animal: id, race (raw id), sex (0 female, 1 male — live
-- 2026-12-12, animal-control.lua agrees), age years, pos, owner
-- (the animal's OWN relationship_ids.Pet slot holds the owner
-- unit id, -1 = none — live 2026-12-14: adopted cat 10206
-- Pet=10205 while owner 10205's Pet slot is -1; the old reverse
-- scan read every owner as nil, so pets were slaughter/cage
-- candidates), grazer value (caste.misc.grazer,
-- 0 = not a grazer; yak 464 live), milkable (dfhack.units.
-- isMilkable), milk_ready (milkable and no MilkCounter misc trait
-- — the workorder.lua rule: the trait's presence means milked
-- within the caste.misc.milkable tick interval), shearable /
-- shear_ready (caste.shearable_tissue_layer length vs the unit's
-- bp_modifiers — the workorder.lua canShearCreature rule),
-- egg_layer, pregnant (pregnancy_timer > 0), marked_slaughter
-- (flags2.slaughter), gelded / marked_gelding (flags3), pasture
-- (civzone building id from the unit's BuildingCivzoneAssigned
-- general ref, or nil), training_level, wound_count, job type.
-- Per pasture: id, pos, size, tiles, assigned unit ids.
-- Nest boxes (R2-21 remainder, eggs): id, pos, construction
-- stage, contained EGG units/stacks — a claimed box with a
-- clutch reads eggs > 0; no box = egg-layers lay nothing.
-- Training/cages (R2-21 remainder2): per animal also
-- trainable_war / trainable_hunting (caste
-- TRAINABLE_WAR / TRAINABLE_HUNTING — dog carries both,
-- live 2026-12-13), profession name (TRAINED_WAR 99 /
-- TRAINED_HUNTER 98 after training, STANDARD 102 before),
-- caged (flags1.caged), cage (built Cage building id whose
-- assigned_units lists it, or nil), training_mode /
-- trainer_id from ui.equipment.training_assignments
-- (animal_id / trainer_id / flags train_war / train_hunt;
-- live 2026-12-13: pastured dog + war assignment became
-- TRAINED_WAR within ~2000 ticks). Also training_zones
-- (animal_training civzones), cages (built Cage buildings
-- with assigned unit ids), nest-box eggs_forbidden
-- (contained EGG items with flags.forbid — the clutch
-- forbidding read), and wild_caged (non-tame caged animals
-- a trainer could tame: race, sex, age, training_level,
-- tamable = caste PET / PET_EXOTIC, assignment).
-- Prints one JSON object.
local ok, err = pcall(function()
  -- Training assignments (R2-21 remainder2): the vector the
  -- Pets/Livestock screen writes; one entry per animal.
  local assignment_of = {}
  local vec = dfh_try(function()
    return df.global.ui.equipment.training_assignments end, nil)
  if vec ~= nil then
    for _, e in ipairs(vec) do
      local mode = 'tame'
      if e.flags.train_war then mode = 'war'
      elseif e.flags.train_hunt then mode = 'hunting' end
      assignment_of[e.animal_id] = {
        mode = mode, trainer_id = e.trainer_id}
    end
  end
  local pastures = dfh_arr()
  local pasture_of = {}
  local training_zones = dfh_arr()
  local cages = dfh_arr()
  local cage_of = {}
  -- Restraints (R2-21 work/restraint leg): a built Chain
  -- building carries assigned/chained UNIT pointers (not an
  -- assigned_units vector — live 2026-12-14, Chain #22: the
  -- field does not exist; setting assigned made a dwarf lead
  -- the dog in, then chained + flags1.chained set by the
  -- game). jail = is_room + flags.justice (R2-16): a jail
  -- restraint is for prisoners, never a guard animal.
  local restraints = dfh_arr()
  local restraint_of = {}
  -- Reachability anchor: one living citizen. A restraint no
  -- citizen can walk to (chain tile or any neighbour) can
  -- never draw the HAUL_ANIMALS job that chains a guard to
  -- it (R2-21 follow-up: chain #25 boxed in by other
  -- buildings, assigned ~60k ticks, never chained). No
  -- citizen / unreadable map = reachable nil (unknown),
  -- never a guessed false.
  local anchor = nil
  for _, u in ipairs(df.global.world.units.active) do
    if dfh_try(function()
        return dfhack.units.isCitizen(u) end, false)
        and not dfh_try(function()
          return dfhack.units.isDead(u) end, false) then
      anchor = u.pos
      break
    end
  end
  -- Reachable means the haul can actually happen, not just
  -- pathing: chain #25 [99,97,55] reads canWalkBetween=true
  -- on every neighbour yet never drew a haul job in ~60k
  -- ticks (twice; the same dog chained on #22 in ~20 s).
  -- Its only non-building floor neighbour is [99,98] — the
  -- rest are wagon/chain/cage tiles or a boulder. #22 has
  -- four. The hauler and the animal each need a stand tile
  -- beside the chain, so reachable = at least two
  -- neighbours that are floor-shaped, carry no building,
  -- and walk to a citizen.
  local FLOOR_SHAPES = {FLOOR = true, RAMP_UP = true,
    RAMP_DOWN = true, STAIR_UP = true, STAIR_DOWN = true,
    STAIR_UPDOWN = true, PEBBLES = true}
  local function restraint_reachable(b)
    if anchor == nil then return nil end
    local stands = 0
    for dx = -1, 1 do
      for dy = -1, 1 do
        if dx ~= 0 or dy ~= 0 then
          local x, y = b.centerx + dx, b.centery + dy
          local shape = dfh_try(function()
            local tt = dfhack.maps.getTileType(x, y, b.z)
            return df.tiletype_shape[
              df.tiletype.attrs[tt].shape]
          end, nil)
          local occ = dfh_try(function()
            local block = dfhack.maps.getTileBlock(x, y, b.z)
            return block.occupancy[x % 16][y % 16].building
          end, nil)
          if shape ~= nil and FLOOR_SHAPES[tostring(shape)]
              and occ ~= nil and tonumber(occ) == 0 then
            local ok = dfh_try(function()
              return dfhack.maps.canWalkBetween(
                {x = x, y = y, z = b.z}, anchor)
            end, nil)
            if ok == true then stands = stands + 1 end
          end
        end
      end
    end
    return stands >= 2
  end
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.Cage then
      local assigned = dfh_arr()
      for _, uid in ipairs(b.assigned_units) do
        assigned[#assigned + 1] = uid
        cage_of[uid] = b.id
      end
      cages[#cages + 1] = {
        id = b.id,
        pos = dfh_arr({b.centerx, b.centery, b.z}),
        stage = dfh_try(function()
          return b.construction_stage end, nil),
        assigned = assigned,
      }
    end
    if b:getType() == df.building_type.Chain then
      local assigned = dfh_arr()
      local au = dfh_try(function() return b.assigned end, nil)
      if au ~= nil then
        assigned[#assigned + 1] = au.id
        restraint_of[au.id] = b.id
      end
      local cu = dfh_try(function() return b.chained end, nil)
      restraints[#restraints + 1] = {
        id = b.id,
        pos = dfh_arr({b.centerx, b.centery, b.z}),
        stage = dfh_try(function()
          return b.construction_stage end, nil),
        assigned = assigned,
        chained_id = cu ~= nil and cu.id or nil,
        jail = (dfh_try(function()
            return b.is_room end, false) == true)
          and (dfh_try(function()
            return b.flags.justice end, false) == true),
        reachable = restraint_reachable(b),
      }
    end
    if b:getType() == df.building_type.Civzone
        and dfh_try(function()
          return b.zone_flags.animal_training end, false) then
      training_zones[#training_zones + 1] = {
        id = b.id,
        pos = dfh_arr({b.x1, b.y1, b.z}),
        width = b.x2 - b.x1 + 1, height = b.y2 - b.y1 + 1,
        tiles = (b.x2 - b.x1 + 1) * (b.y2 - b.y1 + 1),
        active = dfh_try(function()
          return b.zone_flags.active end, false) == true,
      }
    end
    if b:getType() == df.building_type.Civzone
        and dfh_try(function()
          return b.zone_flags.pen_pasture end, false) then
      local assigned = dfh_arr()
      for _, uid in ipairs(b.assigned_units) do
        assigned[#assigned + 1] = uid
        pasture_of[uid] = b.id
      end
      pastures[#pastures + 1] = {
        id = b.id,
        pos = dfh_arr({b.x1, b.y1, b.z}),
        width = b.x2 - b.x1 + 1, height = b.y2 - b.y1 + 1,
        tiles = (b.x2 - b.x1 + 1) * (b.y2 - b.y1 + 1),
        active = dfh_try(function()
          return b.zone_flags.active end, false) == true,
        assigned = assigned,
      }
    end
  end
  local animals = dfh_arr()
  local wild_caged = dfh_arr()
  for _, u in ipairs(df.global.world.units.active) do
    local is_an = dfh_try(function()
      return dfhack.units.isAnimal(u) end, false)
    local is_tame = is_an and dfh_try(function()
      return dfhack.units.isTame(u) end, false)
    -- Dead tame animals stay in units.active (live 2026-12-12:
    -- slaughtered dog 5414 still listed, isDead true).
    local is_dead = dfh_try(function()
      return dfhack.units.isDead(u) end, false)
    if is_an and not is_tame and not is_dead
        and u.flags1.caged then
      local raw = df.global.world.raws.creatures.all[u.race]
      local caste = raw.caste[u.caste]
      local asg = assignment_of[u.id]
      wild_caged[#wild_caged + 1] = {
        id = u.id,
        race = raw.creature_id,
        sex = u.sex,
        age = dfh_try(function()
          return dfhack.units.getAge(u) end, nil),
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
        training_level = u.training_level,
        tamable = (caste.flags.PET
          or caste.flags.PET_EXOTIC) == true,
        cage = cage_of[u.id],
        training_mode = asg and asg.mode or nil,
        trainer_id = asg and asg.trainer_id or nil,
      }
    end
    if is_an and is_tame and not is_dead then
      local raw = df.global.world.raws.creatures.all[u.race]
      local caste = raw.caste[u.caste]
      local milkable = dfh_try(function()
        return dfhack.units.isMilkable(u) end, false) == true
      local milk_trait = nil
      if milkable then
        milk_trait = dfh_try(function()
          return dfhack.units.getMiscTrait(
            u, df.misc_trait_type.MilkCounter, false) end, nil)
      end
      -- Shear: any shearable tissue layer whose required length
      -- the unit's wool has reached (workorder.lua rule).
      local shearable, shear_ready = false, false
      for _, stl in ipairs(caste.shearable_tissue_layer) do
        if stl.length > 0 then
          shearable = true
          for _, bpi in ipairs(stl.bp_modifiers_idx) do
            local have = dfh_try(function()
              return u.appearance.bp_modifiers[bpi] end, nil)
            if have ~= nil and have >= stl.length then
              shear_ready = true
            end
          end
        end
      end
      local ref_pasture = nil
      for _, r in ipairs(u.general_refs) do
        if r:getType()
            == df.general_ref_type.BUILDING_CIVZONE_ASSIGNED then
          ref_pasture = r.building_id
        end
      end
      local cur = u.job.current_job
      local asg = assignment_of[u.id]
      animals[#animals + 1] = {
        id = u.id,
        race = raw.creature_id,
        sex = u.sex,
        age = dfh_try(function()
          return dfhack.units.getAge(u) end, nil),
        pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
        owner = (u.relationship_ids.Pet ~= nil
          and u.relationship_ids.Pet >= 0)
          and u.relationship_ids.Pet or nil,
        -- misc.grazer is 32767 for non-grazers (live: dog);
        -- the GRAZER caste flag decides.
        grazer = caste.flags.GRAZER and caste.misc.grazer or 0,
        milkable = milkable,
        milk_ready = milkable and milk_trait == nil,
        milk_counter = milk_trait and milk_trait.value or nil,
        shearable = shearable,
        shear_ready = shear_ready,
        egg_layer = dfh_try(function()
          return dfhack.units.isEggLayer(u) end, false) == true,
        pregnant = (u.pregnancy_timer or 0) > 0,
        marked_slaughter = u.flags2.slaughter == true,
        gelded = u.flags3.gelded == true,
        marked_gelding = u.flags3.marked_for_gelding == true,
        pasture = ref_pasture or pasture_of[u.id],
        pasture_ref = ref_pasture,
        pasture_listed = pasture_of[u.id],
        training_level = u.training_level,
        -- No generic TRAINABLE caste flag exists live
        -- (BitArray read errors, 2026-12-13): the raw
        -- [TRAINABLE] token sets both specific flags.
        trainable_war = caste.flags.TRAINABLE_WAR == true,
        trainable_hunting =
          caste.flags.TRAINABLE_HUNTING == true,
        profession = tostring(df.profession[u.profession]),
        caged = u.flags1.caged == true,
        cage = cage_of[u.id],
        chained = u.flags1.chained == true,
        restraint = restraint_of[u.id],
        training_mode = asg and asg.mode or nil,
        trainer_id = asg and asg.trainer_id or nil,
        wound_count = #u.body.wounds,
        job = cur and tostring(df.job_type[cur.job_type]) or nil,
      }
    end
  end
  local nest_boxes = dfh_arr()
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.NestBox then
      local eggs, egg_stacks, eggs_forbidden = 0, 0, 0
      for _, ci in ipairs(b.contained_items) do
        if ci.item:getType() == df.item_type.EGG then
          eggs = eggs + ci.item.stack_size
          egg_stacks = egg_stacks + 1
          if ci.item.flags.forbid then
            eggs_forbidden = eggs_forbidden
              + ci.item.stack_size
          end
        end
      end
      nest_boxes[#nest_boxes + 1] = {
        id = b.id,
        pos = dfh_arr({b.centerx, b.centery, b.z}),
        stage = dfh_try(function()
          return b.construction_stage end, nil),
        eggs = eggs, egg_stacks = egg_stacks,
        eggs_forbidden = eggs_forbidden,
      }
    end
  end
  result = {ok = true, probe = 'animals', animals = animals,
            pastures = pastures, nest_boxes = nest_boxes,
            training_zones = training_zones, cages = cages,
            restraints = restraints,
            wild_caged = wild_caged}
end)
if not ok then
  result = {ok = false, probe = 'animals', error = tostring(err)}
end
dfh_print(result)
