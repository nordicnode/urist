"""Trade-screen route (R2-5, harness-level).

The trade screen is the thing standing between the harness and
trading. The doc (docs/TRADING.md §10.1) names it the biggest open
question in the whole trading plan: the screen is game-committing,
confirming a trade moves goods and money permanently, and the
harness's standing rule is that a game-committing modal is named
and returned as a failure, never chosen for the player. The screen
was verified live as refused by ``dialogs.advance`` (focus
``tradegoods/NoTraders``, ``ok=false``). No keystroke route is
assumed, and Mikey's no-UI rule forbids UI keystrokes for game
actions.

The gap register's proof bar (R2-5): "the doc's four-step
investigation, then a route". This module is the investigation
plus the route's pure half: detection, state naming, offer
filtering, and the route decision. The daemon calls it and acts
on the verdict; the wiring lives in docs/integrations/INTEGRATION.md (the
coordinator does it at merge time). No DFHack/RPC calls live in
this module — the Lua probes it needs are string constants the
caller runs, and their output is parsed by the pure parsers
here. Zero harness imports.

The four-step investigation (TRADING.md §10.1), run 2026-11-28:

Step 1 — read the DFHack 0.47.05-r8 code for the trade
viewscreen. Findings (all from the DFHack install shipped in
``third_party/df_47_05``, read 2026-11-28):

* ``hack/scripts/caravan.lua`` (shipped with DFHack) reads and
  writes ``df.global.ui.caravans``, a ``df.caravan_state``
  vector. Fields it uses: ``trade_state`` (enum
  ``df.caravan_state.T_trade_state``, with ``AtDepot``,
  ``Approaching`` and ``Leaving`` attested in the script),
  ``time_remaining``, ``flags`` (``casualty``, ``hardship``,
  ``seized``, ``offended``), and ``entity`` (historical entity
  id, resolved to a race via ``df.creature_raw`` and a name via
  ``dfhack.TranslateName``). Conclusion: caravan detection and
  caravan state naming are readable via Lua with no screen at
  all. This closes the "no caravan detection" gap for the
  state-read half; the event half (turning it into an attention
  entry) is wiring, named in docs/integrations/INTEGRATION.md.
* The trade viewscreen type exists: ``viewscreen_tradegoodsst``
  is in ``hack/symbols.xml`` and in the Ruby autogen. But its
  FIELDS are not defined in anything shipped locally — no
  df-structures XML in the install, no Lua API doc for it in
  ``hack/docs`` or ``hack/lua``. Whether the item selection and
  the confirm action are writable fields cannot be determined
  offline. That is what step 2 (the live probe) must find out.
* ``hack/lua/gui.lua`` ``simulateInput(screen, ...)`` feeds
  interface keys (strings resolved via ``df.interface_key``;
  it errors on an invalid keycode) to a viewscreen's feed.
  ``data/init/interface.txt`` binds the trade keys:
  ``TRADE_VIEW``, ``TRADE_TRADE``, ``TRADE_OFFER``,
  ``TRADE_SEIZE``, ``A_BARTER_TRADE``, plus the move-goods
  keys (``ASSIGNTRADE_*``) and the depot keys
  (``BUILDJOB_DEPOT_TRADE``, ``BUILDJOB_DEPOT_REQUEST_TRADER``).
  So a ``simulateInput(vs, "TRADE_TRADE")`` feed is the same
  mechanism as the embark fix's ``SETUP_EMBARK`` feed —
  programmatic, not an X11 keystroke. It is still an input
  feed to a game-committing screen, so it may only be used
  behind the allowlist discipline (caravan present, depot
  loaded, agent approved a named offer, full offer logged
  before and after). Whether the trade screen's feed actually
  executes a trade — or whether the selection state only
  exists as UI state the feed cannot see — is UNVERIFIED
  until the live probe.
* The full ``T_trade_state`` enum is not available locally:
  only ``AtDepot``, ``Approaching`` and ``Leaving`` are
  attested (by caravan.lua). Any other state is reported as
  ``"unknown"`` with the raw value kept, never guessed.
* No caravan event kinds exist in the harness (``events.py``
  has none) and no caravan read exists in ``observe.py`` /
  ``ui.py`` — the detection gap is real, and the dump in this
  module is the first half of closing it.

Step 2 — probe the live game with a caravan at the depot and
dump the trade screen's structure. CANNOT RUN HERE: tracks are
offline-only and the live game serializes under the
coordinator. The probe is written and ready (``CARAVAN_DUMP_LUA``
and ``TRADE_SCREEN_DUMP_LUA`` below, with the pure parsers
:func:`parse_caravan_dump` and :func:`parse_trade_screen_dump`);
the exact live-probe steps are in docs/integrations/INTEGRATION.md for the
coordinator. The probe must also settle one conflict found in
step 1: caravan.lua prints days remaining as
``time_remaining / 120`` while TRADING.md §2.1 (from the wiki)
says a caravan stays 30,000-40,000 ticks, i.e. 25-33 days at
1200 ticks/day. The two divisors disagree by a factor of 10.
:func:`describe_caravan` reports ``time_remaining_ticks`` raw
and computes days at 1200 ticks/day (the wiki figure), and the
probe is asked to compare the dumped value against the known
arrival/departure window. Do not trust either divisor until
the probe settles it.

Step 3 — if a writable route exists, build it behind the
allowlist discipline. Conditional on step 2. The route
decision in this module (:func:`route_for`) already encodes
the gates: a caravan at the depot, an approved named offer,
and a proven programmatic route. The feed keys it returns are
the candidate keys from interface.txt; the live probe must
confirm the exact sequence before the coordinator wires the
execute path.

Step 4 — if no writable route exists after a real
investigation, the harness prepares everything up to the
trade screen and hands the final confirm to a human. That is
a limitation, not a failure. :func:`route_for` encodes it:
an approved offer with no proven route returns
``"human_confirm"``, never a silent keystroke workaround.

Assumptions (the gap register's R2-5 entry is one line, and
TRADING.md §10.1 is the spec — the rest is the most
reasonable version of it):

* The trade screen's focus string starts with ``"tradegoods"``
  (attested live: ``tradegoods/NoTraders``). Sub-states are
  the part after the slash; ``NoTraders`` is the only one
  attested, and any other sub-state is named, not assumed.
* A caravan dump record carries the fields caravan.lua uses
  (``id``, ``entity``, ``race``, ``civ_name``,
  ``trade_state``, ``time_remaining``, ``flags``). The Lua
  dump in this module emits exactly those fields, so the
  parser and the dump agree by construction.
* The elf filter works on normalised item dicts (the caller
  maps game materials to the token sets here). An item whose
  material is in neither the banned set nor the allowed set
  is REFUSED (fail closed): a wrong allow ends the session
  and can lead to war, so an unmapped material is never
  guessed safe. The token sets are TRADING.md §2.5, verbatim
  in scope: wood and its derivatives, body parts, leather and
  parchment, wool, meat/fish/fat/tallow/eggs, prepared meals
  made from any of those, corpses, blood, and any container
  holding a banned item or made of a banned material.
* Profit is judged by the doc's colour rule (TRADING.md
  §2.3): the merchant always accepts when the real profit is
  at least 50 percent, even if the display says red; red is
  always rejected when all items are correctly appraised.
  The 50 percent and zero thresholds are the doc's numbers.
* The harness NEVER seizes. :func:`route_for` refuses a
  seize request on any path, with the reason named.
"""

