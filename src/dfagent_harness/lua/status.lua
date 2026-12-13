-- status.lua — game clock, mode, pause, focus, population headline.
-- Prints one JSON object: {"ok": true, "section": "status", ...}
local ok, err = pcall(function()
  local year_tick = df.global.cur_year_tick
  local month = math.floor(year_tick / 33600) + 1
  local day = math.floor((year_tick % 33600) / 1200) + 1
  local season_idx = df.global.cur_season
  local citizens, jobless, animals, threats = 0, 0, 0, 0
  local ghosts = 0
  local dead = 0
  local total = #df.global.world.units.active
  for _, u in ipairs(df.global.world.units.active) do
    -- LP-21: isCitizen(u, true) counts insane citizens (DFHack
    -- 0.47.05-r8: the second parameter drops only the sanity
    -- check). The bare call reported population 0 while the sole
    -- citizen lived, insane — and the snapshot's population
    -- fallback reads this count. VG-14 (LP-23): the true flag
    -- ALSO counts ghosts (the 07-03 fort's "21 citizens" were
    -- 19 ghosts + 1 living insane dwarf + 1 ghost baby), so
    -- ghosts are counted separately with isGhost and never in
    -- ``citizens``: this population is the LIVING count.
    -- VG-15: the true flag ALSO counts killed units that have
    -- not risen as ghosts (live 04-22 probe: 12 of the 21
    -- isCitizen-passing units were killed, ghost=false,
    -- dead=true), so they are counted separately with isDead
    -- (isKilled-or-isGhost) and never in ``citizens`` either.
    -- The jobless count sits inside the citizen branch, so the
    -- isDead exclusion fixes its inflation automatically.
    if dfhack.units.isGhost(u) then
      ghosts = ghosts + 1
    elseif dfhack.units.isDead(u)
        and dfhack.units.isCitizen(u, true) then
      dead = dead + 1
    elseif dfhack.units.isCitizen(u, true)
        and not dfhack.units.isDead(u) then
      citizens = citizens + 1
      if u.job.current_job == nil then jobless = jobless + 1 end
    elseif dfhack.units.isAnimal(u) then
      animals = animals + 1
    end
    if not dfhack.units.isDead(u)
      and (dfhack.units.isOpposedToLife(u)
        or dfh_try(function()
          return u.flags1.active_invader end, false)) then
      threats = threats + 1
    end
  end
  local fort_name = dfh_try(function()
    -- The player's fort is the unique site with type 0 in world_data.
    for _, s in ipairs(df.global.world.world_data.sites) do
      if s.type == 0 then
        return dfhack.TranslateName(s.name)
      end
    end
    return nil
  end, nil)
  local save_dir = dfh_try(function()
    return df.global.world.cur_savegame.save_dir
  end, nil)
  result = {
    ok = true, section = 'status',
    status = {
    year = df.global.cur_year,
    year_tick = year_tick,
    season = tostring(df.season[season_idx]),
    season_index = season_idx,
    season_tick = df.global.cur_season_tick,
    month = month, day = day,
    date = string.format('%d-%02d-%02d', df.global.cur_year, month, day),
    paused = df.global.pause_state,
    gametype = tostring(df.game_type[df.global.gametype]),
    focus = dfhack.gui.getCurFocus(true),
    fort_name = fort_name,
    save_dir = save_dir,
    population = {
      citizens = citizens,
      ghosts = ghosts,
      dead = dead,
      jobless = jobless,
      animals = animals,
      total_active_units = total,
      threats = threats,
    },
    },
  }
end)
if not ok then
  result = {ok = false, section = 'status', error = tostring(err)}
end
dfh_print(result)
