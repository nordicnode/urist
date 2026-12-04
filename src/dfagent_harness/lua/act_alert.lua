-- act_alert.lua — raise or lower the civilian alert.
-- Route (verified live 2026-12-04 on a scratch fort): the alert
-- list entry is an anonymous compound (ui.T_alerts.T_list) with
-- no discoverable constructor name, but df.new() on an EXISTING
-- entry copies it — a fresh entry is a copy with id/name/burrows
-- overwritten (the copy inherits the template's burrows, so the
-- vector is cleared first). A fresh fort already has two
-- entries: id 0 "Inactive" and id 1 "Active/Training";
-- civ_alert_idx is the INDEX into the list (0 = Inactive).
-- Raising an alert on a burrow restricts ALL civilians (and
-- animals) to that burrow, regardless of their individual
-- burrow assignments (proven live: with the alert raised, an
-- outside dig went unworked for 1009 ticks while an inside dig
-- completed; with the alert lowered the same outside tile was
-- dug within 999 ticks). Lowering sets civ_alert_idx back to 0.
-- PARAMS: mode ("raise" | "lower"), burrow_name (str, required
-- for raise), alert_name (str, default "Shelter Alert").
-- Validation runs BEFORE anything is written: an unknown burrow
-- name or a bad mode refuses with kind=precondition.
-- Prints JSON.
local ok, err = pcall(function()
  local mode = PARAMS.mode
  if mode ~= "raise" and mode ~= "lower" then
    result = {ok = false, kind = "precondition",
              error = "mode: want 'raise' or 'lower', got "
                .. tostring(mode)}
    return
  end
  local al = df.global.ui.alerts
  if mode == "lower" then
    al.civ_alert_idx = 0
    result = {ok = true, mode = "lower", civ_alert_idx = 0,
              alert = "Inactive"}
    return
  end
  local bname = PARAMS.burrow_name
  if type(bname) ~= "string" or bname == "" then
    result = {ok = false, kind = "precondition",
              error = "burrow_name: want a non-empty string"}
    return
  end
  local b = dfhack.burrows.findByName(bname)
  if b == nil then
    result = {ok = false, kind = "precondition",
              error = "no burrow named " .. bname}
    return
  end
  local aname = PARAMS.alert_name or "Shelter Alert"
  if type(aname) ~= "string" or aname == "" then
    result = {ok = false, kind = "precondition",
              error = "alert_name: want a non-empty string"}
    return
  end
  -- Reuse an existing alert with this name, else copy the
  -- "Inactive" template into a fresh entry.
  local alert = nil
  local alert_idx = nil
  for i = 0, #al.list - 1 do
    if tostring(al.list[i].name) == aname then
      alert = al.list[i]
      alert_idx = i
      break
    end
  end
  local created = false
  if alert == nil then
    local template = al.list[0]
    alert = df.new(template)
    alert.id = al.next_id
    al.next_id = al.next_id + 1
    alert.name = aname
    al.list:insert("#", alert)
    alert_idx = #al.list - 1
    created = true
  end
  -- The alert's burrows are exactly this burrow: clear the
  -- vector first (a df.new() copy inherits the template's).
  local n = #alert.burrows
  for i = n - 1, 0, -1 do alert.burrows:erase(i) end
  alert.burrows:insert("#", b.id)
  al.civ_alert_idx = alert_idx
  result = {ok = true, mode = "raise", created = created,
            alert_id = alert.id, alert_name = aname,
            alert_idx = alert_idx, civ_alert_idx = alert_idx,
            burrow_id = b.id, burrow_name = bname}
end)
if not ok then result = {ok = false, error = tostring(err)} end
dfh_print(result)
