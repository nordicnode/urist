-- act_job.lua — queue a job on a workshop via Lua (phase 4).
-- PARAMS: building_id (int), job_type (int, df.job_type value),
-- reaction_name (string or nil — set for CustomReaction jobs),
-- count (int, default 1 — how many copies to queue),
-- do_now (bool, default false — set job.flags.do_now, e.g. a
-- high-priority PullLever: lever.rb sets do_now on a priority
-- pull, and the harness's queue_job passes it through).
-- product_item_type (string name or nil) + product_subtype (string
-- name or nil — both together): the ITEM the plain Make* job makes,
-- resolved against the world raws (dfhack.items.getSubtypeDef).
-- REQUIRED for the garment jobs (MakeArmor/MakePants/MakeGloves/
-- MakeHelm/MakeShoes): their name rendering reads
-- raws.itemdefs.<type>[job.item_subtype], and a job queued without
-- that field (item_type/item_subtype left at -1) makes DF read index
-- -1 of the table — one pointer BEFORE it — then append the name of
-- that garbage object (live 2026-12-08: 40 SIGABRTs, stack
-- rb_bug/libruby <- std::string::append <- DF dwarfmode render,
-- r15 = -1; the fort died ~8 s after every unpause). Setting the
-- product fields is what the q-menu job carries, so the name renders
-- and no index is ever -1.
-- Workshop item jobs (beds, barrels, brewing) are REACTIONS in
-- 0.47.05, not job types: use job_type 211 (CustomReaction) with
-- reaction_name e.g. 'BREW_DRINK_FROM_PLANT' or 'MAKE WOODEN BED'.
-- Plain jobs (e.g. PrepareMeal=115, MakeBarrel=127) take no
-- reaction_name. Job items are built from the reaction's reagents
-- (same fields as df.job_item), which is what the game does when the
-- q-menu creates the job — a bare job with no job_items is never
-- claimed. The job is linked into world.jobs AND inserted into the
-- building's jobs list (linkIntoWorld alone never dispatches).
-- Prints one JSON object.
local ok, err = pcall(function()
  local bid = PARAMS.building_id
  local b = df.building.find(bid)
  if b == nil then error('no building #' .. tostring(bid)) end
  if b.jobs == nil then error('building #' .. tostring(bid) .. ' takes no jobs') end
  local jt = PARAMS.job_type
  if type(jt) ~= 'number' then error('job_type must be an int (df.job_type value)') end
  -- VG-21 guard: a siege-engine job (Load/Fire Catapult/Ballista)
  -- queued on a non-SiegeEngine building dispatches only to a
  -- SIEGEOPERATE dwarf, and workshop dispatch is head-of-line,
  -- so with no siege operator it permanently blocks
  -- every job behind it (proven live 2026-12-12: FireCatapult
  -- head blocked make_bed 9,124 ticks; removeJob did not remove
  -- it). Refuse before creating anything. The daemon's
  -- repair_workshop_jobs scan heals saves already carrying one.
  local SIEGE_JOB_TYPES = {
    [df.job_type.LoadCatapult] = true,
    [df.job_type.LoadBallista] = true,
    [df.job_type.FireCatapult] = true,
    [df.job_type.FireBallista] = true}
  if SIEGE_JOB_TYPES[jt]
      and b:getType() ~= df.building_type.SiegeEngine then
    error('job_type ' .. tostring(df.job_type[jt])
          .. ' is a siege-engine job and building #' .. tostring(bid)
          .. ' is not a SiegeEngine: it would block the '
          .. 'building queue (VG-21)')
  end
  local count = PARAMS.count or 1
  if count < 1 then error('count must be >= 1') end
  -- Product item of a plain Make* job (see the header). Both fields or
  -- neither: a half-specified product is a precondition failure, never
  -- a job the game cannot name.
  local product_type, product_subtype = nil, nil
  if PARAMS.product_item_type ~= nil or PARAMS.product_subtype ~= nil then
    if type(PARAMS.product_item_type) ~= 'string'
        or df.item_type[PARAMS.product_item_type] == nil then
      error('unknown product item_type: '
            .. tostring(PARAMS.product_item_type))
    end
    if type(PARAMS.product_subtype) ~= 'string' then
      error('product_subtype must be a subtype NAME, got '
            .. tostring(PARAMS.product_subtype))
    end
    product_type = df.item_type[PARAMS.product_item_type]
    local want = PARAMS.product_subtype
    local n = dfhack.items.getSubtypeCount(product_type)
    for i = 0, n - 1 do
      local def = dfhack.items.getSubtypeDef(product_type, i)
      if def ~= nil and tostring(def.name) == want then
        product_subtype = i
        break
      end
    end
    if product_subtype == nil then
      error('no ' .. PARAMS.product_item_type .. ' subtype named '
            .. want .. ' in this world\'s raws')
    end
  end
  -- Defense in depth at the Lua layer: an itemdef-rendered job
  -- type (garments + the abort types) queued without a product pair
  -- is the -1 crash shape, whoever the caller is. Refuse before
  -- creating anything; the Python queue path supplies the pair
  -- for garments and refuses direct MakeWeapon outright.
  -- MakeShield/MakeAmmo/MakeTrapComponent joined 2026-12-12:
  -- a bare -1/-1 job of those types aborts DF live (scratch
  -- proof proof/small-fixes-live/PROOF.md). MakeToy/MakeTool
  -- are absent: their bare jobs complete vacuously, no abort.
  local ITEMDEF_JOB_TYPES = {
    [df.job_type.MakeArmor] = true, [df.job_type.MakeHelm] = true,
    [df.job_type.MakePants] = true, [df.job_type.MakeGloves] = true,
    [df.job_type.MakeShoes] = true, [df.job_type.MakeWeapon] = true,
    [df.job_type.MakeShield] = true, [df.job_type.MakeAmmo] = true,
    [df.job_type.MakeTrapComponent] = true}
  if ITEMDEF_JOB_TYPES[jt] and product_type == nil then
    error('job_type ' .. tostring(df.job_type[jt])
          .. ' needs a product item_type/subtype: a bare job '
          .. 'renders from itemdefs index -1 and aborts DF')
  end
  local reaction = nil
  if PARAMS.reaction_name ~= nil then
    reaction = nil
    for i = 0, 3000 do
      local r = df.reaction.find(i)
      if r == nil then break end
      if r.code == PARAMS.reaction_name then reaction = r break end
    end
    if reaction == nil then error('unknown reaction: ' .. tostring(PARAMS.reaction_name)) end
  end
  -- Validate job_items BEFORE creating any job: the per-copy
  -- loop below used to validate inside copy 1..n, so a bad spec
  -- with count > 1 queued earlier copies and then errored — the
  -- caller read failure while jobs existed.
  if PARAMS.job_items ~= nil then
    if type(PARAMS.job_items) ~= 'table' then
      error('job_items must be an array')
    end
    if #PARAMS.job_items == 0 then
      error('job_items must not be empty')
    end
    for _, spec in ipairs(PARAMS.job_items) do
      if type(spec) ~= 'table' then
        error('job_items entries must be objects')
      end
      if type(spec.item_type) ~= 'string'
          or df.item_type[spec.item_type] == nil then
        error('unknown job item_type: ' .. tostring(spec.item_type))
      end
      if type(spec.quantity) ~= 'number' or spec.quantity < 1 then
        error('job item quantity must be >= 1')
      end
      if spec.mat_type ~= nil
          and type(spec.mat_type) ~= 'number' then
        error('job item mat_type must be a number')
      end
      if spec.mat_index ~= nil
          and type(spec.mat_index) ~= 'number' then
        error('job item mat_index must be a number')
      end
    end
  end
  local made = {}
  for n = 1, count do
    local job = df.job:new()
    job.job_type = jt
    job.pos.x = b.centerx
    job.pos.y = b.centery
    job.pos.z = b.z
    if PARAMS.do_now then job.flags.do_now = true end
    if product_type ~= nil then
      job.item_type = product_type
      job.item_subtype = product_subtype
    end
    if reaction ~= nil then
      job.reaction_name = reaction.code
      -- DFHack Lua vectors are 0-BASED (ipairs yields ri = 0, 1,
      -- ... and reagents[0] is the first). Standard-Lua 1-based
      -- thinking (`ri - 1`) puts -1 in the first job_item's
      -- reagent_index — an out-of-bounds reagent lookup the game
      -- hits when a dwarf gathers materials, crashing DF a few
      -- ticks after the job is queued (verified live 2026-11-27:
      -- every queued job died at tick 2-3; 20 advances with no
      -- job survived). reagent_index is ri as yielded, no -1.
      for ri, rg in ipairs(reaction.reagents) do
        local ji = df.job_item:new()
        ji.item_type = rg.item_type
        ji.item_subtype = rg.item_subtype
        ji.mat_type = rg.mat_type
        ji.mat_index = rg.mat_index
        ji.quantity = rg.quantity
        ji.has_material_reaction_product = rg.has_material_reaction_product
        ji.reaction_class = rg.reaction_class
        ji.metal_ore = rg.metal_ore
        ji.min_dimension = rg.min_dimension
        ji.has_tool_use = rg.has_tool_use
        ji.reaction_id = reaction.index
        ji.reagent_index = ri
        ji.flags1:assign(rg.flags1)
        ji.flags2:assign(rg.flags2)
        ji.flags3:assign(rg.flags3)
        job.job_items:insert('#', ji)
      end
    end
    if PARAMS.job_items ~= nil then
      -- Plain jobs that consume a material (ConstructSlab 212:
      -- 1 stone) carry NO job_items from a reaction — a bare job
      -- runs its timer and vanishes producing nothing (live
      -- 2026-12-03: 8 slab jobs queued, 0 slabs, stone
      -- untouched). The caller supplies the items: item_type is
      -- a df.item_type NAME ("BOULDER"), mat_type/mat_index -1
      -- is any material, as the q-menu job carries. Validated
      -- before anything is written: a bad name or quantity is a
      -- precondition failure, never a corrupt job.
      if type(PARAMS.job_items) ~= 'table' then
        error('job_items must be an array')
      end
      if #PARAMS.job_items == 0 then
        -- A JSON object (or an empty array) has no array part:
        -- ipairs below would silently build zero items and the
        -- job would be bare again. Refuse instead.
        error('job_items must not be empty')
      end
      for _, spec in ipairs(PARAMS.job_items) do
        if type(spec) ~= 'table' then
          error('job_items entries must be objects')
        end
        -- item_type is a df.item_type NAME ("BOULDER"); anything
        -- else is a precondition failure, never a corrupt job.
        -- (A null item_type used to mean "any item" for a
        -- PrepareMeal placeholder — live-disproved 2026-12-04,
        -- so the null form was removed rather than kept as a
        -- trap for the next reader.)
        if type(spec.item_type) ~= 'string'
            or df.item_type[spec.item_type] == nil then
          error('unknown job item_type: '
                .. tostring(spec.item_type))
        end
        local item_type = df.item_type[spec.item_type]
        if type(spec.quantity) ~= 'number' or spec.quantity < 1 then
          error('job item quantity must be >= 1')
        end
        if spec.mat_type ~= nil
            and type(spec.mat_type) ~= 'number' then
          error('job item mat_type must be a number')
        end
        if spec.mat_index ~= nil
            and type(spec.mat_index) ~= 'number' then
          error('job item mat_index must be a number')
        end
        local ji = df.job_item:new()
        ji.item_type = item_type
        ji.item_subtype = -1
        ji.mat_type = spec.mat_type or -1
        ji.mat_index = spec.mat_index or -1
        ji.quantity = spec.quantity
        -- R2-20 industries: SmeltOre's product lookup was
        -- suspected to key on the ore item's metal_ore flag (the
        -- q-menu job carries it; the reaction path copies it
        -- from reagents). Evidence: SmeltOre job 241 with
        -- [galena, charcoal] and metal_ore unset ran 40 s,
        -- consumed both items, and produced no lead bar (live
        -- 2026-12-04). The metal_ore hypothesis is DEAD: job
        -- 311 with metal_ore=1 on the galena cancelled in <21s
        -- ("Needs galena") — the flag breaks item matching
        -- instead of fixing the smelt. The option stays (the
        -- reaction path copies metal_ore from reagents, so a
        -- reaction job may still need it), but it does not fix
        -- the plain SmeltOre job.
        if spec.metal_ore ~= nil then
          -- metal_ore is an INTEGER field in r8 (the reaction
          -- reagents carry it as an int); a Lua boolean is
          -- rejected ("integer expected"), so coerce truthy to 1.
          ji.metal_ore = spec.metal_ore and 1 or 0
        end
        ji.reaction_id = -1
        ji.reagent_index = -1
        job.job_items:insert('#', ji)
      end
    end
    -- The game expects every workshop job to carry a BUILDING_HOLDER
    -- general_ref pointing at its workshop. Without it,
    -- dfhack.job.getHolder(job) returns nil and the game segfaults
    -- (silent death in the game thread) when a dwarf claims and
    -- works the job. This was the root cause of the run #12/#13/#14
    -- deaths (verified live 2026-11-27: 3/3 advances died with a
    -- correctly-built job lacking the ref; 3/3 survived with the
    -- ref, a dwarf claimed and worked the job, and a bed job
    -- completed and produced a bed). The ref is added here, before
    -- the job is linked into the world.
    local ref = df.general_ref_building_holderst:new()
    ref.building_id = b.id
    job.general_refs:insert('#', ref)
    -- linkIntoWorld(job, true): the second arg is REQUIRED. With
    -- one arg it is a no-op — it assigns no id and inserts nothing
    -- (verified live 2026-11-27: id stays -1, world.jobs.list
    -- unchanged). The job then lives only in the building's list
    -- with id -1, a corrupt job: the game crashes a few ticks
    -- later when it processes it (DFHack's own changelog confirms
    -- corrupted jobs crash the game; runs #12a3/#13/#14 all died
    -- at tick 3-4 after queueing [-1] jobs, while 20 advances
    -- with no job survived). With `true` it assigns the next id
    -- from the game's counter and inserts into world.jobs.list.
    dfhack.job.linkIntoWorld(job, true)
    b.jobs:insert('#', job)
    -- Fail fast: a workshop job without a holder is corrupt and
    -- crashes the game when a dwarf works it (see above). If the
    -- ref did not stick, reject the queue instead of handing the
    -- game a job that will kill it.
    local holder = dfhack.job.getHolder(job)
    if holder == nil or holder.id ~= b.id then
      error('job #' .. tostring(job.id) .. ' has no BUILDING_HOLDER ref')
    end
    table.insert(made, job.id)
  end
  result = {ok = true, action = 'queue-job', building_id = bid,
    job_type = jt, reaction_name = PARAMS.reaction_name,
    job_ids = dfh_arr(made), count = count}
end)
if not ok then
  result = {ok = false, action = 'queue-job', error = tostring(err)}
end
dfh_print(result)
