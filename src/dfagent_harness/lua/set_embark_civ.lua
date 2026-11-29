-- set_embark_civ.lua: select a civilization on the embark screen
-- by writing viewscreen_choose_start_sitest.civ_idx directly
-- (PARAMS.index, an index into available_civs).
--
-- The player changes civ on the Civilization tab; this is the same
-- selection made programmatically, for the probe that tests whether
-- 'e' fails only under the default civ (civ_idx 1 of 2 in S2 gen1).
-- Refuses unless the top screen is the embark screen and the index
-- is in range.
local result = {ok = true}
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  local s = tostring(vs)
  if not s:find("choose_start_sitest") then
    result = {ok = false, screen = s,
              error = "not on the embark screen (viewscreen_choose_start_sitest)"}
    return
  end
  local idx = PARAMS.index
  if type(idx) ~= "number" or idx < 0 or idx >= #vs.available_civs then
    result = {ok = false, error = "civ index out of range: "
              .. tostring(idx) .. " of " .. tostring(#vs.available_civs)}
    return
  end
  vs.civ_idx = idx
  result.civ_idx = vs.civ_idx
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
