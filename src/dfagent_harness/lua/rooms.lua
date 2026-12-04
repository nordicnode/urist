-- rooms.lua — dump furniture rooms (bed / table / chair) with the
-- game's room description and the owning unit, for the manager-office
-- check (actions.ensure_manager_office).
-- File-backed version of burrows.ROOM_DUMP_LUA (same read, plus
-- owner_id: the description names the room rank — "Meager Office" —
-- but not WHO owns it; the building's owner_id does).
-- Prints one JSON object: {ok, rooms=[{building_id, type, pos,
-- description, owner_id}]}. A room is a building with is_room true;
-- owner_id -1 means unassigned.
local out = {ok = true, rooms = dfh_arr()}
local ok, err = pcall(function()
  for _, b in ipairs(df.global.world.buildings.all) do
    local t = df.building_type[b:getType()]
    if t == 'Bed' or t == 'Table' or t == 'Chair' then
      local desc = ''
      pcall(function()
        desc = dfhack.buildings.getRoomDescription(b) or ''
      end)
      out.rooms[#out.rooms + 1] = {
        building_id = b.id, type = t,
        pos = dfh_arr({b.centerx, b.centery, b.z}),
        description = desc,
        owner_id = b.owner_id,
        is_room = b.is_room,
      }
    end
  end
end)
if not ok then out = {ok = false, error = tostring(err)} end
dfh_print(out)
