-- probe_world_state.lua: is a dwarf-mode world loaded, regardless of
-- the current GUI focus? (VG-50.)
--
-- The focus lies: a stray DFHack menu (dfhack/lua/hotkeys/menu, live
-- 2026-12-01) reads as "no fort loaded" while the world is loaded,
-- the game is in fortress mode and unpaused. The planner must not
-- skip ticks on a menu's word alone — it asks the world itself.
-- Two globals only, no world walk: dfhack.isWorldLoaded() plus the
-- gametype (the same df.game_type[df.global.gametype] expression
-- status.lua already reads for the observe clock). The 2026-11-26
-- map-load crashes came from full collects; this probe is
-- deliberately not one. Prints one JSON object.
local ok, err = pcall(function()
  result = {
    ok = true,
    world_loaded = dfhack.isWorldLoaded(),
    gametype = tostring(df.game_type[df.global.gametype]),
  }
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
