-- buildings.lua — every building + summary by type.
-- Prints one JSON object: {"ok": true, "section": "buildings", ...}
local ok, err = pcall(function()
  local list = dfh_arr()
  local by_type = {}
  -- Location map (LP-26/VG-49): fortress-site abstract
  -- buildings by id -> {kind, deity_id}. A civzone's
  -- location_id points into this vector (live-probed
  -- 2026-12-13: -1 = no location; a temple dedicated to a
  -- deity reads deity_type Deity + deity_data.Deity). The
  -- breaking-dwarf intervention line uses it to recognize
  -- a temple that already exists (hand-building one is
  -- live-refuted, STRESS.md §2.7). Best-effort: an
  -- unreadable site yields an empty map and zones carry
  -- no location fields, never a guess.
  local locations = dfh_try(function()
    local map = {}
    local site = df.world_site.find(df.global.ui.site_id)
    if not site then return map end
    for _, lb in ipairs(site.buildings) do
      local entry = {kind = tostring(
        df.abstract_building_type[lb:getType()]):lower()}
      if df.abstract_building_templest:is_instance(lb)
          and lb.deity_type == df.temple_deity_type.Deity then
        entry.deity_id = lb.deity_data.Deity
      end
      map[lb.id] = entry
    end
    return map
  end, {})
  -- Activity-zone registration (hospital-zone track,
  -- 2026-12-14): the game iterates
  -- world.buildings.other[ACTIVITY_ZONE] for zone logic; a
  -- civzone absent from it is inert (a lua-created hospital
  -- hauled no supplies and treated nobody until registered).
  -- Emit zone_registered on Civzone entries so an inert zone
  -- is visible, never guessed. Best-effort: unreadable vector
  -- omits the field.
  local activity_zones = dfh_try(function()
    local set = {}
    local vec = df.global.world.buildings.other[
      df.buildings_other_id.ACTIVITY_ZONE]
    for _, zb in ipairs(vec) do set[zb.id] = true end
    return set
  end, nil)
  for _, b in ipairs(df.global.world.buildings.all) do
    local t = b:getType()
    local tname = tostring(df.building_type[t])
    by_type[tname] = (by_type[tname] or 0) + 1
    local jobs = dfh_try(function() return #b.jobs end, nil)
    local contained = dfh_try(function() return #b.contained_items end, nil)
    -- Stockpiles have no construction_stage field at all (found
    -- live 2026-11-26: one stockpile broke the whole buildings
    -- section) — read it best-effort, omit when unavailable.
    local stage = dfh_try(function() return b.construction_stage end,
                          nil)
    -- Workshop subtype (Carpenters/Still/Kitchen/...) — the planner
    -- needs it to find the still/carpenter by id (phase 4). FarmPlot
    -- and furniture structs have no `.type` field at all, so the
    -- subtype read is best-effort and omitted when unavailable.
    -- R2-20 industries: the same read for Furnaces, via
    -- df.furnace_type (WoodFurnace/Smelter/GlassFurnace/Kiln/
    -- MagmaSmelter/MagmaGlassFurnace/MagmaKiln/Custom) — without
    -- it the harness cannot tell a smelter from a kiln in the
    -- observe state. A Custom-subtype furnace (soap maker's
    -- workshop, screw press) reads back as "Custom" here; its
    -- def code (SOAP_MAKER / SCREW_PRESS) is a separate read
    -- (CUSTOM_WORKSHOP_ROUTE, UNVERIFIED). Furnace subtype ids
    -- are live df.furnace_type values (design doc, probed
    -- 2026-12-04).
    local subtype = dfh_try(function()
      if tname == 'Workshop' then
        local st = b:getSubtype()
        if st ~= nil and st ~= -1 then
          return tostring(df.workshop_type[st])
        end
      elseif tname == 'Furnace' then
        local st = b:getSubtype()
        if st ~= nil and st ~= -1 then
          return tostring(df.furnace_type[st])
        end
      end
      return nil
    end, nil)
    -- FarmPlot crop for the current season (best-effort): the
    -- plant raw index planted this season (-1 = fallow), plus the
    -- raw id when one is planted. The planner needs to SEE the
    -- crop to know whether a plot still needs one (LP-2: the
    -- planner never set a crop because the state never showed
    -- one). plant_id is 0-based, -1 = fallow (act_farm_crop.lua);
    -- a missing crop_index means the read failed, never "fallow".
    local crop_index = dfh_try(function()
      if tname ~= 'FarmPlot' then return nil end
      return b.plant_id[df.global.cur_season]
    end, nil)
    local crop = dfh_try(function()
      if tname ~= 'FarmPlot' then return nil end
      if crop_index == nil or crop_index < 0 then return nil end
      local raw = df.global.world.raws.plants.all[crop_index]
      if raw == nil then return nil end
      return tostring(raw.id)
    end, nil)
    -- Trap subtype / state / links (lever wiring, LEVER-1 §6.1):
    -- a lever is building_trapst with trap_type Lever, read via
    -- getSubtype() through df.trap_type — proven live 2026-11-30
    -- (lever building 8 read Trap/Lever). state is 0/1.
    -- linked_mechanisms follows lever.rb lever_descr: each
    -- linked mechanism's BUILDING_HOLDER general ref names the
    -- target building; when the target responds to gate_flags
    -- (floodgate / hatch / grate / bars / bridge) its gate
    -- state is read (closed/opened, closing/opening with
    -- timer). A Door has no gate_flags — its state lives in
    -- door_flags.closed (proven live 2026-11-30, VG-24).
    -- Every read is best-effort (dfh_try, omit when
    -- unavailable): a Trap with no trap_type is "unknown", never
    -- a guessed lever.
    local trap_type = dfh_try(function()
      if tname ~= 'Trap' then return nil end
      local st = b:getSubtype()
      if st ~= nil and st ~= -1 then
        return tostring(df.trap_type[st])
      end
      return nil
    end, nil)
    local trap_state = dfh_try(function()
      if tname ~= 'Trap' then return nil end
      return b.state
    end, nil)
    -- Door/Hatch lock state (typed-ids-macros): door_flags.
    -- forbidden is the lock bit act_door_lock.lua writes (the
    -- game's own "Forbid Passage" bit). The postcondition
    -- check for lock_door reads it from this section, and the
    -- snapshot marks locked doors. Best-effort like every
    -- other field here: omitted when unreadable, never guessed.
    local forbidden = dfh_try(function()
      if tname ~= 'Door' and tname ~= 'Hatch' then return nil end
      return b.door_flags.forbidden
    end, nil)
    -- Captured by invaders (shelter-sealing live 2026-12-13:
    -- a goblin standing on the door tile captured it and
    -- lock_door refused). The planner must not re-emit a
    -- lock that cannot land; the wall-seal is the seal then.
    local captured = dfh_try(function()
      if tname ~= 'Door' and tname ~= 'Hatch' then return nil end
      return b.door_flags.taken_by_invaders
    end, nil)
    -- Floodgate / hatch / grate / bars state (R2-14 flood
    -- wiring): gate_flags (closed / closing / opening /
    -- collapsing / has_support) + timer. A Door has no
    -- gate_flags (its state lives in door_flags.closed, VG-24),
    -- so Door is not in this list even though Hatch is. One
    -- dfh_try per field: a missing field omits itself, never
    -- the whole read (the struct's field set is documented in
    -- ADVANCED_MECHANICS §6, not proven live). A type that does
    -- not respond to gate_flags carries no gate_flags, never a
    -- guess — the flood module treats gate state as "unknown"
    -- until this read-back lands.
    local gate_flags = dfh_try(function()
      if tname ~= 'Floodgate' and tname ~= 'Hatch'
        and tname ~= 'GrateWall' and tname ~= 'GrateFloor'
        and tname ~= 'BarsVertical' and tname ~= 'BarsFloor' then
        return nil
      end
      local g = b.gate_flags
      if g == nil then return nil end
      local out = {}
      local closed = dfh_try(function() return g.closed end, nil)
      if closed ~= nil then out.closed = closed end
      local closing = dfh_try(function() return g.closing end, nil)
      if closing ~= nil then out.closing = closing end
      local opening = dfh_try(function() return g.opening end, nil)
      if opening ~= nil then out.opening = opening end
      local collapsing = dfh_try(function()
        return g.collapsing end, nil)
      if collapsing ~= nil then out.collapsing = collapsing end
      local has_support = dfh_try(function()
        return g.has_support end, nil)
      if has_support ~= nil then out.has_support = has_support end
      local timer = dfh_try(function() return b.timer end, nil)
      if timer ~= nil then out.timer = timer end
      return out
    end, nil)
    local linked_mechanisms = dfh_try(function()
      if tname ~= 'Trap' then return nil end
      local linked = dfh_arr()
      for _, item in ipairs(b.linked_mechanisms) do
        local target_id = nil
        for _, ref in ipairs(item.general_refs) do
          if tostring(df.general_ref_type[ref:getType()])
              == 'BUILDING_HOLDER' then
            target_id = dfh_try(function()
              return ref.building_id end, nil)
            break
          end
        end
        -- No holder ref, no target: the link is unreadable, so
        -- the entry is omitted (best-effort) rather than emitted
        -- without a target_id, which levers.linked_targets
        -- rejects as malformed.
        if target_id ~= nil then
          local entry = {item_id = item.id, target_id = target_id}
          local tgt = df.building.find(target_id)
          if tgt ~= nil then
            entry.target_type = tostring(
              df.building_type[tgt:getType()])
            -- VG-24: a Door has no gate_flags, so the gate
            -- path below reads nothing for it and the entry
            -- got no target_state (proven live 2026-11-30:
            -- lever 8 linked to door 9 read back with no
            -- target_state). A door's state lives in
            -- door_flags.closed (door_state.lua probe, same
            -- day: True when closed, False when open,
            -- flipping with each pull). Doors carry no
            -- closing/opening timer, so none is invented
            -- for them — the timer suffix stays gate-only.
            if entry.target_type == 'Door' then
              local door = dfh_try(function()
                return tgt.door_flags end, nil)
              if door ~= nil then
                entry.target_state = door.closed and 'closed'
                  or 'opened'
              end
            else
              local gate = dfh_try(function()
                return tgt.gate_flags end, nil)
              if gate ~= nil then
                local gstate = gate.closed and 'closed' or 'opened'
                local timer = dfh_try(function()
                  return tgt.timer end, nil)
                if gate.closing and timer ~= nil then
                  gstate = gstate .. ', closing (' .. tostring(timer)
                    .. ')'
                elseif gate.opening and timer ~= nil then
                  gstate = gstate .. ', opening (' .. tostring(timer)
                    .. ')'
                end
                entry.target_state = gstate
              end
            end
          end
          linked[#linked+1] = entry
        end
      end
      return linked
    end, nil)
    -- Civzone kind (idle-and-breaking-dwarf; R2-11 also reads
    -- it for hospital presence): the zone_flags kind bit
    -- (meeting_area, pen_pasture, ...) — the same names
    -- act_zone.lua sets (actions.ZONE_KINDS). The planner's
    -- meeting-area rule and the snapshot need to tell a meeting
    -- area from a pen: a Civzone whose kind cannot be read
    -- carries no zone_kind, never a guess.
    local zone_kind = dfh_try(function()
      if tname ~= 'Civzone' then return nil end
      local kinds = {'meeting_area', 'pen_pasture', 'pit_pond',
        'hospital', 'animal_training', 'fishing',
        'garbage_dump', 'gather', 'clay', 'sand',
        'water_source'}
      for _, kind in ipairs(kinds) do
        if b.zone_flags[kind] then return kind end
      end
      return nil
    end, nil)
    local entry = {
      id = b.id,
      type = tname,
      type_id = t,
      x1 = b.x1, y1 = b.y1, x2 = b.x2, y2 = b.y2, z = b.z,
      center = dfh_arr({b.centerx, b.centery, b.z}),
      jobs = jobs,
      contained_items = contained,
    }
    if stage ~= nil then entry.construction_stage = stage end
    if subtype ~= nil then entry.subtype = subtype end
    if zone_kind ~= nil then entry.zone_kind = zone_kind end
    -- Location link (see the map above): location_id -1 = a
    -- bare zone; >= 0 resolves through the site map to
    -- location_type (+ location_deity for a deity temple).
    -- An id the map cannot resolve still emits location_id
    -- alone — the zone carries SOMETHING, kind unknown.
    if tname == 'Civzone' then
      if activity_zones ~= nil then
        entry.zone_registered = activity_zones[b.id] == true
      end
      local loc_id = dfh_try(function()
        return b.location_id end, nil)
      if loc_id ~= nil then
        entry.location_id = loc_id
        local loc = locations[loc_id]
        if loc ~= nil then
          entry.location_type = loc.kind
          if loc.deity_id ~= nil then
            entry.location_deity = loc.deity_id
          end
        end
      end
    end
    if crop_index ~= nil then entry.crop_index = crop_index end
    if crop ~= nil then entry.crop = crop end
    -- FarmPlot fertilization (R2-21 remainder): the seasonal
    -- fertilize flag the q-menu toggles plus current/max
    -- fertilization (live struct dump 2026-12-13: plot #5
    -- seasonal_fertilize false, current 0, max 3 on 3x3).
    -- Best-effort: unreadable omits, never guesses.
    if tname == 'FarmPlot' then
      local sf = dfh_try(function()
        return b.farm_flags.seasonal_fertilize end, nil)
      if sf ~= nil then entry.seasonal_fertilize = sf end
      local cf = dfh_try(function()
        return b.current_fertilization end, nil)
      if cf ~= nil then entry.current_fertilization = cf end
      local mf = dfh_try(function()
        return b.max_fertilization end, nil)
      if mf ~= nil then entry.max_fertilization = mf end
    end
    -- NestBox clutch (R2-21 remainder, eggs): contained EGG
    -- units — the egg route's read-back.
    if tname == 'NestBox' then
      local eggs = dfh_try(function()
        local n = 0
        for _, ci in ipairs(b.contained_items) do
          if ci.item:getType() == df.item_type.EGG then
            n = n + ci.item.stack_size
          end
        end
        return n
      end, nil)
      if eggs ~= nil then entry.eggs = eggs end
    end
    if trap_type ~= nil then entry.trap_type = trap_type end
    if trap_state ~= nil then entry.state = trap_state end
    if zone_kind ~= nil then entry.zone_kind = zone_kind end
    -- G1/VG-37: coffin burial read-back. Live field shape
    -- (2026-12-12 dump): burial_mode.allow_burial +
    -- no_citizens/no_pets (inverted); there is no building
    -- unit_id — the occupant is the contained CORPSE item's
    -- unit_id. Unreadable emits nothing, never a guess.
    if tname == 'Coffin' then
      local bc = dfh_try(function()
        return b.burial_mode.allow_burial
          and not b.burial_mode.no_citizens end, nil)
      if bc ~= nil then entry.burial_citizens = bc end
      local bp = dfh_try(function()
        return b.burial_mode.allow_burial
          and not b.burial_mode.no_pets end, nil)
      if bp ~= nil then entry.burial_pets = bp end
      local occ = dfh_try(function()
        for _, ci in ipairs(b.contained_items) do
          if ci.item:getType() == df.item_type.CORPSE then
            return ci.item.unit_id
          end
        end
        return nil
      end, nil)
      if occ ~= nil and occ >= 0 then
        entry.occupant_id = occ
      end
    end
    -- R2-16: a jail cell is a Chain/Cage with is_room AND
    -- flags.justice (both live-proven necessary together,
    -- r2-16-dungeon; room alone downgraded ten variants).
    -- Emit both bits + is_metal (a wooden cage with both bits
    -- still downgraded; iron cage jailed; rope chain jailed)
    -- so justice.jail_inventory counts usable cells only.
    -- Unreadable omits the field (unknown, never "not a jail").
    if tname == 'Chain' or tname == 'Cage' then
      local is_room = dfh_try(function() return b.is_room end, nil)
      if is_room ~= nil then entry.is_room = is_room end
      local justice = dfh_try(
        function() return b.flags.justice end, nil)
      if justice ~= nil then entry.justice = justice end
      local is_metal = dfh_try(function()
        local m = dfhack.matinfo.decode(b)
        if m == nil or m.material == nil then return nil end
        return m.material.flags.IS_METAL
      end, nil)
      if is_metal ~= nil then entry.is_metal = is_metal end
      if is_room then
        local desc = dfh_try(function()
          return dfhack.buildings.getRoomDescription(b) end, nil)
        if desc ~= nil and desc ~= '' then
          entry.room_desc = desc
        end
      end
    end
    if forbidden ~= nil then entry.forbidden = forbidden end
    if captured ~= nil then entry.captured = captured end
    if gate_flags ~= nil then entry.gate_flags = gate_flags end
    -- Stockpile categories (food-buffer-rot, 2026-12-12): the
    -- settings.flags names that are on — the planner must tell a
    -- FOOD stockpile (food hauled in, never rots) from a wood /
    -- refuse pile, which stores no food at all. The live embark
    -- fort had NO stockpile of any kind at tick 267926 and every
    -- gathered plant rotted where it fell; a category-blind
    -- "a stockpile exists" read would have hidden the same gap
    -- behind a wood pile. Best-effort: an unreadable settings
    -- struct omits the field (unknown, never "no categories").
    if tname == 'Stockpile' then
      local cats = dfh_try(function()
        local out = dfh_arr()
        for k, v in pairs(b.settings.flags) do
          if v == true then out[#out+1] = tostring(k) end
        end
        table.sort(out)
        return out
      end, nil)
      if cats ~= nil then entry.stockpile_categories = cats end
      local mb = dfh_try(function() return b.max_barrels end, nil)
      if mb ~= nil then entry.max_barrels = mb end
    end
    if linked_mechanisms ~= nil then
      entry.linked_mechanisms = linked_mechanisms
    end
    list[#list+1] = entry
  end
  local summary = dfh_arr()
  for k, v in pairs(by_type) do
    summary[#summary+1] = {type = k, count = v}
  end
  table.sort(summary, function(a, b) return a.count > b.count end)
  result = {
    ok = true, section = 'buildings',
    buildings = {
      list = list,
      count = #list,
      summary = summary,
    },
  }
end)
if not ok then
  result = {ok = false, section = 'buildings', error = tostring(err)}
end
dfh_print(result)
