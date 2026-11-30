-- read_textviewer.lua — read a viewscreen_textviewerst BEFORE it
-- is dismissed (VG-14, LP-23 / LP-17). The LP-17 dialog advance
-- used to dismiss the fall textviewer without recording its text,
-- so the evidence that would have settled the killing blow was
-- thrown away on every fall. This helper is the read half: the
-- caller (dialogs.dismiss_current) runs it first, journals the
-- result, and only then dismisses.
--
-- Fields (all read defensively — a non-textviewer screen, or a
-- textviewer variant without a field, returns ok=false + reason
-- instead of raising):
--   title: vs.title ("  Withered  " on the fall screen;
--     coordinator probe, 2026-11-30)
--   page_filename: vs.page_filename ("data/announcement/end3" on
--     the fall screen; same probe)
--   text: the displayed page text, joined from vs.src_text
--     entries' .value fields (DFHack's own markdown.lua reads
--     the same fields), df2utf-decoded
--   static_page: true when page_filename is a data/announcement
--     stock file
-- LP-23 CORRECTION, do not lose it: the fall page is a STATIC
-- generic extinction page, NOT a personalized epitaph — its text
-- cannot name the cause of death. The capture records the page
-- filename + title + the (static) page text, and must never be
-- read as naming a cause. The killing blow (thirst/starvation
-- vs ghost-battering wounds) stays open; the deliberate replay
-- experiment is a separate coordinator call.
local result = {ok = true}
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  if vs == nil then
    result = {ok = false, reason = "no current viewscreen"}
    return
  end
  local stype = tostring(vs)
  if not string.find(stype, "viewscreen_textviewerst") then
    result = {ok = false,
              reason = "current screen is not a textviewer: " .. stype}
    return
  end
  result.screen = stype
  result.focus = dfh_try(
    function() return dfhack.gui.getFocusString(vs) end, nil)
  result.title = dfh_try(
    function() return dfhack.df2utf(vs.title) end, nil)
  result.page_filename = dfh_try(
    function() return vs.page_filename end, nil)
  local lines = dfh_arr()
  local src = dfh_try(function() return vs.src_text end, nil)
  if src ~= nil then
    for _, entry in ipairs(src) do
      local v = dfh_try(function() return entry.value end, nil)
      if v ~= nil then
        lines[#lines+1] = dfh_try(
          function() return dfhack.df2utf(v) end, v)
      end
    end
  end
  result.text = table.concat(lines, "\n")
  result.line_count = #lines
  local fn = result.page_filename
  result.static_page = fn ~= nil
    and string.sub(fn, 1, 18) == "data/announcement/"
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
