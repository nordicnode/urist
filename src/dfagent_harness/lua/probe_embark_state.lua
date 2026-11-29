-- probe_embark_state.lua: dump the full embark-screen state
-- (viewscreen_choose_start_sitest) so a refused 'e' can be diagnosed
-- from the screen's own fields instead of guessed at.
--
-- Field names are the DF 0.47.05 ones (DFHack 0.47.05-r8's
-- df-structures, commit afe7e90) — NOT the 50.x names: the warnings
-- are six separate bools (in_embark_*), the civilization is civ_idx
-- over available_civs, the vanilla finder lives under finder.*
-- Every field is read through pcall and a failed read is reported
-- in `missing` instead of killing the whole dump (the first version
-- died on zoomed_in, which does not exist in 0.47.05).
--
-- The fields that matter for the 'e' failure (2026-11-28, S2 gen1):
--   in_embark_*  — which warnings are set (aquifer, salt, large,
--     narrow, only_warning, civ_dying); a set warning is what the
--     screen shows before confirming.
--   civ_idx / available_civs_count / civs — no civilization selected
--     or no civilization at all (no civ to embark as); 'e' then has
--     nothing to do. civs carries each available civ's entity_raw
--     code (DWARF for a dwarven civ) so a non-dwarf selection shows.
--   finder_state — the vanilla finder is still active (Searching /
--     Suitable instead of None) and swallowing 'e'.
--   page — which tab the screen is on (0 Biome, 7 Find, ...); 'e'
--     may only embark from the Biome page.
--   embark_biome_rgn — "valid only after e pressed" per the struct
--     comment; still garbage after 'e' means 'e' was never
--     processed at all.
-- Prints one JSON object.
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  local s = tostring(vs)
  if not s:find("choose_start_sitest") then
    result = {ok = false, screen = s,
              error = "not on the embark screen (viewscreen_choose_start_sitest)"}
    return
  end
  local missing = {}
  local function safe(name, fn)
    local s_ok, v = pcall(fn)
    if s_ok and v ~= nil then return v end
    missing[#missing + 1] = name
    return nil
  end
  local function count(v)
    local c_ok, c = pcall(function() return #v end)
    if c_ok and c ~= nil then return c end
    return -1
  end
  local loc = safe("location", function() return vs.location end)
  local finder = safe("finder", function() return vs.finder end)
  local finder_state = nil
  if finder then
    finder_state = safe("finder.finder_state",
                        function() return finder.finder_state end)
  end
  local civs = {}
  local civs_ok, civs_v = pcall(function() return vs.available_civs end)
  if civs_ok and civs_v then
    for i = 0, #civs_v - 1 do
      local entry = {index = i, code = nil}
      pcall(function()
        local raw = civs_v[i].entity_raw
        if raw then entry.code = raw.code end
      end)
      civs[#civs + 1] = entry
    end
  end
  result = {
    ok = true,
    screen = "viewscreen_choose_start_sitest",
    page = safe("page", function() return vs.page end),
    biome_idx = safe("biome_idx", function() return vs.biome_idx end),
    biome_highlighted = safe("biome_highlighted",
                             function() return vs.biome_highlighted end),
    in_embark_aquifer = safe("in_embark_aquifer",
                             function() return vs.in_embark_aquifer end),
    in_embark_salt = safe("in_embark_salt",
                          function() return vs.in_embark_salt end),
    in_embark_large = safe("in_embark_large",
                           function() return vs.in_embark_large end),
    in_embark_narrow = safe("in_embark_narrow",
                            function() return vs.in_embark_narrow end),
    in_embark_only_warning = safe("in_embark_only_warning",
                                  function()
                                    return vs.in_embark_only_warning
                                  end),
    in_embark_civ_dying = safe("in_embark_civ_dying",
                               function() return vs.in_embark_civ_dying end),
    civ_idx = safe("civ_idx", function() return vs.civ_idx end),
    available_civs_count = safe("available_civs",
                                function()
                                  return count(vs.available_civs)
                                end),
    civs = civs,
    highlighted_sites_count = safe("highlighted_sites",
                                   function()
                                     return count(vs.highlighted_sites)
                                   end),
    local_sites_count = safe("local_sites",
                             function() return count(vs.local_sites) end),
    finder_state = finder_state,
    finder_search = finder and {
      x = safe("finder.search_x",
               function() return finder.search_x end),
      y = safe("finder.search_y",
               function() return finder.search_y end),
    } or nil,
    reclaim_idx = safe("reclaim_idx",
                       function() return vs.reclaim_idx end),
    site_info_count = safe("site_info",
                           function() return count(vs.site_info) end),
    cursor = loc and {x = loc.region_pos.x, y = loc.region_pos.y} or nil,
    embark_biome_rgn = loc and {
      x = loc.embark_biome_rgn.x, y = loc.embark_biome_rgn.y} or nil,
    rect_min = loc and {x = loc.embark_pos_min.x,
                        y = loc.embark_pos_min.y} or nil,
    rect_max = loc and {x = loc.embark_pos_max.x,
                        y = loc.embark_pos_max.y} or nil,
    missing = missing,
  }
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
