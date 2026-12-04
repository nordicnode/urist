-- probe_material.lua — count items of a type, split by accessibility.
-- An item counts as accessible when it is not inside a building (e.g. the
-- embark wagon: its contents cannot be used by jobs until it is
-- deconstructed) and not already reserved by a job.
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
-- PARAMS: item_type (df.item_type name, e.g. 'WOOD').
-- Prints one JSON object.
local ok, err = pcall(function()
  local itype = df.item_type[PARAMS.item_type]
  if itype == nil then error('unknown item type: ' .. tostring(PARAMS.item_type)) end
  local total, accessible = 0, 0
  local counts = {}
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if it:getType() == itype then
      total = total + 1
      if not it.flags.in_building and not it.flags.in_job then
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
