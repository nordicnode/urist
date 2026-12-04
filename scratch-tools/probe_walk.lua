-- probe_walk.lua — canWalkBetween from a point to given points.
-- PARAMS: from {x,y,z}, points [[x,y,z],...]. Read-only.
local ok, err = pcall(function()
  local out = dfh_arr()
  for _, p in ipairs(PARAMS.points) do
    local w = dfh_try(function()
      return dfhack.maps.canWalkBetween(
        {x = PARAMS.from[1], y = PARAMS.from[2], z = PARAMS.from[3]},
        {x = p[1], y = p[2], z = p[3]}) end, nil)
    out[#out+1] = w
  end
  result = {ok = true, probe = 'walk', walk = out}
end)
if not ok then result = {ok = false, probe = 'walk', error = tostring(err)} end
dfh_print(result)