from __future__ import annotations

import json
import math
from typing import Any

# -- trade screen detection ---------------------------------------------

#: Focus-string prefix of the trade screen (attested live).
TRADE_SCREEN_PREFIX = "tradegoods"

#: The only trade-screen sub-state attested live (DIALOGS.md):
#: the screen is open but no traders are at the depot.
NO_TRADERS_SUBSTATE = "NoTraders"


def is_trade_screen(focus: str | None) -> bool:
    """Is this focus string the trade screen?"""
    return isinstance(focus, str) and focus.startswith(TRADE_SCREEN_PREFIX)


def classify_trade_focus(focus: str | None) -> dict[str, Any]:
    """Name a focus string's trade-screen state.

    Returns ``{"is_trade_screen": bool, "substate": str | None,
    "summary": str}``. ``substate`` is the part after
    ``"tradegoods/"`` (``None`` when the focus is exactly
    ``"tradegoods"`` or is not a trade screen at all). An
    unattested sub-state is named, never assumed to mean
    anything.
    """
    if not isinstance(focus, str) or not focus:
        return {"is_trade_screen": False, "substate": None,
                "summary": "no focus string"}
    if not focus.startswith(TRADE_SCREEN_PREFIX):
        return {"is_trade_screen": False, "substate": None,
                "summary": f"not a trade screen (focus {focus!r})"}
    rest = focus[len(TRADE_SCREEN_PREFIX):]
    substate = rest[1:] if rest.startswith("/") else None
    if substate == NO_TRADERS_SUBSTATE:
        summary = "trade screen: no traders at the depot"
    elif substate:
        summary = f"trade screen: sub-state {substate!r} (unattested)"
    else:
        summary = "trade screen"
    return {"is_trade_screen": True, "substate": substate,
            "summary": summary}


