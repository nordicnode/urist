-- act_animal.lua — animal handling writes (R2-21).
-- PARAMS: op, unit_id, building_id (assign), enable (mark).
--   assign_pasture: put a tame animal in a pen/pasture civzone.
--     The assignment is TWO writes (masspit.rb precedent, live
--     2026-12-12): the zone's assigned_units gains the unit id
--     AND the unit gains a BuildingCivzoneAssigned general ref
--     naming the zone. Either alone is not an assignment the
--     game acts on. Any previous pasture assignment is removed
--     first (an animal has one pasture).
--   unassign_pasture: remove both halves.
--   mark_slaughter: set/clear flags2.slaughter (animal-control
--     .lua precedent). A pet (owned) animal is refused: the game
--     does not slaughter pets. Marking only designates; a
--     SlaughterAnimal job at a butcher's shop does the work.
--   mark_gelding: set/clear flags3.marked_for_gelding
--     (R2-21 remainder). Males only, not already gelded; the
--     GeldAnimal job at a farmer's workshop does the work and
--     sets flags3.gelded (sterile, calmer, more meat).
--   assign_training (R2-21 remainder2): mode war/hunting/
--     tame/none (+ optional trainer_id; absent/-1 = any
--     available trainer). Writes the Pets/Livestock screen's
--     record: ui.equipment.training_assignments entry
--     (animal_id, trainer_id, flags any_trainer /
--     any_unassigned_trainer / train_war / train_hunt; live
--     2026-12-13). War/hunting need a tame adult of a
--     trainable caste, uncaged, in a pasture or animal
--     training zone for the job to fire (pastured dog became
--     TRAINED_WAR; unpastured dog sat untrained). Tame mode
--     is for a captured wild / partly-trained animal: caste
--     must carry PET/PET_EXOTIC and a fully wild animal
--     (training_level 9 WildUntamed) must be caged. The game
--     clears train_war/train_hunt when training completes
--     (profession TRAINED_WAR/TRAINED_HUNTER is the done
--     read, live 2026-12-13).
--   assign_cage / unassign_cage (remainder2): a built Cage
--     building's assigned_units gains/loses the unit id —
--     that single write is the assignment the game acts on
--     (live 2026-12-13: cat assigned, a HAUL_ANIMALS dwarf
--     caged it, flags1.caged + CONTAINED_IN_ITEM ref added
--     by the game; unassigning released it). Pets refused
--     (a pet cannot be caged). Grazers refused: they starve
--     in a cage with no grass.
--   assign_restraint / unassign_restraint (work/restraint
--     leg): a built Chain building's assigned unit pointer
--     (live 2026-12-14: Chain has no assigned_units vector;
--     setting assigned, a HAUL_ANIMALS dwarf leads the animal
--     in and the game sets chained + flags1.chained +
--     BUILDING_CHAIN ref). Pasture assignment is cleared
--     first — a pastured dog chained once was led back to
--     its pasture and released (live). Jail restraints
--     (is_room + flags.justice, R2-16) and owned animals
--     (pet/work) are refused. Unassign clears both pointers;
--     a dwarf releases it.
--   assign_work_animal (work/restraint leg): owner_id is a
--     citizen; the animal must be TRAINED_WAR/TRAINED_HUNTER
--     with no owner. The write is the animal's own
--     relationship_ids.Pet slot = owner unit id (live
--     2026-12-14: adopted cat 10206 Pet=10205, owner's slot
--     -1 — the old reverse-scan pet checks never fired) plus
--     a histfig pet_owner link (strength 100, the adopted
--     cat's shape) when both histfigs exist. Pasture is
--     cleared first: a pastured work dog stays in its
--     pasture and never follows (live). IRREVERSIBLE: there
--     is no unassign op, matching the game.
--   forbid_clutch (remainder2): set/clear flags.forbid on
--     the EGG items contained in a built NestBox building —
--     a forbidden clutch is not collected, so a fertilized
--     clutch can hatch (docs/ANIMAL_HUSBANDRY.md §6.3).
-- Every op validates before writing and reads back after.
-- Prints one JSON object; refusals carry kind='precondition'.
local function refuse(msg)
  result = {ok = false, kind = 'precondition', error = msg}
end
local ok, err = pcall(function()
  if PARAMS.op == 'forbid_clutch' then
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      refuse('no building with id '
        .. tostring(PARAMS.building_id))
      return
    end
    if b:getType() ~= df.building_type.NestBox then
      refuse('building ' .. b.id .. ' is not a nest box'
        .. ' (forbid_clutch takes a built NestBox id from'
        .. ' GET /v1/animals nest_boxes)')
      return
    end
    local enable = PARAMS.enable == true
    local eggs, before_forbidden = 0, 0
    for _, ci in ipairs(b.contained_items) do
      if ci.item:getType() == df.item_type.EGG then
        eggs = eggs + ci.item.stack_size
        if ci.item.flags.forbid then
          before_forbidden = before_forbidden
            + ci.item.stack_size
        end
      end
    end
    if enable and eggs == 0 then
      refuse('nest box #' .. b.id .. ' holds no eggs to'
        .. ' forbid; a layer must claim it and lay first'
        .. ' (GET /v1/animals eggs_in_boxes)')
      return
    end
    for _, ci in ipairs(b.contained_items) do
      if ci.item:getType() == df.item_type.EGG then
        ci.item.flags.forbid = enable
      end
    end
    local after_forbidden = 0
    for _, ci in ipairs(b.contained_items) do
      if ci.item:getType() == df.item_type.EGG
          and ci.item.flags.forbid then
        after_forbidden = after_forbidden
          + ci.item.stack_size
      end
    end
    local want = enable and eggs or 0
    if after_forbidden ~= want then
      result = {ok = false, kind = 'verification',
        error = 'clutch forbid read-back mismatch: '
          .. after_forbidden .. ' forbidden of ' .. eggs
          .. ' eggs, want ' .. want}
      return
    end
    result = {ok = true, op = PARAMS.op, building_id = b.id,
      eggs = eggs, before_forbidden = before_forbidden,
      eggs_forbidden = after_forbidden, enabled = enable}
    return
  end
  local u = df.unit.find(PARAMS.unit_id)
  if u == nil then
    refuse('no unit with id ' .. tostring(PARAMS.unit_id))
    return
  end
  local is_an = dfh_try(function()
    return dfhack.units.isAnimal(u) end, false)
  local is_tame = is_an and dfh_try(function()
    return dfhack.units.isTame(u) end, false)
  -- Taming assignment is the one op aimed at a wild animal.
  local wild_ok = PARAMS.op == 'assign_training'
    and (PARAMS.mode == 'tame' or PARAMS.mode == 'none')
  if not is_an or (not is_tame and not wild_ok) then
    refuse('unit ' .. u.id .. ' is not a tame animal')
    return
  end
  local race = df.global.world.raws.creatures.all[u.race]
    .creature_id
  -- The animal's own Pet slot holds its owner (pet adoption
  -- or work-animal assignment); -1 = unowned.
  local function owner_id()
    local pet = dfh_try(
      function() return u.relationship_ids.Pet end, nil)
    if pet ~= nil and pet >= 0 then return pet end
    return nil
  end
  local function clear_assignment()
    for _, b in ipairs(df.global.world.buildings.all) do
      if b:getType() == df.building_type.Civzone then
        for i = #b.assigned_units - 1, 0, -1 do
          if b.assigned_units[i] == u.id then
            b.assigned_units:erase(i)
          end
        end
      end
    end
    for i = #u.general_refs - 1, 0, -1 do
      if u.general_refs[i]:getType()
          == df.general_ref_type.BUILDING_CIVZONE_ASSIGNED then
        u.general_refs:erase(i)
      end
    end
  end
  local function read_assignment()
    local listed, ref = nil, nil
    for _, b in ipairs(df.global.world.buildings.all) do
      if b:getType() == df.building_type.Civzone then
        for _, uid in ipairs(b.assigned_units) do
          if uid == u.id then listed = b.id end
        end
      end
    end
    for _, r in ipairs(u.general_refs) do
      if r:getType()
          == df.general_ref_type.BUILDING_CIVZONE_ASSIGNED then
        ref = r.building_id
      end
    end
    return listed, ref
  end
  if PARAMS.op == 'assign_pasture' then
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      refuse('no building with id '
        .. tostring(PARAMS.building_id))
      return
    end
    if b:getType() ~= df.building_type.Civzone
        or not dfh_try(function()
          return b.zone_flags.pen_pasture end, false) then
      refuse('building ' .. b.id .. ' is not a pen/pasture zone'
        .. ' (create one with create_zone zone_type=pen_pasture)')
      return
    end
    if not dfh_try(function()
        return b.zone_flags.active end, false) then
      refuse('pasture zone ' .. b.id .. ' is not active')
      return
    end
    local before_listed, before_ref = read_assignment()
    clear_assignment()
    b.assigned_units:insert('#', u.id)
    local ref = df.general_ref_building_civzone_assignedst:new()
    ref.building_id = b.id
    u.general_refs:insert('#', ref)
    local listed, ref_id = read_assignment()
    if listed ~= b.id or ref_id ~= b.id then
      result = {ok = false, kind = 'verification',
        error = 'pasture assignment read-back mismatch: listed='
          .. tostring(listed) .. ' ref=' .. tostring(ref_id)
          .. ' want ' .. b.id}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, building_id = b.id,
      before_pasture = before_ref or before_listed,
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      zone_pos = dfh_arr({b.x1, b.y1, b.z}),
      zone_tiles = (b.x2 - b.x1 + 1) * (b.y2 - b.y1 + 1)}
  elseif PARAMS.op == 'unassign_pasture' then
    local before_listed, before_ref = read_assignment()
    clear_assignment()
    local listed, ref_id = read_assignment()
    if listed ~= nil or ref_id ~= nil then
      result = {ok = false, kind = 'verification',
        error = 'unassign read-back still assigned: listed='
          .. tostring(listed) .. ' ref=' .. tostring(ref_id)}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race,
      before_pasture = before_ref or before_listed}
  elseif PARAMS.op == 'mark_slaughter' then
    local enable = PARAMS.enable == true
    if enable and owner_id() ~= nil then
      refuse(race .. ' ' .. u.id .. ' is owned by unit '
        .. owner_id() .. ' (pet or work animal); owned '
        .. 'animals cannot be slaughtered')
      return
    end
    local before = u.flags2.slaughter == true
    u.flags2.slaughter = enable
    if (u.flags2.slaughter == true) ~= enable then
      result = {ok = false, kind = 'verification',
        error = 'slaughter flag read-back mismatch'}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, before = before, marked = enable}
  elseif PARAMS.op == 'mark_gelding' then
    local enable = PARAMS.enable == true
    if enable and u.sex ~= 1 then
      refuse(race .. ' ' .. u.id
        .. ' is female; only males are gelded')
      return
    end
    if enable and u.flags3.gelded then
      refuse(race .. ' ' .. u.id .. ' is already gelded')
      return
    end
    local before = u.flags3.marked_for_gelding == true
    u.flags3.marked_for_gelding = enable
    if (u.flags3.marked_for_gelding == true) ~= enable then
      result = {ok = false, kind = 'verification',
        error = 'gelding flag read-back mismatch'}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, before = before, marked = enable,
      gelded = u.flags3.gelded == true}
  elseif PARAMS.op == 'assign_training' then
    local mode = PARAMS.mode
    if mode ~= 'war' and mode ~= 'hunting'
        and mode ~= 'tame' and mode ~= 'none' then
      refuse('assign_training mode must be war, hunting,'
        .. ' tame or none, got ' .. tostring(mode))
      return
    end
    local caste = df.global.world.raws.creatures.all[u.race]
      .caste[u.caste]
    local profession = tostring(df.profession[u.profession])
    if mode == 'war' or mode == 'hunting' then
      local flag = mode == 'war' and 'TRAINABLE_WAR'
        or 'TRAINABLE_HUNTING'
      if not caste.flags[flag] then
        refuse(race .. ' ' .. u.id .. ' cannot be trained'
          .. ' for ' .. mode .. ' (caste has no '
          .. flag .. ' token; dogs are the usual animal)')
        return
      end
      if not dfh_try(function()
          return dfhack.units.isAdult(u) end, false) then
        refuse(race .. ' ' .. u.id .. ' is not an adult;'
          .. ' juveniles cannot take war/hunting training')
        return
      end
      if u.flags1.caged then
        refuse(race .. ' ' .. u.id .. ' is caged; release'
          .. ' it first (unassign_cage, or assign_pasture)'
          .. ' — war/hunting training needs it loose in a'
          .. ' pasture or animal training zone')
        return
      end
      local want_prof = mode == 'war' and 'TRAINED_WAR'
        or 'TRAINED_HUNTER'
      if profession == want_prof then
        refuse(race .. ' ' .. u.id .. ' is already '
          .. want_prof)
        return
      end
    elseif mode == 'tame' then
      if not (caste.flags.PET
          or caste.flags.PET_EXOTIC) then
        refuse(race .. ' ' .. u.id .. ' cannot be tamed'
          .. ' (caste has no PET / PET_EXOTIC token)')
        return
      end
      if is_tame and u.training_level == 7 then
        refuse(race .. ' ' .. u.id .. ' is already fully'
          .. ' tame (Domesticated); tame assignment does'
          .. ' nothing — use war/hunting if trainable')
        return
      end
      if u.training_level == 9 and not u.flags1.caged then
        refuse(race .. ' ' .. u.id .. ' is fully wild and'
          .. ' not caged; initial taming is done from a cage'
          .. ' (capture it in a cage trap first)')
        return
      end
    end
    local trainer_id = PARAMS.trainer_id
    if trainer_id == nil then trainer_id = -1 end
    if mode ~= 'none' and trainer_id ~= -1 then
      local t = df.unit.find(trainer_id)
      if t == nil or not dfh_try(function()
          return dfhack.units.isCitizen(t) end, false) then
        refuse('trainer_id ' .. tostring(trainer_id)
          .. ' is not a citizen of this fort')
        return
      end
      if not t.status.labors.ANIMALTRAIN then
        refuse('trainer unit ' .. trainer_id .. ' does not'
          .. ' hold the ANIMALTRAIN labor (labor_toggle it'
          .. ' on first, or omit trainer_id for any'
          .. ' available trainer)')
        return
      end
    end
    local vec = df.global.ui.equipment.training_assignments
    local before_mode = nil
    for i = #vec - 1, 0, -1 do
      if vec[i].animal_id == u.id then
        if vec[i].flags.train_war then before_mode = 'war'
        elseif vec[i].flags.train_hunt then
          before_mode = 'hunting'
        else before_mode = 'tame' end
        vec:erase(i)
      end
    end
    if mode ~= 'none' then
      local e = df.training_assignment:new()
      e.animal_id = u.id
      e.trainer_id = trainer_id
      if trainer_id == -1 then
        e.flags.any_trainer = true
        e.flags.any_unassigned_trainer = true
      end
      e.flags.train_war = mode == 'war'
      e.flags.train_hunt = mode == 'hunting'
      vec:insert('#', e)
    end
    local after_mode, after_trainer = nil, nil
    for _, e in ipairs(vec) do
      if e.animal_id == u.id then
        if e.flags.train_war then after_mode = 'war'
        elseif e.flags.train_hunt then
          after_mode = 'hunting'
        else after_mode = 'tame' end
        after_trainer = e.trainer_id
      end
    end
    local want_mode = mode ~= 'none' and mode or nil
    if after_mode ~= want_mode then
      result = {ok = false, kind = 'verification',
        error = 'training assignment read-back mismatch: '
          .. tostring(after_mode) .. ', want '
          .. tostring(want_mode)}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, before_mode = before_mode, mode = mode,
      trainer_id = after_trainer,
      profession = profession,
      training_level = u.training_level,
      caged = u.flags1.caged == true}
  elseif PARAMS.op == 'assign_cage'
      or PARAMS.op == 'unassign_cage' then
    local function cage_listing()
      local listed = nil
      for _, b in ipairs(df.global.world.buildings.all) do
        if b:getType() == df.building_type.Cage then
          for _, uid in ipairs(b.assigned_units) do
            if uid == u.id then listed = b.id end
          end
        end
      end
      return listed
    end
    local function clear_cages()
      for _, b in ipairs(df.global.world.buildings.all) do
        if b:getType() == df.building_type.Cage then
          for i = #b.assigned_units - 1, 0, -1 do
            if b.assigned_units[i] == u.id then
              b.assigned_units:erase(i)
            end
          end
        end
      end
    end
    local before_cage = cage_listing()
    if PARAMS.op == 'unassign_cage' then
      clear_cages()
      if cage_listing() ~= nil then
        result = {ok = false, kind = 'verification',
          error = 'unassign_cage read-back still listed'}
        return
      end
      result = {ok = true, op = PARAMS.op, unit_id = u.id,
        race = race, before_cage = before_cage,
        caged = u.flags1.caged == true}
      return
    end
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      refuse('no building with id '
        .. tostring(PARAMS.building_id))
      return
    end
    if b:getType() ~= df.building_type.Cage then
      refuse('building ' .. b.id .. ' is not a built Cage'
        .. ' (make_cage at a carpenter, then build_furniture'
        .. ' kind=Cage; GET /v1/animals cages lists built'
        .. ' cages)')
      return
    end
    local stage = dfh_try(function()
      return b.construction_stage end, nil)
    if stage ~= nil and stage < 1 then
      refuse('cage #' .. b.id .. ' is still under'
        .. ' construction (stage ' .. stage .. ')')
      return
    end
    if owner_id() ~= nil then
      refuse(race .. ' ' .. u.id .. ' is owned by unit '
        .. owner_id() .. ' (pet or work animal); owned '
        .. 'animals cannot be caged')
      return
    end
    local caste = df.global.world.raws.creatures.all[u.race]
      .caste[u.caste]
    if caste.flags.GRAZER then
      refuse(race .. ' ' .. u.id .. ' is a grazer; it would'
        .. ' starve in a cage with no grass (pasture it'
        .. ' instead)')
      return
    end
    clear_cages()
    b.assigned_units:insert('#', u.id)
    if cage_listing() ~= b.id then
      result = {ok = false, kind = 'verification',
        error = 'cage assignment read-back mismatch'}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, building_id = b.id,
      before_cage = before_cage,
      caged = u.flags1.caged == true,
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      cage_pos = dfh_arr({b.centerx, b.centery, b.z})}
  elseif PARAMS.op == 'assign_restraint'
      or PARAMS.op == 'unassign_restraint' then
    local function restraint_listing()
      local listed = nil
      for _, b in ipairs(df.global.world.buildings.all) do
        if b:getType() == df.building_type.Chain then
          local au = dfh_try(function()
            return b.assigned end, nil)
          local cu = dfh_try(function()
            return b.chained end, nil)
          if (au ~= nil and au.id == u.id)
              or (cu ~= nil and cu.id == u.id) then
            listed = b.id
          end
        end
      end
      return listed
    end
    local function clear_restraints()
      -- Assigned pointers only: the chained pointer is the
      -- game's release record (see header).
      for _, b in ipairs(df.global.world.buildings.all) do
        if b:getType() == df.building_type.Chain then
          local au = dfh_try(function()
            return b.assigned end, nil)
          if au ~= nil and au.id == u.id then
            b.assigned = nil
          end
        end
      end
    end
    local function assigned_listing()
      for _, b in ipairs(df.global.world.buildings.all) do
        if b:getType() == df.building_type.Chain then
          local au = dfh_try(function()
            return b.assigned end, nil)
          if au ~= nil and au.id == u.id then
            return b.id
          end
        end
      end
      return nil
    end
    local before_restraint = restraint_listing()
    if PARAMS.op == 'unassign_restraint' then
      clear_restraints()
      if assigned_listing() ~= nil then
        result = {ok = false, kind = 'verification',
          error = 'unassign_restraint read-back still '
            .. 'assigned'}
        return
      end
      result = {ok = true, op = PARAMS.op, unit_id = u.id,
        race = race, before_restraint = before_restraint,
        chained = u.flags1.chained == true}
      return
    end
    local b = df.building.find(PARAMS.building_id)
    if b == nil then
      refuse('no building with id '
        .. tostring(PARAMS.building_id))
      return
    end
    if b:getType() ~= df.building_type.Chain then
      refuse('building ' .. b.id .. ' is not a built Chain '
        .. 'restraint (build_furniture kind=Chain from a '
        .. 'chain/rope item; GET /v1/animals restraints '
        .. 'lists built restraints)')
      return
    end
    local stage = dfh_try(function()
      return b.construction_stage end, nil)
    if stage ~= nil and stage < 1 then
      refuse('restraint #' .. b.id .. ' is still under '
        .. 'construction (stage ' .. stage .. ')')
      return
    end
    if dfh_try(function() return b.is_room end, false)
        and dfh_try(function()
          return b.flags.justice end, false) then
      refuse('restraint #' .. b.id .. ' is a jail cell '
        .. '(is_room + justice); prisoners go there, not a '
        .. 'guard animal — build another Chain')
      return
    end
    local occupant = dfh_try(function()
      return b.assigned end, nil)
    local chained_u = dfh_try(function()
      return b.chained end, nil)
    if (occupant ~= nil and occupant.id ~= u.id)
        or (chained_u ~= nil and chained_u.id ~= u.id) then
      local occ = occupant ~= nil and occupant.id
        or chained_u.id
      refuse('restraint #' .. b.id .. ' already holds unit '
        .. occ .. '; unassign it first or build another '
        .. 'Chain')
      return
    end
    if owner_id() ~= nil then
      refuse(race .. ' ' .. u.id .. ' is owned by unit '
        .. owner_id() .. ' (pet or work animal); owned '
        .. 'animals cannot be chained')
      return
    end
    if u.flags1.caged then
      refuse(race .. ' ' .. u.id .. ' is caged; release it '
        .. 'first (unassign_cage)')
      return
    end
    if u.flags1.chained
        and before_restraint ~= b.id then
      refuse(race .. ' ' .. u.id .. ' is chained to '
        .. 'restraint #' .. tostring(before_restraint)
        .. '; unassign_restraint and let a dwarf release '
        .. 'it before reposting')
      return
    end
    local caste = df.global.world.raws.creatures.all[u.race]
      .caste[u.caste]
    local before_listed, before_ref = read_assignment()
    clear_assignment()
    clear_restraints()
    b.assigned = u
    local au = dfh_try(function() return b.assigned end, nil)
    if au == nil or au.id ~= u.id then
      result = {ok = false, kind = 'verification',
        error = 'restraint assignment read-back mismatch'}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, building_id = b.id,
      before_restraint = before_restraint,
      before_pasture = before_ref or before_listed,
      chained = u.flags1.chained == true,
      grazer = caste.flags.GRAZER == true,
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z}),
      restraint_pos = dfh_arr({b.centerx, b.centery, b.z})}
  elseif PARAMS.op == 'assign_work_animal' then
    local profession = tostring(df.profession[u.profession])
    if profession ~= 'TRAINED_WAR'
        and profession ~= 'TRAINED_HUNTER' then
      refuse(race .. ' ' .. u.id .. ' is ' .. profession
        .. ', not TRAINED_WAR/TRAINED_HUNTER; only a trained '
        .. 'animal can be assigned as a work animal '
        .. '(assign_training first)')
      return
    end
    if owner_id() ~= nil then
      refuse(race .. ' ' .. u.id .. ' is already owned by '
        .. 'unit ' .. owner_id() .. '; work-animal '
        .. 'assignment is irreversible and cannot be moved')
      return
    end
    if u.flags1.caged then
      refuse(race .. ' ' .. u.id .. ' is caged; release it '
        .. 'first (unassign_cage)')
      return
    end
    if u.flags1.chained then
      refuse(race .. ' ' .. u.id .. ' is chained to a '
        .. 'restraint; unassign_restraint first')
      return
    end
    local owner = df.unit.find(PARAMS.owner_id)
    if owner == nil or not dfh_try(function()
        return dfhack.units.isCitizen(owner) end, false) then
      refuse('owner_id ' .. tostring(PARAMS.owner_id)
        .. ' is not a citizen of this fort')
      return
    end
    local before_listed, before_ref = read_assignment()
    clear_assignment()
    u.relationship_ids.Pet = owner.id
    -- Histfig pet_owner link (the adopted animal's shape:
    -- target_hf = owner histfig, link_strength 100), when
    -- both histfigs exist and the link is absent. The Pet
    -- slot alone drives following; the link is the history /
    -- offload record.
    local link_added = false
    local ahf = dfh_try(function()
      return df.historical_figure.find(u.hist_figure_id)
    end, nil)
    local ohf_id = dfh_try(function()
      return owner.hist_figure_id end, nil)
    if ahf ~= nil and ohf_id ~= nil and ohf_id >= 0 then
      local have = false
      for _, l in ipairs(ahf.histfig_links) do
        if l._type == df.histfig_hf_link_pet_ownerst
            and l.target_hf == ohf_id then
          have = true
        end
      end
      if not have then
        local link = df.histfig_hf_link_pet_ownerst:new()
        link.target_hf = ohf_id
        link.link_strength = 100
        ahf.histfig_links:insert('#', link)
        link_added = true
      end
    end
    if owner_id() ~= owner.id then
      result = {ok = false, kind = 'verification',
        error = 'work-animal owner read-back mismatch: '
          .. tostring(owner_id()) .. ', want ' .. owner.id}
      return
    end
    result = {ok = true, op = PARAMS.op, unit_id = u.id,
      race = race, owner_id = owner.id,
      profession = profession,
      before_pasture = before_ref or before_listed,
      histfig_link_added = link_added,
      pos = dfh_arr({u.pos.x, u.pos.y, u.pos.z})}
  else
    refuse('unknown animal op ' .. tostring(PARAMS.op))
  end
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
