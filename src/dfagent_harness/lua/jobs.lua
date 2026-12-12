-- jobs.lua — queued jobs (linked-list walk) + manager orders.
-- Manager-order / job struct fields are dumped generically (dfh_dump):
-- no live instance existed on a fresh fort to probe field names against,
-- so named fields are read best-effort and the raw scalar dump is kept.
-- Prints one JSON object: {"ok": true, "section": "jobs", ...}
--
-- The job's display name is DERIVED here, never read from
-- dfhack.job.getName: getName segfaults nondeterministically
-- (SIGABRT via libruby rb_bug, ~20 crashes/day on the live fort —
-- proof/live-df-crash-cluster/PROOF.md). A pcall cannot catch a
-- segfault, and no job shape or state distinguishes the fatal call
-- (the same list walks fine dozens of times, then dies once), so
-- there is no safe way to call it. The derived name equals the
-- name the game prints in a cancellation announcement for every
-- case the harness verifies by cancel:
--   * reaction jobs: the reaction code, spaced and lowercased
--     ("BREW_DRINK_FROM_PLANT" -> "brew drink from plant") —
--     verified live 2026-12-05 (getName read "Brew drink from
--     plant" / "Make wooden bed"; announcements print the same).
--   * Make* garment/craft jobs the harness queues with a
--     material-less job_item (mat_type -1, "any material"): DF
--     renders "Make unknown material <Noun>" — verified live
--     for MakeCrafts ("Make unknown material Crafts", 500x tight
--     loop 2026-12-06, plus the discriminator). MakeShoes follows
--     the same rendering path and job_item shape (CLOTH, mat -1);
--     its live name is unobservable — calling getName on it
--     crashes the DF (PROOF.md section 4k) — so it is inferred,
--     not directly verified.
--     Without this the derived name ("make crafts") never
--     matches the announcement, and the cancel reads as a vanish
--     (the make_slab defect lesson: a cancel misread as vanished
--     hides the failure the model needs to see).
--   * everything else: the job_type code, spaced and lowercased
--     ("ConstructBuilding" -> "construct building"). Plain jobs
--     with no material qualifier (Fish, Drink2, Sleep,
--     ConstructBuilding, PullLever, ...) render exactly this.
-- MakeCharcoal / MakeAsh are deliberately NOT in the
-- unknown-material list: their product is a fixed substance,
-- not a material variant, so no material qualifier is expected
-- (unverified — do not add them without a live getName read).
-- MakeWeapon is not either: its jobs arrive via manager order
-- with specific materials (BAR GOLD + BAR COAL), never mat -1.
local function display_from_code(code)
  local s = tostring(code)
  s = s:gsub("(%l)(%u)", "%1 %2")
  s = s:gsub("_", " ")
  s = s:gsub("%s+", " ")
  s = s:gsub("^%s+", ""):gsub("%s+$", "")
  return s:lower()
end

-- Live df.job_type names only (fixture-grounded by
-- tests/test_job_type_names.py): the garment types are
-- MakeArmor/MakePants — there is no MakeShirt/MakeTrousers in
-- the 0.47.05 enum, so those keys never matched and garment
-- cancel names derived without the material qualifier.
-- Garment types map to their product item_type: the cancel
-- noun is the subtype def name (shirt/trousers, live
-- 2026-12-12), resolved per job. MakeCrafts has no single
-- product subtype; its verified noun is the type noun.
local MAKE_MATERIAL_TYPES = {
  MakeCrafts = true, MakeShoes = 'SHOES', MakeArmor = 'ARMOR',
  MakePants = 'PANTS', MakeGloves = 'GLOVES', MakeHelm = 'HELM',
}

local ok, err = pcall(function()
  local list = dfh_arr()
  local by_type = {}
  local node = df.global.world.jobs.list
  local guard = 0
  while node ~= nil and guard < 100000 do
    guard = guard + 1
    local job = node.item
    if job ~= nil then
      local tname = tostring(df.job_type[job.job_type])
      by_type[tname] = (by_type[tname] or 0) + 1
      local reaction = dfh_try(function() return job.reaction_name end,
                               nil)
      list[#list+1] = {
        id = job.id,
        type = tname,
        -- Numeric job_type + reaction_name, so the material
        -- fail-fast can count jobs already queued (a brew is
        -- CustomReaction + BREW_DRINK_FROM_PLANT; the name alone
        -- cannot tell a brew from a MAKE WOODEN BED). Without
        -- these the model queued 4 brews against 2 empty barrels
        -- (run #12): the Materials line said "enough for 2 brews"
        -- even after 2 were already queued.
        job_type = job.job_type,
        reaction = reaction,
        -- The job's display name, derived (see the header note):
        -- the daemon matches a cancellation to the task's own job
        -- by this name, and the announcement never carries the
        -- job id, so the derived name must equal the game's
        -- printed name for the verified cases above. Never call
        -- dfhack.job.getName here — it segfaults (see header).
        name = dfh_try(function()
          if reaction ~= nil and reaction ~= "" then
            return display_from_code(reaction)
          end
          if MAKE_MATERIAL_TYPES[tname] then
            local okm, mat = pcall(function()
              return job.job_items[0].mat_type
            end)
            if okm and mat == -1 then
              local base = display_from_code(tname)
              local noun = base:match("%s(%S+)$") or base
              local itype_name = MAKE_MATERIAL_TYPES[tname]
              if type(itype_name) == 'string' then
                local okd, def = pcall(function()
                  return dfhack.items.getSubtypeDef(
                    df.item_type[itype_name], job.item_subtype)
                end)
                if okd and def ~= nil then
                  noun = tostring(def.name)
                end
              end
              return "make unknown material " .. noun
            end
          end
          return display_from_code(tname)
        end, nil),
        pos = dfh_arr({job.pos.x, job.pos.y, job.pos.z}),
        suspend = dfh_try(function() return job.flags.suspend end, nil),
        repeat_ = dfh_try(function() return job.flags.repeat_ end, nil),
        -- Bare-plain-jobs (2026-12-04): how many job_items the
        -- job carries (0 for a bare plain job). A plain job with
        -- no job_items runs its timer and vanishes producing
        -- nothing — the postcondition's task checks fail a queued
        -- job that carries 0 items instead of passing it as
        -- "queued", which is what masked the make_slab defect.
        -- Reaction jobs always carry their reagents' items.
        job_item_count = dfh_try(function()
          return #job.job_items
        end, nil),
        -- LP-26 Run B, 2026-12-02: the claiming worker's unit id
        -- (nil when no dwarf has taken the job). A job carries a
        -- UNIT_WORKER general_ref once a dwarf takes it — live:
        -- MakeCrafts/Fish/Drink/CustomReaction carried one while
        -- 219 of 220 GatherPlants jobs carried none. Without this
        -- field the harness could not tell "waiting for a hand"
        -- from "a dwarf is on it", so a 200-job pileup read as
        -- one stalled queue instead of 219 unclaimed jobs.
        worker = dfh_try(function()
          for _, ref in ipairs(job.general_refs) do
            if tostring(df.general_ref_type[ref:getType()])
                == 'UNIT_WORKER' then
              return ref.unit_id
            end
          end
          return nil
        end, nil),
      }
    end
    node = node.next
  end
  local counts = dfh_arr()
  for k, v in pairs(by_type) do counts[#counts+1] = {type = k, count = v} end
  table.sort(counts, function(a, b) return a.count > b.count end)
  local orders = dfh_arr()
  for _, o in ipairs(df.global.world.manager_orders) do
    local d = dfh_dump(o)
    d.job_type_name = dfh_try(function()
      return tostring(df.job_type[o.job_type])
    end, nil)
    orders[#orders+1] = d
  end
  result = {
    ok = true, section = 'jobs',
    jobs = {
      list = list,
      count = #list,
      counts_by_type = counts,
      manager_orders = orders,
      manager_order_count = #orders,
    },
  }
end)
if not ok then
  result = {ok = false, section = 'jobs', error = tostring(err)}
end
dfh_print(result)
