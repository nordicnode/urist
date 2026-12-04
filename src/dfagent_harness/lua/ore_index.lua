-- ore_index.lua — resolve an inorganic material token (e.g.
-- 'NATIVE_GOLD') to its index in raws.inorganics, the mat_index a
-- material-specific manager order needs (act_order.lua).
-- PARAMS: token (string).
-- The scan is 0-based on purpose: dfhack vectors are 0-based, and
-- ipairs starts at 1 — an ipairs scan of raws.inorganics returns
-- every index one too low (live 2026-12-04: NATIVE_GOLD read as 188,
-- which is GARNIERITE; the gold boulder's own mat_index is 189).
-- Prints one JSON object: {ok, index} or {ok=false, error}.
local ok, err = pcall(function()
  local token = PARAMS.token
  if token == nil or token == '' then
    error('token must be a non-empty string')
  end
  local raws = df.global.world.raws.inorganics
  for i = 0, #raws - 1 do
    if raws[i].id == token then
      dfh_print({ok = true, token = token, index = i})
      return
    end
  end
  dfh_print({ok = false, token = token,
             error = 'no inorganic material ' .. tostring(token)})
end)
if not ok then
  dfh_print({ok = false, token = PARAMS.token, error = tostring(err)})
end