# -- caravan state -------------------------------------------------------
# df.caravan_state.T_trade_state, as attested by DFHack's own
# caravan.lua. Any other state is "unknown" with the raw value
# kept — the full enum is not available locally (see the module
# docstring, step 1).

#: Attested trade-state name -> readable state.
TRADE_STATE_NAMES: dict[str, str] = {
    "Approaching": "approaching",
    "AtDepot": "at_depot",
    "Leaving": "leaving",
}

#: Ticks per in-game day (TRADING.md §2.1: 30,000-40,000 ticks is
#: 25-33 days). See the module docstring for the caravan.lua
#: /120 conflict — this divisor is the wiki figure, and the live
#: probe settles it.
TICKS_PER_DAY = 1200


def _require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field} must be a dict, got "
                        f"{type(value).__name__}")
    return value


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a str, got "
                        f"{type(value).__name__}")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a bool, got "
                        f"{type(value).__name__}")
    return value


def describe_caravan(raw: Any) -> dict[str, Any]:
    """Name one caravan from a dump record.

    ``raw`` is one record of the shape :data:`CARAVAN_DUMP_LUA`
    emits (the fields DFHack's caravan.lua uses): ``id`` (int),
    ``entity`` (int, historical entity id), ``race`` (str, e.g.
    ``"Dwarven"``), ``civ_name`` (str), ``trade_state`` (the
    ``T_trade_state`` name string), ``time_remaining`` (int,
    ticks), ``flags`` (dict of bool: ``casualty``,
    ``hardship``, ``seized``, ``offended``).

    Returns the named state: ``id``, ``race``, ``civ_name``,
    ``state`` (``"approaching"`` / ``"at_depot"`` /
    ``"leaving"`` / ``"unknown"``), ``state_raw`` (the value as
    received), ``time_remaining_ticks``, ``days_remaining``
    (``time_remaining // 1200``), the four flags, and a one-line
    ``summary``. Malformed input raises TypeError/ValueError
    loudly — a half-read caravan is never named as if it were
    whole.
    """
    rec = _require_dict(raw, "caravan record")
    cid = _require_int(rec.get("id"), "caravan id")
    _require_int(rec.get("entity"), "caravan entity")
    race = _require_str(rec.get("race"), "caravan race")
    civ_name = _require_str(rec.get("civ_name"), "caravan civ_name")
    state_raw = rec.get("trade_state")
    if not isinstance(state_raw, str):
        raise TypeError("caravan trade_state must be a str, got "
                        f"{type(state_raw).__name__}")
    state = TRADE_STATE_NAMES.get(state_raw, "unknown")
    ticks = _require_int(rec.get("time_remaining"),
                         "caravan time_remaining")
    if ticks < 0:
        raise ValueError("caravan time_remaining must be >= 0, "
                         f"got {ticks}")
    flags = _require_dict(rec.get("flags"), "caravan flags")
    flag_vals = {name: _require_bool(flags.get(name),
                                      f"caravan flag {name!r}")
                 for name in ("casualty", "hardship", "seized",
                              "offended")}
    days = ticks // TICKS_PER_DAY
    if state == "unknown":
        state_word = f"in an unknown state ({state_raw!r})"
    else:
        state_word = {"approaching": "approaching the depot",
                      "at_depot": "at the depot",
                      "leaving": "leaving"}[state]
    summary = (f"{race} caravan from {civ_name} {state_word}, "
               f"{days} day(s) remaining")
    if flag_vals["offended"]:
        summary += " (merchants offended)"
    if flag_vals["seized"]:
        summary += " (goods seized)"
    return {"id": cid, "race": race, "civ_name": civ_name,
            "state": state, "state_raw": state_raw,
            "time_remaining_ticks": ticks, "days_remaining": days,
            **flag_vals, "summary": summary}


