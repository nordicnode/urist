-- embark_confirm.lua: embark from the site-selection screen by feeding
-- the SETUP_EMBARK interface key straight to the viewscreen, through
-- DFHack's gui.simulateInput — no X11 key, no xdotool, no SDL. The 'e'
-- key is bound to SETUP_EMBARK in data/init/interface.txt.
--
-- Proven need: on an sdl12-compat/SDL2 desktop the xdotool 'e' is
-- silently swallowed (overlay closed, rect correct, screen correct,
-- three delivery routes tried) while the same key works under real
-- SDL 1.2. Feeding the interface key bypasses the whole input path.
--
-- simulateInput lives in DFHack's gui.lua module (it is not a
-- preloaded global in the RPC Lua context), so require it first.
--
-- Refuses (ok=false) unless the top screen is the embark screen.
local result = {ok = true}
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  local s = tostring(vs)
  if not s:find("choose_start_sitest") then
    result = {ok = false, screen = s,
              error = "not on the embark screen (viewscreen_choose_start_sitest)"}
    return
  end
  local gui = require('gui')
  gui.simulateInput(vs, "SETUP_EMBARK")
  result.fed = "SETUP_EMBARK"
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
