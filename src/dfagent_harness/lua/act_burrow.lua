-- act_burrow.lua — create a burrow over one rect, optionally
-- assigning citizens to it.
-- Route (verified live 2026-12-04 on a scratch fort, region2
-- clean base): df.burrow:new(), id from ui.burrows.next_id
-- (incremented), UI-copied defaults fg_color=11, bg_color=3,
-- tile=43 ('+'), limit_workshops as given, insert into
-- ui.burrows.list; tiles via dfhack.burrows.setAssignedTile
-- (which maintains the burrow's block_x/y/z vectors AND the
-- map blocks' block_burrows entries); units via
-- dfhack.burrows.setAssignedUnit (which populates unit.burrows).
-- There is NO suspended state on df.burrow in 0.47.05 (verified:
-- the struct has exactly id/name/tile/fg/bg/block_x/y/z/units/
-- limit_workshops) — a burrow restricts its assigned citizens
-- from the moment they are assigned. A burrow with no citizens
-- assigned restricts nobody: assignment is the on/off switch,
-- alongside the civilian alert (act_alert.lua).
-- PARAMS: name (str), x0,y0,z0,x1,y1,z1 (ints, x0<=x1, y0<=y1),
-- limit_workshops (bool, default false), citizen_ids (list of
-- unit ids, default []), max_tiles (cap, default 10000).
-- Validation runs BEFORE anything is written: a bad rect, an
-- out-of-range z, a duplicate name, or a non-citizen id refuses
-- with kind=precondition and writes nothing.
-- Prints JSON.
local ok, err = pcall(function()
  local name = PARAMS.name
  if type(name) ~= "string" or name == "" then
    result = {ok = false, kind = "precondition",
              error = "name: want a non-empty string"}
    return
  end
  local x0, y0, z0 = PARAMS.x0, PARAMS.y0, PARAMS.z0
  local x1, y1, z1 = PARAMS.x1, PARAMS.y1, PARAMS.z1
  for _, v in ipairs({x0, y0, z0, x1, y1, z1}) do
    if type(v) ~= "number" or math.floor(v) ~= v then
      result = {ok = false, kind = "precondition",
                error = "rect: want 6 ints (x0,y0,z0,x1,y1,z1)"}
      return
    end
  end
  if x0 > x1 or y0 > y1 or z0 ~= z1 then
    result = {ok = false, kind = "precondition",
              error = "rect: want x0<=x1, y0<=y1, z0==z1 "
                .. "(one z-level per call)"}
    return
  end
  local z_count = df.global.world.map.z_count
  if z0 < 0 or z0 >= z_count then
    result = {ok = false, kind = "precondition",
              error = "rect: z0 out of range 0.." .. (z_count - 1)}
    return
  end
  local n_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
  local max_tiles = PARAMS.max_tiles or 10000
  if n_tiles > max_tiles then
    result = {ok = false, kind = "precondition",
              error = "rect: " .. n_tiles .. " tiles exceeds the "
                .. max_tiles .. "-tile cap (split the burrow)"}
    return
  end
  local ids = PARAMS.citizen_ids or {}
  if type(ids) ~= "table" then
    result = {ok = false, kind = "precondition",
              error = "citizen_ids: want a list of unit ids"}
    return
  end
  -- Validate the citizens BEFORE writing anything.
  local citizens = {}
  for i, uid in ipairs(ids) do
    if type(uid) ~= "number" or math.floor(uid) ~= uid then
      result = {ok = false, kind = "precondition",
                error = "citizen_ids[" .. i .. "]: want an int"}
      return
    end
    local u = df.unit.find(uid)
    if u == nil or not dfhack.units.isCitizen(u) then
      result = {ok = false, kind = "precondition",
                error = "citizen_ids: unit " .. uid
                  .. " is not a citizen of this fort"}
      return
    end
    citizens[#citizens + 1] = u
  end
  local ub = df.global.ui.burrows
  if dfhack.burrows.findByName(name) ~= nil then
    result = {ok = false, kind = "precondition",
              error = "a burrow named " .. name .. " already exists"}
    return
  end
  local b = df.burrow:new()
  b.id = ub.next_id
  ub.next_id = ub.next_id + 1
  b.name = name
  -- UI-copied defaults (read off a UI-created burrow live,
  -- 2026-12-04: fg 11, bg 3, tile 43 '+', limit_workshops 0).
  b.fg_color = 11
  b.bg_color = 3
  b.tile = 43
  b.limit_workshops = PARAMS.limit_workshops and 1 or 0
  ub.list:insert("#", b)
  local tiles = 0
  for x = x0, x1 do
    for y = y0, y1 do
      dfhack.burrows.setAssignedTile(b, {x = x, y = y, z = z0}, true)
      tiles = tiles + 1
    end
  end
  local assigned = dfh_arr()
  for _, u in ipairs(citizens) do
    dfhack.burrows.setAssignedUnit(b, u, true)
    assigned[#assigned + 1] = u.id
  end
  result = {ok = true, burrow_id = b.id, name = name,
            rect = dfh_arr({x0, y0, z0, x1, y1, z1}),
            tiles = tiles,
            units = assigned,
            limit_workshops = b.limit_workshops}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