def parse_caravan_dump(data: Any) -> list[dict[str, Any]]:
    """Parse a caravan dump into named caravans.

    ``data`` is the value the Lua dump returns (a list of
    records, as ``run_lua_json`` yields it) or a JSON string
    holding one. Returns the list of :func:`describe_caravan`
    results, in dump order. An empty list is a valid result
    (no caravans on the map). Malformed input — a JSON string
    that does not parse, a non-list top level, a record that
    fails :func:`describe_caravan` — raises ValueError (with
    the record's failure chained).

    An empty dict is accepted as an empty list: the Lua dump
    emits an empty table when no caravans are on the map, and
    an empty Lua table has no JSON array form — it arrives as
    ``{}``. Verified live 2026-11-29: the dump returns ``{}``
    with no caravan present, which used to fail every collect
    with \"caravan dump must be a list of records, got dict\".
    A non-empty dict is still malformed (a real dump is a list
    of records).
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"caravan dump is not valid JSON: {exc}") \
                from exc
    if isinstance(data, dict):
        if not data:
            return []
        raise ValueError("caravan dump must be a list of records, "
                         f"got dict with keys {sorted(data)}")
    if not isinstance(data, list):
        raise ValueError("caravan dump must be a list of records, "
                         f"got {type(data).__name__}")
    out: list[dict[str, Any]] = []
    for i, rec in enumerate(data):
        try:
            out.append(describe_caravan(rec))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"caravan dump record {i} is malformed: "
                             f"{exc}") from exc
    return out


# -- Lua probes ----------------------------------------------------------
# Embedded Lua (the dialogs.py / embark.py pattern: the module
# owns the probe text, the caller runs it via run_lua_json, the
# pure parsers above read the result). The coordinator runs
# these live (step 2); no track runs them.

#: Dump every caravan on the map (the fields caravan.lua uses).
#: Emits a JSON list of records for :func:`parse_caravan_dump`.
CARAVAN_DUMP_LUA = """
local out = {}
for id, car in pairs(df.global.ui.caravans) do
  local ent = df.historical_entity.find(car.entity)
  local race = "unknown"
  if ent then
    local raw = df.creature_raw.find(ent.race)
    if raw then race = raw.name[2] end
  end
  local civ = "unknown"
  if ent then civ = dfhack.TranslateName(ent.name) end
  local state = df.caravan_state.T_trade_state[car.trade_state]
  if not state then state = "Unknown:" .. tostring(car.trade_state) end
  out[#out + 1] = {
    id = id, entity = car.entity, race = race, civ_name = civ,
    trade_state = state, time_remaining = car.time_remaining,
    flags = {
      casualty = car.flags.casualty, hardship = car.flags.hardship,
      seized = car.flags.seized, offended = car.flags.offended,
    },
  }
