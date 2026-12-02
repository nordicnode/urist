-- act_item_forbid.lua — set or clear one item's forbid flag (VG-35b).
-- PARAMS: item_id (int, the df.item id), enable (bool: true = forbid,
-- false = unforbid).
-- The flag is item.flags.forbid, set IN PLACE — wherever the item
-- currently is (on the ground, in a stockpile, held, in a building).
-- There is no move: this action cannot put an item on a site, and
-- the VG-35b trigger needs a loose item already lying on the chosen
-- 3x3 workshop site first (see INTEGRATION-VG35b-trigger-design.md
-- §4.1 and INTEGRATION-forbid-item-action.md). Forbidding is what
-- makes a builder suspend a ConstructBuilding job when the item
-- lies on the site: the dwarf cannot pick up a forbidden item to
-- clear the tile (wiki dwarf-cancels-construct-building-item-
-- blocking-site), and unforbidding is the reversal that lets the
-- job resume. The item must exist and be IN_PLAY (a member of
-- df.global.world.items.other.IN_PLAY — the probe_picks.lua
-- membership test, not a flag guess): anything else is refused
-- before writing anything. The write is verified by read-back
-- (item.flags.forbid after the mutation must agree with the
-- requested state) and the action is idempotent: setting a flag
-- that is already in the wanted state succeeds without writing.
-- Prints one JSON object.
local ok, err = pcall(function()
  local iid = PARAMS.item_id
  if type(iid) ~= 'number' or math.floor(iid) ~= iid or iid < 0 then
    result = {ok = false, kind = 'precondition',
      error = 'bad item_id ' .. tostring(iid)
        .. ' (want a non-negative int)'}
    return
  end
  if PARAMS.enable ~= true and PARAMS.enable ~= false then
    result = {ok = false, kind = 'precondition',
      error = 'bad enable ' .. tostring(PARAMS.enable)
        .. ' (want true to forbid, false to unforbid)'}
    return
  end
  local item = df.item.find(iid)
  if item == nil then
    result = {ok = false, kind = 'precondition',
      error = 'no item #' .. tostring(iid)}
    return
  end
  -- IN_PLAY membership: the IN_PLAY list is the game's own
  -- in-play set (probe_picks.lua builds the same set). An item
  -- outside it (trader-held, slated for removal, not yet
  -- created) must not have its flag written.
  local in_play = {}
  for _, ip in ipairs(df.global.world.items.other.IN_PLAY) do
    in_play[ip.id] = true
  end
  if in_play[iid] ~= true then
    result = {ok = false, kind = 'precondition',
      error = 'item #' .. tostring(iid) .. ' is not in play'}
    return
  end
  local was = item.flags.forbid
  local already = (was == PARAMS.enable)
  if not already then
    item.flags.forbid = PARAMS.enable
  end
  -- Postcondition read-back: the flag must agree with the
  -- requested state, or the write did not stick.
  local after = item.flags.forbid
  if after ~= PARAMS.enable then
    result = {ok = false,
      error = 'item #' .. tostring(iid) .. ' forbid flag did not '
        .. 'stick: wanted '
        .. tostring(PARAMS.enable) .. ', reads '
        .. tostring(after)}
    return
  end
  local pos = item.pos
  result = {ok = true, action = 'item-forbid', item_id = iid,
    forbid = PARAMS.enable, was = was, already = already,
    item_type = tostring(df.item_type[item:getType()]),
    pos = dfh_arr({pos.x, pos.y, pos.z})}
end)
if not ok then
  result = {ok = false, action = 'item-forbid', error = tostring(err)}
end
dfh_print(result)
