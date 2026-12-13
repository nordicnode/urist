-- probe_plants.lua — read-back for designate_chop / designate_gather:
-- for every tree/shrub in a rect, report whether its designation tile is
-- marked (dig=Default). PARAMS: x0,y0,z0,x1,y1,z1, kind ('tree'|'shrub').
-- Classification is by structure, not by the is_shrub flag alone:
-- a tree has tree_info set, a shrub has is_shrub set, and a *sapling*
-- has neither (is_shrub=false, tree_info=nil) — saplings are not
-- choppable and are excluded from both kinds. (Counting saplings as
-- trees set a dig designation on a floor tile, which the game read as
-- a Dig job — found live 2026-11-25.)
-- The des_tile() function below is duplicated in act_plants.lua; keep the
-- two in sync. Prints one JSON object.
local function des_tile(p)
  if p.tree_info == nil then return p.pos.x, p.pos.y, p.pos.z end
  local dx, dy = p.tree_info.dim_x, p.tree_info.dim_y
  local best_x, best_y = nil, nil
  for x = p.pos.x - math.floor(dx / 2), p.pos.x + math.floor(dx / 2) do
    for y = p.pos.y - math.floor(dy / 2), p.pos.y + math.floor(dy / 2) do
      local b = dfhack.maps.getTileBlock(x, y, p.pos.z)
      -- Unallocated block: no trunk tile here.
      if b then
        local tt = b.tiletype[x % 16][y % 16]
        if df.tiletype.attrs[tt].material == df.tiletype_material.TREE then
          if best_x == nil or x > best_x or (x == best_x and y > best_y) then
            best_x, best_y = x, y
          end
        end
      end
    end
  end
  if best_x == nil then return p.pos.x, p.pos.y, p.pos.z end
  return best_x, best_y, p.pos.z
end

local ok, err = pcall(function()
  local plants = dfh_arr()
  local marked = 0
  -- Species classification cache (gather-box-cost, 2026-12-12):
  -- the raw lookup + material scan per plant cost 0.78 CPU-s on
  -- a 3,449-shrub field; per material it is 0.05. Same values,
  -- computed once per species per probe.
  local class_cache = {}
  for _, p in ipairs(df.global.world.plants.all) do
    local is_match = false
    if p.pos.z == PARAMS.z0
      and p.pos.x >= PARAMS.x0 and p.pos.x <= PARAMS.x1
      and p.pos.y >= PARAMS.y0 and p.pos.y <= PARAMS.y1 then
      if PARAMS.kind == 'tree' then
        is_match = p.tree_info ~= nil
      elseif PARAMS.kind == 'shrub' then
        is_match = p.flags.is_shrub
      end
    end
    if is_match then
      local dx, dy, dz = des_tile(p)
      local b = dfhack.maps.getTileBlock(dx, dy, dz)
      -- Unallocated designation tile: no designation to read.
      local is_marked = b ~= nil and b.designation[dx % 16][dy % 16].dig
        == df.tile_dig_designation.Default
      if is_marked then marked = marked + 1 end
      -- LP-3/LP-4, 2026-11-29: the gather-box derivation needs to
      -- know which shrubs are brewable (the fort's drink comes from
      -- them) and which species each is, so it can pick the richest
      -- UNMARKED brewable cluster instead of the first shrub in
      -- probe order. The raw lookup is pcall-guarded: a plant whose
      -- raw cannot be read reports no species and brewable=false
      -- (fail closed — unknown is never counted as brewable).
      local cls = class_cache[p.material]
      if cls == nil then
        local raw = nil
        local ok_raw, raw_or_err = pcall(function()
          return df.global.world.raws.plants.all[p.material]
        end)
        if ok_raw then raw = raw_or_err end
        -- Edible (food-chain, 2026-12-12): the STRUCTURAL
        -- material's EDIBLE_RAW flag — a gathered stack of this
        -- species can be eaten raw / cooked. Brewable is NOT
        -- edible: RYE, QUINOA, the millets, GRAPE and RASPBERRY
        -- are brewable with inedible structural material, while
        -- CABBAGE and LEEK are edible but not brewable
        -- (live-probed on Zokunthob scratch: 315 cabbage + 328
        -- leek shrubs the brewable-only gather derivation never
        -- targeted while the fort starved at edible 0). Unknown
        -- raw reads not edible (fail closed, same as brewable).
        local edible = false
        if raw ~= nil and raw.material ~= nil then
          for _, m in ipairs(raw.material) do
            if m.id == 'STRUCTURAL' and m.flags ~= nil
                and m.flags.EDIBLE_RAW == true then
              edible = true
              break
            end
          end
        end
        cls = {species = raw and raw.id or nil,
          brewable = raw ~= nil and raw.flags ~= nil
            and raw.flags.DRINK == true,
          edible = edible}
        class_cache[p.material] = cls
      end
      local species = cls.species
      local brewable = cls.brewable
      local edible = cls.edible
      -- Sterile-shrub gather, 2026-12-05: a DEAD shrub (tiletype
      -- ShrubDead, special=DEAD) can be designated but the game
      -- never creates a GatherPlants job for it — there is nothing
      -- to gather from a dead plant (scratch-proved on S2 backup
      -- gen2-region7-00332-0-00336-09-04: 665/665 dead shrubs
      -- never jobbed, 0/1387 fertile shrubs dead, all 104 stale
      -- live-fort marks dead). The designation tile is read here
      -- already, so the dead flag costs nothing: the action
      -- fail-fasts an all-dead box and the gather-box derivation
      -- skips dead shrubs. An unallocated tile reads as not dead
      -- (fail open — unknown is never counted as dead, the same
      -- way unknown is never counted as brewable above). Read by
      -- special, not shape: a tree's own tile reads shape WALL,
      -- not TREE, so shape can never classify a tile.
      local dead = false
      if b ~= nil then
        local tt = b.tiletype[dx % 16][dy % 16]
        dead = df.tiletype.attrs[tt].special
          == df.tiletype_special.DEAD
      end
      plants[#plants+1] = {
        pos = dfh_arr({p.pos.x, p.pos.y, p.pos.z}),
        des = dfh_arr({dx, dy, dz}),
        marked = is_marked,
        species = species,
        brewable = brewable,
        edible = edible,
        dead = dead,
      }
    end
  end
  result = {ok = true, probe = 'plants', kind = PARAMS.kind,
    total = #plants, marked = marked, plants = plants}
end)
if not ok then
  result = {ok = false, probe = 'plants', error = tostring(err)}
end
dfh_print(result)
