-- probe_animals.lua — the fort's tame animals + pen/pasture zones
-- (R2-21 animal handling breadth; docs/ANIMAL_HUSBANDRY.md §17.2).
-- Per animal: id, race (raw id), sex (0 female, 1 male — live
-- 2026-12-12, animal-control.lua agrees), age years, pos, owner
-- (pet owner unit id or nil; reverse scan of relationship_ids.Pet,
-- same reader as probe_unit.lua), grazer value (caste.misc.grazer,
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
  local owners = {}
  for _, other in ipairs(df.global.world.units.active) do
    local pet = dfh_try(
      function() return other.relationship_ids.Pet end, nil)
    if pet ~= nil and pet >= 0 then owners[pet] = other.id end
  end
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
        owner = owners[u.id],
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
            wild_caged = wild_caged}
end)
if not ok then
  result = {ok = false, probe = 'animals', error = tostring(err)}
end
dfh_print(result)
