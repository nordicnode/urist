-- probe_item_values.lua — per-item trade value read for the sell list.
-- Walks df.global.world.items.other.IN_PLAY once and emits one record
-- per item stack with the live value from dfhack.items.getValue, the
-- base value from dfhack.items.getItemBaseValue, quality, weight, and
-- the trade flags trading.build_sell_list reads. Prints one JSON
-- object: {"ok": true, "section": "item_values", "items": [...],
-- "total": N, "valued": N, "unvalued": N, "excluded_trader": N}.
--
-- WHY A NEW PROBE: wealth.lua already calls getValue, but only as a
-- fortress total; stocks.lua emits only aggregated by_type counts and
-- a material breakdown — no per-item records, no value, no weight, no
-- quality. The daemon's sell list is None for exactly this reason
-- (daemon._compute_trading: "wealth.lua emits totals only"). This
-- probe is the missing read. It is ON-DEMAND ONLY, like wealth.lua:
-- the getValue pass is too slow to run every tick (observe.py
-- FAST_SECTIONS excludes wealth for the same reason).
--
-- VALUE: dfhack.items.getValue(item) — "Calculates the Basic Value
-- of an item, as seen in the View Item screen" (DFHack Lua API
-- 0.47.05-r6). It is the game's own number, so the sell list prices
-- on it, never on the Python formula estimate. OPEN (live proof
-- must settle): whether getValue returns the whole stack's value
-- or one unit's — the probe emits stack_size alongside so the
-- Python side can check (a stack of N identical units should read
-- N x the unit value if it is a stack total).
--
-- BASE VALUE: dfhack.items.getItemBaseValue(type, subtype, material,
-- mat_index). SETTLED live 2026-11-29 (VG-2): it returns base
-- ALREADY multiplied by the material value (copper pick 44 =
-- 22 form x 2 copper; iron pick 220 = 22 x 10). The Python
-- estimator must not multiply by material_value again.
--
-- MATERIAL VALUE (VG-3): the df.material field is
-- material_value, NOT value. Reading decoded.material.value
-- yielded nil for all 3,132 live records (token decode worked,
-- so iron items were labelled "stone" by the Python fallback).
-- mat_value() below reads material_value first.
--
-- WEIGHT: there is NO dfhack.items.getWeight in 0.47.05 (checked
-- against the 0.47.05-r6 Lua API and the libdfhack.so symbols).
-- df::item has calculateWeight/getBaseWeight vmethods and a weight
-- field (symbols present in libdfhack.so), so the probe tries
-- it:calculateWeight() first, then it.weight, both pcall-guarded,
-- and records which read worked in weight_source. A record with no
-- weight still parses — build_sell_list refuses it ("no weight"),
-- it is never priced on a guessed weight. Live 2026-11-29
-- (VG-4): calculateWeight never returned a value in r8 (all
-- 3,132 records weight_field) and the field is whole units, so
-- light goods read 0; the Python side prices weight 0 at an
-- upper-bound weight of 1 per stack instead of refusing.
--
-- TRADER EXCLUSION: the is_trader_held walk is copied from
-- stocks.lua/wealth.lua (a visiting caravan's goods sit in
-- merchant-held barrels and wagons but belong to the merchants).
-- ON-GROUND items are NOT excluded: a finished mug on the workshop
-- floor is sellable, and the flag is emitted (on_ground) so the
-- wiring can filter later if wild map items pollute the list.
-- Abstract world artifacts (pos -30000, flagged artifact, no
-- location flag — the wealth.lua test) are excluded: they are not
-- fort property.
--
-- QUALITY: it:getQuality() (0 none .. 5 masterful); artifacts are
-- flagged separately (flags.artifact) and use the artifact row
-- (x20, +300) in the Python formula.
-- MANDATES: dfhack.items.checkMandates(item) returns true when the
-- item is FREE from mandates, so mandated = not that. A failed
-- checkMandates call leaves mandated nil, and the Python side
-- treats nil as mandated (fail closed — selling a mandated item
-- is a game penalty).
-- CAN_TRADE: dfhack.items.canTrade(item); a false here is passed
-- through to the Python goods (can_trade) — see docs/integrations/INTEGRATION.md,
-- it needs a one-line follow-up in trade_screen.sellable before
-- the sell list refuses on it.
-- CONTAINERS: is_container is by type (BARREL/BIN/BOX/CAGE — there
-- is no BAG in the 0.47.05 item_type enum; referencing it is nil
-- and kills the whole probe with "table index is nil").
-- empty is getContainedItems == 0. A non-empty container's value
-- is its own only — its contents are separate IN_PLAY items with
-- their own records.
-- DECORATIONS: item.improvements is walked best-effort; each entry
-- carries its material value and quality when readable. A gem
-- decoration's base (20, not 10) cannot be told from the struct
-- offline, so the Python estimator prices every decoration at
-- base 10 and flags the mismatch — live proof / a follow-up must
-- settle gem detection (see docs/integrations/INTEGRATION.md).
-- MEALS: a prepared meal's value is mostly its ingredients, which
-- the item struct does not expose in an obvious way — the probe
-- does NOT decompose meals. The Python estimator will
-- underestimate meals (base 1 x main material only); the live
-- value is authoritative and the mismatch is expected, not a bug.
local ok, err = pcall(function()
  local function is_trader_held(it)
    local cont = dfhack.items.getContainer(it)
    local holder = nil
    if cont ~= nil then
      holder = dfhack.items.getHolderUnit(cont)
    end
    if holder == nil then
      holder = dfhack.items.getHolderUnit(it)
    end
    if holder ~= nil and not dfhack.units.isCitizen(holder) then
      return true
    end
    local hb = dfhack.items.getHolderBuilding(it)
    if hb == nil and cont ~= nil then
      hb = dfhack.items.getHolderBuilding(cont)
    end
    if hb ~= nil and hb:getType() == df.building_type.Wagon then
      return true
    end
    return false
  end
  local function is_abstract_artifact(it)
    if it.pos.x ~= -30000 then return false end
    local f = it.flags
    return f.artifact and not f.in_inventory and not f.in_building
      and not f.in_job and not f.owned
  end
  local function mat_value(decoded)
    if decoded == nil then return nil end
    local v = dfh_try(function()
      return decoded.material.material_value
    end, nil)
    if v ~= nil then return v end
    return dfh_try(function()
      return decoded.material.value
    end, nil)
  end
  local function mat_token(it)
    local decoded = dfh_try(function()
      return dfhack.matinfo.decode(it:getMaterial(), it:getMaterialIndex())
    end, nil)
    if decoded == nil then return nil, nil end
    local tok = dfh_try(function()
      return dfhack.matinfo.getToken(decoded)
    end, nil)
    return tok, mat_value(decoded)
  end
  local function read_weight(it)
    local w = dfh_try(function() return it:calculateWeight() end, nil)
    if w ~= nil then return w, 'calculateWeight' end
    w = dfh_try(function() return it.weight end, nil)
    if w ~= nil then return w, 'weight_field' end
    return nil, nil
  end
  local CONTAINERS = {
    [df.item_type.BARREL] = true, [df.item_type.BIN] = true,
    [df.item_type.BOX] = true,
    [df.item_type.CAGE] = true,
  }
  local items = dfh_arr()
  local total, valued, unvalued, excluded_trader = 0, 0, 0, 0
  for _, it in ipairs(df.global.world.items.other.IN_PLAY) do
    if is_trader_held(it) then
      excluded_trader = excluded_trader + 1
    elseif is_abstract_artifact(it) then
      -- Not fort property; do not count it at all.
    else
      total = total + 1
      local t = it:getType()
      local subtype = dfh_try(function() return it:getSubtype() end, nil)
      local mat = dfh_try(function() return it:getMaterial() end, nil)
      local mat_idx = dfh_try(function() return it:getMaterialIndex() end,
                              nil)
      local token, mval = nil, nil
      if mat ~= nil and mat_idx ~= nil then token, mval = mat_token(it) end
      if token == nil then token = 'UNKNOWN' end
      local value = dfh_try(function()
        return dfhack.items.getValue(it)
      end, nil)
      if value ~= nil then valued = valued + 1
      else unvalued = unvalued + 1 end
      local base_value = nil
      if mat ~= nil and mat_idx ~= nil then
        base_value = dfh_try(function()
          return dfhack.items.getItemBaseValue(t, subtype, mat, mat_idx)
        end, nil)
      end
      local weight, weight_source = read_weight(it)
      local f = it.flags
      local cont = dfh_try(function()
        return dfhack.items.getContainer(it)
      end, nil)
      local cont_token = nil
      if cont ~= nil then
        cont_token = dfh_try(function()
          return dfhack.matinfo.getToken(
            dfhack.matinfo.decode(cont:getMaterial(),
                                  cont:getMaterialIndex()))
        end, nil)
      end
      local is_container = CONTAINERS[t] == true
      local empty = nil
      if is_container then
        empty = dfh_try(function()
          local contained = dfhack.items.getContainedItems(it)
          return contained ~= nil and #contained == 0
        end, nil)
      end
      local mandated = dfh_try(function()
        return not dfhack.items.checkMandates(it)
      end, nil)
      local can_trade = dfh_try(function()
        return dfhack.items.canTrade(it)
      end, nil)
      local decos = dfh_arr()
      local imps = dfh_try(function() return it.improvements end, nil)
      if imps ~= nil then
        for _, imp in ipairs(imps) do
          local imat = dfh_try(function() return imp.mat_type end, nil)
          local imidx = dfh_try(function() return imp.mat_index end, nil)
          local itok, ival = nil, nil
          if imat ~= nil and imidx ~= nil then
            local dec = dfh_try(function()
              return dfhack.matinfo.decode(imat, imidx)
            end, nil)
            if dec ~= nil then
              itok = dfh_try(function()
                return dfhack.matinfo.getToken(dec)
              end, nil)
              ival = mat_value(dec)
            end
          end
          decos[#decos+1] = {
            type = dfh_try(function() return imp.type end, nil),
            material = itok, material_value = ival,
            quality = dfh_try(function() return imp.quality end, nil),
          }
        end
      end
      local name = dfh_try(function()
        return dfhack.items.getDescription(it, t, false)
      end, nil)
      if name == nil or name == '' then
        name = tostring(df.item_type[t])
      end
      items[#items+1] = {
        id = it.id,
        type = tostring(df.item_type[t]),
        subtype = subtype,
        name = name,
        material = token,
        mat_type = mat,
        mat_index = mat_idx,
        material_value = mval,
        quality = dfh_try(function() return it:getQuality() end, nil),
        stack_size = dfh_try(function() return it:getStackSize() end, nil),
        value = value,
        base_value = base_value,
        weight = weight,
        weight_source = weight_source,
        artifact = f.artifact == true,
        foreign = f.foreign == true,
        on_ground = f.on_ground == true,
        in_container = cont ~= nil,
        empty = empty,
        can_trade = can_trade,
        mandated = mandated,
        container_material = cont_token,
        decorations = decos,
      }
    end
  end
  result = {
    ok = true, section = 'item_values',
    items = items, total = total, valued = valued,
    unvalued = unvalued, excluded_trader = excluded_trader,
  }
end)
if not ok then
  result = {ok = false, section = 'item_values', error = tostring(err)}
end
dfh_print(result)
