-- probe_justice_screen.lua — read the status/justice screen
-- state (read-only) for ui.activate_justice / ui.interrogate.
--
-- Grounded live 2026-12-14 (proof/r2-16-remainder4): opening
-- the z status screen with a sheriff seated flips
-- df.global.ui.justice_active false->true in the same paused
-- tick; with no officer it stays false; the nobles-screen
-- appointment alone does not flip it. The status screen is
-- viewscreen_overallstatusst (parent of the DFHack overlay
-- viewscreen) with page_cursor indexing visible_pages
-- {0 Animals, 1 Kitchen, 2 Stone, 3 Stocks, 7 Justice} on the
-- clean fort — Justice is page value 7, found by value, never
-- by a hardcoded cursor count (visible pages vary by fort).
-- The justice screen is viewscreen_justicest: cases (open,
-- crime*), convictions, convicts, cur_column (0 main,
-- 3 interrogate list after 'i'), cursor_right (choice index),
-- interrogate_choices (unit*, criminal first), jails_present /
-- jails_needed (screen-computed restraint count vs request).
-- Prints one JSON object.
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  local out = {ok = true,
    focus = dfhack.gui.getCurFocus(),
    justice_active = df.global.ui.justice_active}
  local status = nil
  local cur = vs
  for _ = 1, 4 do
    if cur == nil then break end
    if cur._type == df.viewscreen_overallstatusst then
      status = cur
      break
    end
    cur = cur.parent
  end
  if status ~= nil then
    out.page_cursor = status.page_cursor
    local pages = dfh_arr()
    for _, page in ipairs(status.visible_pages) do
      table.insert(pages, page)
    end
    out.visible_pages = pages
  end
  if vs ~= nil and vs._type == df.viewscreen_justicest then
    out.on_justice = true
    out.cur_column = vs.cur_column
    out.cursor_right = vs.cursor_right
    out.jails_present = vs.jails_present
    out.jails_needed = vs.jails_needed
    local cases = dfh_arr()
    for _, crime in ipairs(vs.cases) do
      table.insert(cases, {id = crime.id, mode = crime.mode,
        criminal = crime.criminal})
    end
    out.cases = cases
    local choices = dfh_arr()
    for _, unit in ipairs(vs.interrogate_choices) do
      table.insert(choices, unit.id)
    end
    out.interrogate_choices = choices
  else
    out.on_justice = false
  end
  result = out
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