end
dfh_print(out)
"""

#: Dump the trade screen's structure (step 2 of the investigation).
#: If the top screen is not a tradegoods screen, reports that
#: instead of failing. When it is, enumerates the viewscreen's
#: own keys (name + Lua type of each value, capped) so the live
#: probe can learn what fields exist — the field layout is not
#: in any locally shipped source. Everything is inside pcall:
#: a field that cannot be read is reported absent, never an
#: error. Emits one JSON object for
#: :func:`parse_trade_screen_dump`.
TRADE_SCREEN_DUMP_LUA = """
local ok, err = pcall(function()
  local vs = dfhack.gui.getCurViewscreen()
  local focus = dfhack.gui.getCurFocus()
  local s = tostring(vs)
  if not s:find("tradegoods") then
    result = {ok = true, is_trade_screen = false,
              viewscreen = s, focus = focus}
    return
  end
  local fields = {}
  local n = 0
  for k, v in pairs(vs) do
    n = n + 1
    if n <= 200 then fields[#fields + 1] = {key = tostring(k), type = type(v)} end
  end
  result = {ok = true, is_trade_screen = true,
            viewscreen = s, focus = focus,
            field_count = n, fields = fields,
            caravans = #df.global.ui.caravans}
end)
if not ok then
  result = {ok = false, error = tostring(err)}
end
dfh_print(result)
"""


def parse_trade_screen_dump(data: Any) -> dict[str, Any]:
    """Parse a trade-screen dump into its findings.

    ``data`` is the dump's JSON object (as ``run_lua_json``
    yields it) or a JSON string holding one. Returns
    ``{"ok": bool, "is_trade_screen": bool, "viewscreen": str,
    "focus": str, "field_count": int, "fields": [...],
    "caravans": int}`` (the ``fields``/``caravans`` keys are
    present only when the top screen is a trade screen).
    A dump with ``ok: false`` raises ValueError naming the
    Lua error; a malformed shape raises ValueError too.
    Nothing about the screen's fields is assumed — the point
    of the dump is to discover them.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError("trade-screen dump is not valid JSON: "
                             f"{exc}") from exc
    rec = _require_dict(data, "trade-screen dump")
    try:
        return _parse_trade_screen_dump_rec(rec)
    except TypeError as exc:
        raise ValueError(f"trade-screen dump is malformed: {exc}") \
            from exc


def _parse_trade_screen_dump_rec(rec: dict[str, Any]) -> dict[str, Any]:
    if not _require_bool(rec.get("ok"), "trade-screen dump ok"):
        raise ValueError("trade-screen dump failed in Lua: "
                         f"{rec.get('error')!r}")
    out: dict[str, Any] = {
        "ok": True,
        "is_trade_screen": _require_bool(
            rec.get("is_trade_screen"), "is_trade_screen"),
        "viewscreen": _require_str(rec.get("viewscreen"),
                                   "viewscreen"),
        "focus": _require_str(rec.get("focus"), "focus"),
    }
    if out["is_trade_screen"]:
        out["field_count"] = _require_int(rec.get("field_count"),
                                          "field_count")
        fields = rec.get("fields")
        if not isinstance(fields, list):
            raise ValueError("trade-screen dump fields must be a "
                             f"list, got {type(fields).__name__}")
        for i, f in enumerate(fields):
            f = _require_dict(f, f"trade-screen field {i}")
            _require_str(f.get("key"), f"trade-screen field {i} key")
            _require_str(f.get("type"),
                         f"trade-screen field {i} type")
        out["fields"] = fields
        out["caravans"] = _require_int(rec.get("caravans"),
                                       "caravans")
    return out


# -- elf filter (TRADING.md §2.5) ---------------------------------------
# Token sets, verbatim in scope from the doc. The caller maps a
# game item to these tokens (material, category, container
# material); anything in neither set is refused as unknown
# (fail closed — a wrong allow ends the session and can lead
# to war).

#: Materials / categories elves refuse outright.
ELF_BANNED_TOKENS = frozenset({
    # Wood and its derivatives.
    "wood", "tower_cap", "ash", "potash", "pearlash", "charcoal",
    "lye", "tallow_soap",
    # Glass that needs pearlash.
    "clear_glass", "crystal_glass",
    # Body parts.
    "bone", "shell", "horn", "ivory", "hair", "chitin", "scales",
    # Animal products.
    "leather", "parchment", "wool", "meat", "fish", "fat", "tallow",
    "eggs", "blood", "corpse",
})

#: Materials / categories elves accept (TRADING.md §2.5).
ELF_ALLOWED_TOKENS = frozenset({
    "stone", "metal", "green_glass", "ceramic", "gem", "block",
    "plant", "fungus", "silk", "honey", "royal_jelly", "mead",
    "wax", "cheese", "milk", "creature", "meal",
})


def elf_offer_allowed(item: Any) -> tuple[bool, str]:
    """Is this item offerable to elves?

    ``item`` is a normalised dict: ``material`` (str, the token
    for what the item is made of), ``category`` (str or None,
    e.g. ``"meal"`` for a prepared meal), ``contains_banned``
    (bool — a meal made from a banned ingredient, or any item
    holding banned contents), ``container_material`` (str or
    None — the material of the bin/bag/barrel/cage holding it;
    a banned container refuses even an acceptable item).
    Returns ``(allowed, reason)``. Refusals, in order:
    banned contents, banned material, banned category, banned
    container, unknown material. The last one is the fail-closed
    rule: an unmapped material is never guessed safe.
    """
    it = _require_dict(item, "elf-filter item")
    material = _require_str(it.get("material"), "item material")
    category = it.get("category")
    if category is not None:
        category = _require_str(category, "item category")
    contains_banned = _require_bool(it.get("contains_banned", False),
                                    "item contains_banned")
    container = it.get("container_material")
    if container is not None:
        container = _require_str(container,
                                 "item container_material")
    if contains_banned:
        return (False, "item holds a banned ingredient or content")
    if material in ELF_BANNED_TOKENS:
        return (False, f"material {material!r} is banned for elves")
    if category is not None and category in ELF_BANNED_TOKENS:
        return (False, f"category {category!r} is banned for elves")
    if container is not None and container in ELF_BANNED_TOKENS:
        return (False, f"container material {container!r} is banned "
                       "for elves")
    if material not in ELF_ALLOWED_TOKENS and (
            category is None or category not in ELF_ALLOWED_TOKENS):
        return (False, f"material {material!r} is not in the known "
                       "elf-safe set; refusing rather than guessing")
    return (True, "elf-safe")


# -- never-sell / mandate filter (TRADING.md §5.3, §11) -----------------

def sellable(item: Any, race: str | None = None) -> dict[str, Any]:
    """Is this item sellable, and if not, why?

    ``item`` is a normalised dict with the elf-filter fields
    (see :func:`elf_offer_allowed`) plus the refusal flags:
    ``artifact`` (bool), ``mandated`` (bool — under an export
    mandate), ``last_tool`` (bool — the last of a needed tool),
    ``last_seeds`` (bool — the last seeds of a grown crop),
    ``stolen`` (bool — red-marked / seized goods). ``race`` is
    the caravan's race (``"elf"`` / ``"dwarf"`` / ``"human"`` /
    None); the elf filter applies only when ``race == "elf"``.

    Returns ``{"allowed": bool, "refusals": [str, ...]}`` — every
    refusal is listed, not just the first, so the caller sees
    the whole block. An item with no refusals is sellable.
    """
    it = _require_dict(item, "sellable item")
    refusals: list[str] = []
    for flag, reason in (
            ("artifact", "artifact: irreplaceable, never sold"),
            ("mandated", "under an export mandate"),
            ("last_tool", "the last of a needed tool"),
            ("last_seeds", "the last seeds of a grown crop"),
            ("stolen", "red-marked / seized goods: cannot be traded "
                       "as they are")):
        if _require_bool(it.get(flag, False), f"item {flag}"):
            refusals.append(reason)
    if race is not None:
        race = _require_str(race, "race")
        if race == "elf":
            allowed, reason = elf_offer_allowed(it)
            if not allowed:
                refusals.append(reason)
    return {"allowed": not refusals, "refusals": refusals}


# -- profit verdict (TRADING.md §2.3) -----------------------------------

#: Real profit at or above this percent is always accepted by
#: the merchant, even if the display says red (TRADING.md §2.3).
PROFIT_ACCEPT_PCT = 50.0


def profit_verdict(profit_pct: Any,
                   all_appraised: Any) -> dict[str, Any]:
    """Judge a proposed trade by the merchant's profit.

    ``profit_pct`` is the merchant's profit as a percent of the
    trade value (a real number); ``all_appraised`` is whether
    every selected item's value is known accurately (the
    broker's Appraisal skill) rather than estimated.

    Returns ``{"verdict": "accept" | "reject" | "uncertain",
    "color": "green" | "red" | "yellow", "reason": str}``:
    at or above 50 percent the merchant always accepts
    (green); below zero the trade is rejected (red — always,
    when all items are correctly appraised; the calculated
    profit when values are estimated); between zero and 50
    the outcome is uncertain (yellow) and haggling lowers
    merchant mood, so a counteroffer costs more than it gains.
    """
    if isinstance(profit_pct, bool) or not isinstance(
            profit_pct, (int, float)):
        raise TypeError("profit_pct must be a number, got "
                        f"{type(profit_pct).__name__}")
    if not math.isfinite(profit_pct):
        raise ValueError("profit_pct must be finite, "
                         f"got {profit_pct!r}")
    all_appraised = _require_bool(all_appraised, "all_appraised")
    if profit_pct >= PROFIT_ACCEPT_PCT:
        return {"verdict": "accept", "color": "green",
                "reason": "real profit is at least 50%: the merchant "
                          "always accepts"}
    if profit_pct < 0:
        if all_appraised:
            reason = ("negative profit with all items correctly "
                      "appraised: always rejected")
        else:
            reason = ("calculated profit is negative (some values "
                      "estimated): rejected")
        return {"verdict": "reject", "color": "red", "reason": reason}
    return {"verdict": "uncertain", "color": "yellow",
            "reason": "profit between 0 and 50%: the merchant may "
                      "or may not accept; each counteroffer lowers "
                      "merchant mood"}


# -- the route ------------------------------------------------------------

#: Interface keys for the trade screen (data/init/interface.txt).
#: TRADE_TRADE is the candidate confirm key; TRADE_OFFER is the
#: gift key; TRADE_SEIZE is listed only so the route can refuse
#: it by name — it is NEVER fed.
TRADE_KEYS = {
    "view": "TRADE_VIEW",
    "trade": "TRADE_TRADE",
    "offer": "TRADE_OFFER",
    "seize": "TRADE_SEIZE",
    "barter": "A_BARTER_TRADE",
}

#: Candidate feed sequence for executing an approved trade.
#: UNVERIFIED until the live probe (step 2) confirms the trade
#: screen's feed accepts it and the selection state is set
#: before feeding. The coordinator must not wire the execute
#: path on this sequence alone.
TRADE_CONFIRM_KEYS = ("TRADE_TRADE",)


def describe_trade_screen(focus: str | None,
                          caravan: dict[str, Any] | None = None
                          ) -> str:
    """Name the trade screen's state in one plain line.

    ``focus`` is the focus string; ``caravan`` is a
    :func:`describe_caravan` result or None. Used by the
    journal and by the refusal, so the model sees what the
    screen is, not just that it is blocked.
    """
    info = classify_trade_focus(focus)
    if not info["is_trade_screen"]:
        return info["summary"]
    if caravan is None:
        return info["summary"]
    car = _require_dict(caravan, "caravan")
    return (f"{info['summary']}: {car.get('summary', 'caravan state '
            'unknown')}")


