-- probe_irrigation.lua — the irrigation facts for one floor rect
-- (R2-21 irrigation remainder).
-- PARAMS: x,y,z,width,height (the target floor rect).
-- Per tile: shape/material/light, water depth (designation
-- flow_size, 0..7), liquid_type (false=water, true=magma), mud
-- amount, the shape of the tile above (the pond zone sits over
-- open space above the target — a pond zone on the floor itself
-- cancels FillPond "Inappropriate building", live 2026-12-14),
-- and building occupancy. Mud is a material spatter:
-- block_square_event_material_spatterst with mat_type=12,
-- mat_index=-1, amount[lx][ly] in 25-unit dustings (live
-- 2026-12-14, scratch Zokunthob copy: first pour left
-- 87,94=25; amounts grew 25->150 under repeated pours). This
-- closes the FARMING_PLAN 7.3 mud-verification gap: the
-- designation struct has no mud flag, the spatter event is the
-- read.
-- Also: wet ring tiles around the rect (flood spread watch),
-- standable ring tiles one level up (the pour edge), free
-- buckets, active water_source zones with wet-tile counts
-- (FillPond is never claimed without one — live: 4500 ticks
-- unclaimed, claimed within ~200 ticks of the zone existing),
-- pond zones overlapping the rect above, FillPond job ids.
-- Prints one JSON object.
local ok, err = pcall(function()
  local x0, y0, z = PARAMS.x, PARAMS.y, PARAMS.z
  local w, h = PARAMS.width, PARAMS.height
  local m = df.global.world.map
  if x0 < 1 or y0 < 1 or x0 + w >= m.x_count
      or y0 + h >= m.y_count or z < 1 or z + 1 >= m.z_count then
    result = {ok = false, kind = 'precondition',
      error = 'rect out of map bounds (need a ring and a level '
        .. 'above)'}
    return
  end
  -- mud amounts for the rect + ring, from spatter events
  local mud = {}
  local bx0 = math.floor((x0 - 1) / 16) * 16
  local bx1 = math.floor((x0 + w) / 16) * 16
  local by0 = math.floor((y0 - 1) / 16) * 16
  local by1 = math.floor((y0 + h) / 16) * 16
  for _, blk in ipairs(m.map_blocks) do
    if blk.map_pos.z == z and blk.map_pos.x >= bx0
        and blk.map_pos.x <= bx1 and blk.map_pos.y >= by0
        and blk.map_pos.y <= by1 then
      for _, ev in ipairs(blk.block_events) do
        if tostring(ev._type):find('material_spatter')
            and ev.mat_type == 12 then
          for lx = 0, 15 do
            for ly = 0, 15 do
              local amt = ev.amount[lx][ly]
              if amt and amt > 0 then
                mud[(blk.map_pos.x + lx) .. ','
                  .. (blk.map_pos.y + ly)] = amt
              end
            end
          end
        end
      end
    end
  end
  local function tile(x, y, zz)
    local blk = dfhack.maps.getTileBlock(x, y, zz)
    if blk == nil then return nil end
    local lx, ly = x % 16, y % 16
    local tt = blk.tiletype[lx][ly]
    local attrs = df.tiletype.attrs[tt]
    local des = blk.designation[lx][ly]
    return {
      shape = tostring(df.tiletype_shape[attrs.shape]),
      material = tostring(df.tiletype_material[attrs.material]),
      light = des.light == true,
      flow = des.flow_size,
      liquid = des.liquid_type == true,
      building = blk.occupancy[lx][ly].building ~= 0,
    }
  end
  local tiles = dfh_arr()
  for y = y0, y0 + h - 1 do
    for x = x0, x0 + w - 1 do
      local t = tile(x, y, z)
      local above = tile(x, y, z + 1)
      tiles[#tiles + 1] = {
        x = x, y = y, shape = t.shape, material = t.material,
        light = t.light, flow = t.flow, liquid = t.liquid,
        building = t.building,
        mud = mud[x .. ',' .. y] or 0,
        above_shape = above and above.shape or 'NONE',
        above_flow = above and above.flow or 0,
      }
    end
  end
  local ring_wet = dfh_arr()
  local ring_max = 0
  local edge_standable = 0
  for y = y0 - 1, y0 + h do
    for x = x0 - 1, x0 + w do
      if x < x0 or x >= x0 + w or y < y0 or y >= y0 + h then
        local t = tile(x, y, z)
        if t and t.flow > 0 then
          ring_wet[#ring_wet + 1] = {x = x, y = y,
            flow = t.flow, liquid = t.liquid}
          if t.flow > ring_max then ring_max = t.flow end
        end
        local up = tile(x, y, z + 1)
        if up and (up.shape == 'FLOOR' or up.shape == 'RAMP'
            or up.shape == 'STAIR_UP'
            or up.shape == 'STAIR_UPDOWN'
            or up.shape == 'STAIR_DOWN') then
          edge_standable = edge_standable + 1
        end
      end
    end
  end
  local buckets = 0
  for _, it in ipairs(df.global.world.items.all) do
    if it:getType() == df.item_type.BUCKET
        and not it.flags.forbid and not it.flags.in_building
        and not it.flags.dump and not it.flags.trader then
      buckets = buckets + 1
    end
  end
  local sources = dfh_arr()
  local ponds = dfh_arr()
  for _, b in ipairs(df.global.world.buildings.all) do
    if b:getType() == df.building_type.Civzone
        and b.zone_flags.active then
      if b.zone_flags.water_source then
        local wet = 0
        local magma = 0
        for yy = b.y1, b.y2 do
          for xx = b.x1, b.x2 do
            local t = tile(xx, yy, b.z)
            if t and t.flow > 0 then
              if t.liquid then magma = magma + 1
              else wet = wet + 1 end
            end
          end
        end
        sources[#sources + 1] = {id = b.id, wet_tiles = wet,
          magma_tiles = magma, pos = dfh_arr({b.x1, b.y1, b.z})}
      end
      if b.zone_flags.pit_pond and b.pit_flags.is_pond
          and b.z == z + 1
          and b.x2 >= x0 and b.x1 < x0 + w
          and b.y2 >= y0 and b.y1 < y0 + h then
        ponds[#ponds + 1] = b.id
      end
    end
  end
  local jobs = dfh_arr()
  local node = df.global.world.jobs.list.next
  while node do
    local j = node.item
    node = node.next
    if tostring(df.job_type[j.job_type]) == 'FillPond' then
      jobs[#jobs + 1] = j.id
    end
  end
  result = {ok = true, probe = 'irrigation',
    tick = df.global.cur_year_tick,
    tiles = tiles, ring_wet = ring_wet, ring_max_flow = ring_max,
    edge_standable = edge_standable, buckets = buckets,
    water_sources = sources, pond_zones = ponds,
    fillpond_jobs = jobs}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
