-- probe_material.lua — count items of a type, split by accessibility.
-- An item counts as accessible when it is not inside a building (e.g. the
-- embark wagon: its contents cannot be used by jobs until it is
-- deconstructed), not already reserved by a job, and not forbidden
-- (live 2026-12-12, wells proof: both loose chains forbidden, this
-- probe still read accessible=2 and build_well placed a well whose
-- ConstructBuilding job could never fetch a chain). A BUCKET counts
-- only when EMPTY (no contained items): a lye/milk bucket is not a
-- well component (wiki Well) and stocks.lua already reads
-- bucket_units that way — the action check and the planner count
-- must agree (same live run: lye bucket read accessible=1 here
-- while bucket_units read 0).
-- Also returns a material (mat_type/mat_index) so build_workshop
-- can pass an EXPLICIT material filter to constructBuilding:
-- without one, the game sometimes creates the building with mat
-- NONE (seen live 2026-11-26: carpenter #22, stage 0 forever,
-- job waiting on an item that does not exist).
-- The material is the MOST NUMEROUS accessible one, not the
-- first hit: the first hit is IN_PLAY iteration order, which
-- changes as items move, and it can land on a scarce material
-- whose last items another job snatches before the dwarf
-- fetches — live 2026-12-04 the planner's loom builds kept
-- cancelling with "Needs ashen item" (ash: 2 logs on the fort)
-- while 53 pecan logs sat in the stockpile. A workshop does
-- not care which wood it is built from; the pick only needs to
-- exist accessibly, in numbers no concurrent job can drain.
-- PARAMS: item_type (df.item_type name, e.g. 'WOOD'),
-- subtype_name (optional itemdef def name, e.g. 'corkscrew'
-- for TRAPCOMP — R2-12 pumps: only the enormous corkscrew
-- subtype builds a pump; counting every trap component
-- would place an unbuildable pump, the forbidden-chain
-- shape. The def name is resolved live, never an index).
-- Prints one JSON object.
local ok, err = pcall(function()
  local itype = df.item_type[PARAMS.item_type]
  if itype == nil then error('unknown item type: ' .. tostring(PARAMS.item_type)) end
  local want_subtype = nil
  if PARAMS.subtype_name ~= nil then
    local n = dfhack.items.getSubtypeCount(itype)
    for i = 0, n - 1 do
      local def = dfhack.items.getSubtypeDef(itype, i)
      if def ~= nil and def.name == PARAMS.subtype_name then
        want_subtype = i
        break
      end
    end
    if want_subtype == nil then
      error('no ' .. PARAMS.item_type .. ' subtype named '
        .. tostring(PARAMS.subtype_name))
    end
  end
  local total, accessible = 0, 0
  local counts = {}
  local function usable(it)
    if it.flags.in_building or it.flags.in_job
      or it.flags.forbid then
      return false
    end
    if itype == df.item_type.BUCKET then
      local cok, cont = pcall(
        dfhack.items.getContainedItems, it)
      if not cok or cont == nil or #cont > 0 then
        return false
      end
    end
    return true
  end
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if it:getType() == itype
      and (want_subtype == nil
           or it:getSubtype() == want_subtype) then
      total = total + 1
      if usable(it) then
        accessible = accessible + 1
        local key = tostring(it:getMaterial()) .. ':'
            .. tostring(it:getMaterialIndex())
        counts[key] = (counts[key] or 0) + 1
      end
    end
  end
  local mat_type, mat_index = nil, nil
  local best = 0
  for key, n in pairs(counts) do
    if n > best then
      best = n
      local mt, mi = key:match('^(-?%d+):(-?%d+)$')
      mat_type = tonumber(mt)
      mat_index = tonumber(mi)
    end
  end
  result = {ok = true, probe = 'material', item_type = PARAMS.item_type,
    total = total, accessible = accessible,
    mat_type = mat_type, mat_index = mat_index}
end)
if not ok then
  result = {ok = false, probe = 'material', error = tostring(err)}
end
dfh_print(result)