def route_for(focus: str | None, *,
              caravan: dict[str, Any] | None = None,
              offer_approved: bool = False,
              programmatic_route_proven: bool = False,
              seize_requested: bool = False) -> dict[str, Any]:
    """Decide what the harness does about a trade screen.

    ``focus`` is the current focus string. ``caravan`` is a
    :func:`describe_caravan` result (or None when unknown).
    ``offer_approved`` is whether the agent has approved a
    named offer. ``programmatic_route_proven`` is whether the
    live probe (step 2) proved a programmatic route for the
    trade screen — False until the coordinator proves it.
    ``seize_requested`` is whether a seize was asked for.

    Returns ``{"action": ..., "reason": str, ...}`` where
    ``action`` is one of:

    ``"not_trade_screen"``
        The focus is not a trade screen; nothing to route.
    ``"refuse"``
        The screen is named and returned as a failure. Fires
        when a seize is requested (never seized, on any path),
        when no traders are at the depot, when the caravan is
        not at the depot, and when no offer has been approved
        — a game-committing modal is never chosen for the
        player.
    ``"human_confirm"``
        An offer is approved but no programmatic route is
        proven: the harness prepared everything up to the
        screen and hands the final confirm to a human. A
        limitation, not a failure, and never worked around
        with keystrokes.
    ``"execute"``
        An offer is approved, the caravan is at the depot, and
        the programmatic route is proven. Carries
        ``"feed_keys"`` (the candidate confirm keys) and the
        caravan summary. The caller logs the full offer before
        and after feeding.

    The gates are checked in that order: seize first (it is
    refused even with an approved offer), then the depot
    state, then the offer, then the proof.
    """
    offer_approved = _require_bool(offer_approved, "offer_approved")
    programmatic_route_proven = _require_bool(
        programmatic_route_proven, "programmatic_route_proven")
    seize_requested = _require_bool(seize_requested,
                                    "seize_requested")
    if not is_trade_screen(focus):
        return {"action": "not_trade_screen",
                "screen": focus,
                "reason": classify_trade_focus(focus)["summary"]}
    if seize_requested:
        return {"action": "refuse", "screen": focus,
                "reason": "seizing is never done: it makes the "
                          "merchant leave at once, hurts relations, "
                          "and marks the goods"}
    info = classify_trade_focus(focus)
    if info["substate"] == NO_TRADERS_SUBSTATE:
        return {"action": "refuse", "screen": focus,
                "reason": "no traders at the depot; nothing to "
                          "trade with"}
    if caravan is not None:
        car = _require_dict(caravan, "caravan")
        state = car.get("state")
        if state != "at_depot":
            return {"action": "refuse", "screen": focus,
                    "reason": "caravan is not at the depot "
                              f"(state: {state})"}
    if not offer_approved:
        return {"action": "refuse", "screen": focus,
                "reason": "trade screen is game-committing and no "
                          "offer has been approved: named and "
                          "returned as a failure, never chosen for "
                          "the player"}
    if not programmatic_route_proven:
        return {"action": "human_confirm", "screen": focus,
                "reason": "offer approved but no programmatic route "
                          "is proven live: the harness prepared "
                          "everything up to the screen and hands the "
                          "final confirm to a human"}
    return {"action": "execute", "screen": focus,
            "feed_keys": list(TRADE_CONFIRM_KEYS),
            "caravan": (caravan or {}).get("summary"),
            "reason": "offer approved, caravan at the depot, "
                      "programmatic route proven: feed the confirm "
                      "keys and log the full offer before and after"}
