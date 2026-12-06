-- resolve_material.lua — (mat_type, mat_index) for one material token.
-- PARAMS: token (a stocks.lua by_material token, e.g.
-- "PLANT:GRASS_TAIL_PIG:THREAD"). Prints one JSON object.
-- Read-only (dfhack.matinfo.find); never calls dfhack.job.getName.
-- The garment jobs (make_shoes / make_shirt / make_trousers /
-- make_gloves / make_helm) must carry a SPECIFIC cloth material:
-- a CLOTH job_item with mat_type/mat_index -1 ("any material")
-- crashes the game — dfhack.job.getName segfaults on it
-- (proof/live-df-crash-cluster/PROOF.md section 4k) and the
-- game's own viewscreen segfaults on it shortly after unpausing
-- (section 4n). The queue path resolves the token to a real
-- (type, index) pair through this helper before calling act_job.
local ok, err = pcall(function()
  local token = PARAMS.token
  if type(token) ~= "string" or token == "" then
    result = {ok = false, error = "no material token given"}
    return
  end
  local found, mi = pcall(dfhack.matinfo.find, token)
  if not found or mi == nil then
    result = {ok = false, error = "unknown material token: " .. token}
    return
  end
  result = {ok = true, token = token,
    mat_type = mi.type, mat_index = mi.index}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
