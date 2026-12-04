-- read_popups.lua — read the in-dwarfmode announcement BOX queue
-- (df.global.world.status.popups) BEFORE it is dismissed.
--
-- The BOX popup is the third modal shape (see announcement_popup.py):
-- an announcement whose announcements.txt entry carries BOX
-- (MADE_ARTIFACT and kin) is shown in a box over dwarfmode with
-- "Press Enter to close window". Unlike the LP-17 force-pause popup
-- it does NOT refuse SetPauseState(False) and the focus stays
-- dwarfmode/Default, so neither the dialog gate nor the LP-17
-- stuck-unpause counter can see it — the game runs on behind the
-- box for hours while the daemon ticks happily underneath (live
-- 2026-12-04, S2: Kib Rakustzim's artifact box sat up ~2 h while
-- decisions kept landing). The popups vector IS the box: one entry
-- per queued box, in display order, and it drains Enter by Enter
-- (proven on scratch 2026-12-04: 1 popup -> 1 Enter -> 0 popups).
-- This helper is the read half: the caller (resolve_box_popup)
-- records the text first and only then sends Enter.
--
-- Fields (all read defensively — a missing status, a missing
-- vector, or a popup without a field returns ok=false + reason
-- instead of raising):
--   popups: [{text, color, bright}] in display order. text is the
--     FULL announcement text in one entry (the reports list splits
--     the same announcement into line fragments, so the popups
--     vector is the capture source for the box, not reports).
--     color/bright are the display color; a missing or malformed
--     one reads as absent (nil), never a raise.
--   count: number of queued boxes.
local result = {ok = true}
local ok, err = pcall(function()
  local st = df.global.world.status
  if st == nil then
    result = {ok = false, reason = "no world status"}
    return
  end
  local pops = dfh_try(function()
    return df.global.world.status.popups
  end, nil)
  if pops == nil then
    result = {ok = false, reason = "no popups vector"}
    return
  end
  local out = dfh_arr()
  for _, p in ipairs(pops) do
    local e = {}
    e.text = dfh_try(function() return dfhack.df2utf(p.text) end, nil)
    if e.text == nil then
      e.text = dfh_try(function() return tostring(p.text) end, nil)
    end
    e.color = dfh_try(function() return p.color end, nil)
    e.bright = dfh_try(function() return p.bright end, nil)
    out[#out + 1] = e
  end
  result.popups = out
  result.count = #out
end)
if not ok then
  result = {ok = false,
            reason = "popups read failed: " .. tostring(err)}
end
dfh_print(result)
