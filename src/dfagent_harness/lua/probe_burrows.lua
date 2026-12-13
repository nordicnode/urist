-- probe_burrows.lua — observe reader: burrows + civilian alerts.
-- Prints JSON {ok, section, burrows={burrows=[...], alerts=[...],
-- civ_alert_idx, next_burrow_id, next_alert_id, create_probe}}.
-- The nested "burrows" value is the :func:`parse_burrow_dump`
-- input shape, and observe.collect exposes it as state["burrows"].
-- Every step is pcall-guarded; a failed read reports ok=false,
-- never a partial list presented as complete.
-- Route facts (verified live 2026-12-04, scratch fort): burrows
-- live in df.global.ui.burrows.list (df.global.world.burrows
-- does NOT exist); df.burrow fields are id/name/tile/fg_color/
-- bg_color/block_x/block_y/block_z/units/limit_workshops — no
-- suspend flag; alerts live in df.global.ui.alerts.list with
-- civ_alert_idx the INDEX of the active one (0 = "Inactive");
-- a fresh fort already has "Inactive" (id 0) and
-- "Active/Training" (id 1).
local out = {ok = true, section = 'burrows',
               burrows = {civ_alert_idx = nil,
                          next_burrow_id = nil,
                          next_alert_id = nil,
                          create_probe = {}}}
-- Lists must be dfh_arr() (json.lua: anything else encodes as
-- a JSON object with "1"/"2" keys, not an array).
out.burrows.burrows = dfh_arr()
out.burrows.alerts = dfh_arr()
local ok, err = pcall(function()
  local ub = df.global.ui.burrows
  local al = df.global.ui.alerts
  out.burrows.next_burrow_id = ub.next_id
  out.burrows.next_alert_id = al.next_id
  out.burrows.civ_alert_idx = al.civ_alert_idx
  for i = 0, #ub.list - 1 do
    local b = ub.list[i]
    local tiles = 0
    -- Bounding box of assigned tiles (shelter-sealing audit):
    -- tile count alone cannot tell a surface Shelter burrow
    -- from the underground room burrow, and the planner read
    -- any Shelter burrow as "shelter complete".
    local bx0, by0, bz0, bx1, by1, bz1
    local ok2 = pcall(function()
      for _, blk in ipairs(dfhack.burrows.listBlocks(b)) do
        for x = 0, 15 do for y = 0, 15 do
          if dfhack.burrows.isAssignedBlockTile(b, blk, x, y) then
            tiles = tiles + 1
            local wx, wy, wz = blk.map_pos.x + x,
              blk.map_pos.y + y, blk.map_pos.z
            if bx0 == nil or wx < bx0 then bx0 = wx end
            if by0 == nil or wy < by0 then by0 = wy end
            if bz0 == nil or wz < bz0 then bz0 = wz end
            if bx1 == nil or wx > bx1 then bx1 = wx end
            if by1 == nil or wy > by1 then by1 = wy end
            if bz1 == nil or wz > bz1 then bz1 = wz end
          end
        end end
      end
    end)
    local units = dfh_arr()
    pcall(function()
      for j = 0, #b.units - 1 do units[#units + 1] = b.units[j] end
    end)
    out.burrows.burrows[#out.burrows.burrows + 1] = {
      id = b.id, name = tostring(b.name),
      fg_color = b.fg_color, bg_color = b.bg_color,
      tile = b.tile, limit_workshops = b.limit_workshops,
      tiles = (ok2 and tiles or nil), units = units,
      bbox = (ok2 and bx0 ~= nil)
        and dfh_arr({bx0, by0, bz0, bx1, by1, bz1}) or nil,
    }
  end
  for i = 0, #al.list - 1 do
    local a = al.list[i]
    local bids = dfh_arr()
    pcall(function()
      for j = 0, #a.burrows - 1 do bids[#bids + 1] = a.burrows[j] end
    end)
    out.burrows.alerts[#out.burrows.alerts + 1] = {
      id = a.id, name = tostring(a.name), burrows = bids,
    }
  end
  -- Create-route probe: does df.burrow:new() exist? Do not insert.
  local ctor = pcall(function()
    local probe = df.burrow:new()
    out.burrows.create_probe.constructor_exists = true
    out.burrows.create_probe.has_name_field = (probe.name ~= nil)
  end)
  if not ctor then
    out.burrows.create_probe.constructor_exists = false
  end
end)
if not ok then
  out = {ok = false, section = 'burrows', error = tostring(err)}
end
dfh_print(out)
