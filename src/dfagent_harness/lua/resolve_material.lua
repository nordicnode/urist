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
  local mat_type, mat_index = mi.type, mi.index
  if mat_index == -1 then
    -- Builtin materials resolve with index -1 (ASH 9/-1,
    -- POTASH 8/-1, LYE 11/-1 live 2026-12-13), but the
    -- ITEM's material index is not always -1: a lye stack
    -- carries 11/0, and a job_item stamped 11/-1 cancelled
    -- "Needs lye" with 3 lye in a barrel (R2-21 remainder3
    -- live). Ground the pair in a real IN_PLAY item whose
    -- token matches; no such item keeps the -1 (the ash
    -- bar matched 9/-1 live, so -1 is not wrong in
    -- general — it is only wrong where the item differs).
    for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
      local tok = dfh_try(function()
        local d = dfhack.matinfo.decode(
          it:getMaterial(), it:getMaterialIndex())
        if d == nil then return nil end
        return dfhack.matinfo.getToken(d)
      end, nil)
      if tok == token then
        mat_type = it:getMaterial()
        mat_index = it:getMaterialIndex()
        break
      end
    end
  end
  result = {ok = true, token = token,
    mat_type = mat_type, mat_index = mat_index}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
