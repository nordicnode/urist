-- probe_noble_screen.lua — read the nobles screen's rows and cursor
-- (read-only). Returns the rows in display order — {row, code,
-- position_id, assignment_id, precedence} — plus the cursor of the
-- active list whose num_entries matches the row count. Refuses
-- (ok=false) unless the game is on the nobles list screen.
--
-- The row order is NOT fixed: it follows position precedence, and
-- the expedition leader becomes the mayor at population 50 (the
-- sheriff becomes captain of the guard), so the screen gains a
-- row and the manager moves from row 4 to row 5. Grounded live
-- 2026-12-06: the pre-mayor fort lists EXPEDITION_LEADER,
-- MILITIA_COMMANDER, SHERIFF, HAMMERER, MANAGER,
-- CHIEF_MEDICAL_DWARF, BROKER, BOOKKEEPER; S2 (61 citizens)
-- lists MAYOR, CAPTAIN_OF_THE_GUARD, DUNGEON_MASTER,
-- MILITIA_COMMANDER, HAMMERER, MANAGER, CHIEF_MEDICAL_DWARF,
-- BROKER, BOOKKEEPER. The old hardcoded order sent 4 Downs to
-- the hammerer row on S2 and appointed Kib Rakustzim hammerer
-- twice (decisions 2999/3046) while the manager read-back stayed
-- []. Callers navigate closed-loop off this probe instead.
--
-- Note: ipairs over a DF vector is 0-based, so the rows are
-- counted by hand (row = n) and built with table.insert, not by
-- trusting the loop index. The viewscreen comes from
-- dfhack.gui.getCurViewscreen() — df.global.ui.main has no
-- viewscreen field in r8.
-- Prints one JSON object.
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  if vs == nil or vs._type ~= df.viewscreen_layer_noblelistst then
    error('not on the nobles screen')
  end
  local rows = {}
  local n = 0
  for _, inf in ipairs(vs.info) do
    local a = vs.assignments[n]
    local pos = inf.position
    local entry = {row = n, code = pos.code,
      position_id = (a ~= nil) and a.position_id or -1,
      assignment_id = (a ~= nil) and a.id or -1,
      precedence = pos.precedence}
    table.insert(rows, entry)
    n = n + 1
  end
  local cursor = nil
  for _, layer in ipairs(vs.layer_objects) do
    if layer._type == df.layer_object_listst and layer.active
      and layer.num_entries == n then
      cursor = layer.cursor
    end
  end
  if cursor == nil then
    error('no active nobles list found')
  end
  result = {ok = true, focus = 'layer_noblelist/List',
    rows = rows, cursor = cursor}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
