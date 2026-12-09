"""Caravan-leg trade execution (TRADING.md §2.3, §8.4, §10.1).

The trade-screen work (R2-5) ended at a refusal: the harness named the
screen and handed the decision to a human. This module is the caravan
leg that makes the screen usable: move goods to the depot, request a
trader, enter the screen, pick the goods to sell and to buy, and
confirm the trade.

Every decision here is pure. The caller (``actions.py``) runs the Lua
helper ``act_trade.lua``, whose dump shapes are parsed by the functions
in this module. Nothing in this module touches the game.

The viewscreen fields come from df-structures v0.47.05
(``df.viewscreen.xml``, ``viewscreen_tradegoodsst``): ``has_traders``,
``depot``, ``caravan``, ``entity``, ``trader``, ``broker``,
``trader_items`` / ``broker_items``, ``trader_selected`` /
``broker_selected``, ``trader_count`` / ``broker_count`` and
``trade_reply`` (the accept/refuse enum). Naming convention: the
merchant's goods are the trader side (the "take" side, left pane);
the fort's goods are the broker side (the "offer" side, right pane).

Ground rules carried over from TRADING.md §11:

* Seizing is never done. No function here has a seize path.
* A trade is confirmed only when the caller passes an approved offer,
  and only after the screen's own selection read-back matches that
  offer exactly. Extra selected goods are a refusal, never a silent
  trade of more than was approved.
* The game's own answer (``trade_reply``) decides success. A missing
  or unattested reply is a failure, never an assumed success.
* A failed entry closes the screen it opened, so a refused screen
  never blocks the clock.
"""

from __future__ import annotations

import json
from typing import Any, Optional

#: Plain side name -> the viewscreen list that holds it. The fort's
#: goods are the broker side (offer); the merchant's are the trader
#: side (take).
SIDE_LISTS = {"sell": "broker", "buy": "trader"}

#: The viewscreen's trade_reply values that mean "the trade happened".
#: ``OfferAccepted`` is a GIFT acceptance, not a trade: the harness
#: never gifts, so it is not an acceptance here.
ACCEPTED_REPLIES = frozenset({"TradeAccepted"})

#: What each refusal reply means, in plain words.
REPLY_REASONS = {
    "RefusedLossTooHeavy":
        "the merchant would make too small a profit, and the load is "
        "too heavy",
    "RefusedTooHeavy":
        "the load is over the caravan's weight limit",
    "RefusedLoss":
        "the merchant would lose money on this offer",
    "Counteroffer":
        "the merchant countered; the harness does not haggle (each "
        "counteroffer lowers merchant mood) — change the offer or "
        "walk away",
    "Seizure":
        "the screen is in seizure mode; the harness never seizes",
    "SeizureEmpty":
        "the screen is in seizure mode and there is nothing to seize; "
        "the harness never seizes",
    "EmptyTrade":
        "the offer is empty",
    "HalfEmptyBroker":
        "the fort's side of the offer is empty",
    "HalfEmptyTrader":
        "the merchant's side of the offer is empty",
    "HalfEmptyTraderAlt":
        "the merchant's side of the offer is empty",
    "OffendedBoth":
        "the merchant is offended: a banned item was offered",
    "OffendedAnimal":
        "the merchant is offended: a banned animal product was offered",
    "OffendedPlant":
        "the merchant is offended: a banned plant product was offered",
    "Welcome":
        "the screen is showing its welcome message, not an answer",
    "WelcomeAnnoyed":
        "the screen is showing an annoyed welcome, not an answer",
    "RefusedAnnoyed":
        "the merchant refused while annoyed; relations are damaged",
    "NoCounteroffer":
        "the merchant gave no counteroffer; nothing was agreed",
    "OfferAccepted":
        "the game accepted the selection as a GIFT, not a trade — the "
        "confirm path never offers a gift; investigate before trading "
        "again",
}


# -- strict readers -------------------------------------------------------

def _req_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field} must be a dict, got "
                        f"{type(value).__name__}")
    return value


def _req_list(value: Any, field: str) -> list[Any]:
    # Lua's json.encode writes an EMPTY table as ``{}``, not ``[]``: a
    # live probe of a fort with no depot, caravan or trader arrives as
    # an empty dict. There an empty table is an empty list, so an empty
    # dict reads as one (found live 2026-12-09: the no-depot gate
    # reported "malformed" instead of "no trade depot"). A dict with
    # keys still fails.
    if isinstance(value, dict) and not value:
        return []
    if not isinstance(value, list):
        raise TypeError(f"{field} must be a list, got "
                        f"{type(value).__name__}")
    return value


def _req_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an int, got "
                        f"{type(value).__name__}")
    return value


def _req_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a str, got "
                        f"{type(value).__name__}")
    return value


def _req_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a bool, got "
                        f"{type(value).__name__}")
    return value


def _opt_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _req_int(value, field)


def normalise_items(items: Any) -> list[dict[str, Any]]:
    """Validate a caller's item list into ``[{item_id, count}]``.

    ``items`` is a list of dicts: ``item_id`` (int, the game's item
    id) and an optional ``count`` (int >= 1; omit it to keep the
    game's own quantity for that stack). Duplicate item ids are
    refused: two instructions for one stack would make the final
    selection ambiguous, and the confirm gate could not check it.
    Raises TypeError/ValueError, never guesses.
    """
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for i, raw in enumerate(_req_list(items, "items")):
        rec = _req_dict(raw, f"items[{i}]")
        item_id = _req_int(rec.get("item_id"), f"items[{i}].item_id")
        count = _opt_int(rec.get("count"), f"items[{i}].count")
        if count is not None and count < 1:
            raise ValueError(f"items[{i}].count must be >= 1, "
                             f"got {count}")
        if item_id in seen:
            raise ValueError(f"item #{item_id} is listed twice; give "
                             "one entry per stack")
        seen.add(item_id)
        entry: dict[str, Any] = {"item_id": item_id}
        if count is not None:
            entry["count"] = count
        out.append(entry)
    return out


# -- depot dump ------------------------------------------------------------

def _parse_item_id_list(value: Any, field: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(_req_list(value, field)):
        rec = _req_dict(raw, f"{field}[{i}]")
        out.append({"id": _req_int(rec.get("id"), f"{field}[{i}].id"),
                    "count": _opt_int(rec.get("count"),
                                      f"{field}[{i}].count")})
    return out


def parse_depot_dump(data: Any) -> dict[str, Any]:
    """Public wrapper: malformed input is always a ValueError."""
    try:
        return _parse_depot_dump(data)
    except TypeError as exc:
        raise ValueError(f"depot dump is malformed: {exc}") from exc


def _parse_depot_dump(data: Any) -> dict[str, Any]:
    """Parse the depot/caravan probe into a strict shape.

    ``data`` is ``act_trade.lua``'s ``probe_depot`` result (or a JSON
    string holding one):

    ``{"ok": bool, "depots": [{id, x, y, z, center, accessible,
    trader_requested, anyone_can_trade, times_used?, items: [{id,
    count?}]}], "caravans": [{id, entity, race, civ_name,
    trade_state, time_remaining, merchants: [{unit_id, name,
    at_depot_job}]}], "traders_at_depot": [unit_id]}``

    Malformed input raises ValueError naming the record. A missing
    optional field is kept as None, never guessed.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"depot dump is not valid JSON: {exc}") \
                from exc
    rec = _req_dict(data, "depot dump")
    if not _req_bool(rec.get("ok"), "depot dump ok"):
        raise ValueError("depot dump failed in Lua: "
                         f"{rec.get('error')!r}")
    depots = []
    for i, raw in enumerate(_req_list(rec.get("depots"), "depots")):
        d = _req_dict(raw, f"depots[{i}]")
        center = _req_list(d.get("center"), f"depots[{i}].center")
        if len(center) != 3:
            raise ValueError(f"depots[{i}].center must hold 3 ints")
        times_used = d.get("times_used")
        depots.append({
            "id": _req_int(d.get("id"), f"depots[{i}].id"),
            "x": _req_int(d.get("x"), f"depots[{i}].x"),
            "y": _req_int(d.get("y"), f"depots[{i}].y"),
            "z": _req_int(d.get("z"), f"depots[{i}].z"),
            "center": [_req_int(v, f"depots[{i}].center")
                       for v in center],
            "accessible": _opt_int(d.get("accessible"),
                                   f"depots[{i}].accessible"),
            "time_remaining": _opt_int(d.get("time_remaining"),
                                       f"depots[{i}].time_remaining"),
            "trader_requested": _req_bool(
                d.get("trader_requested"),
                f"depots[{i}].trader_requested"),
            "anyone_can_trade": _req_bool(
                d.get("anyone_can_trade"),
                f"depots[{i}].anyone_can_trade"),
            "times_used": _opt_int(times_used, f"depots[{i}].times_used"),
            "items": _parse_item_id_list(d.get("items"),
                                         f"depots[{i}].items"),
        })
    caravans = []
    for i, raw in enumerate(_req_list(rec.get("caravans"),
                                      "caravans")):
        c = _req_dict(raw, f"caravans[{i}]")
        merchants = []
        for j, m in enumerate(_req_list(c.get("merchants"),
                                        f"caravans[{i}].merchants")):
            m = _req_dict(m, f"caravans[{i}].merchants[{j}]")
            merchants.append({
                "unit_id": _req_int(m.get("unit_id"),
                                    f"caravans[{i}].merchants[{j}]"
                                    ".unit_id"),
                "name": _req_str(m.get("name"),
                                 f"caravans[{i}].merchants[{j}].name"),
                "at_depot_job": _req_bool(
                    m.get("at_depot_job"),
                    f"caravans[{i}].merchants[{j}].at_depot_job"),
            })
        caravans.append({
            "id": _req_int(c.get("id"), f"caravans[{i}].id"),
            "entity": _req_int(c.get("entity"),
                               f"caravans[{i}].entity"),
            "race": _req_str(c.get("race"), f"caravans[{i}].race"),
            "civ_name": _req_str(c.get("civ_name"),
                                 f"caravans[{i}].civ_name"),
            "trade_state": _req_str(c.get("trade_state"),
                                    f"caravans[{i}].trade_state"),
            "time_remaining": _req_int(
                c.get("time_remaining"),
                f"caravans[{i}].time_remaining"),
            "merchants": merchants,
        })
    traders = [_req_int(v, "traders_at_depot")
               for v in _req_list(rec.get("traders_at_depot"),
                                  "traders_at_depot")]
    return {"depots": depots, "caravans": caravans,
            "traders_at_depot": traders}


def _as_depot_dump(value: Any) -> dict[str, Any]:
    """A raw or already-parsed depot dump, parsed.

    The actions parse once (strict) and then hand the parsed dict to
    the planners; a raw helper dict is parsed here. Both shapes are
    accepted, never re-validated into a false failure.
    """
    rec = _req_dict(value, "depot dump")
    if "ok" not in rec and "depots" in rec and "caravans" in rec:
        return rec
    return parse_depot_dump(rec)


def _as_screen(value: Any) -> dict[str, Any]:
    """A raw or already-parsed trade-screen dump, parsed."""
    rec = _req_dict(value, "trade-screen dump")
    if "ok" not in rec and "is_trade_screen" in rec:
        return rec
    return parse_screen_dump(rec)


def the_depot(dump: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Return the one depot, or (None, why not).

    Zero depots and more than one depot are both refused: TRADING.md
    §2.2 says exactly one depot is ever built, and a second one makes
    caravans path to the wrong place. The caller must fix the fort,
    not pick one at random.
    """
    d = _req_dict(dump, "depot dump")
    depots = _req_list(d.get("depots"), "depots")
    if not depots:
        return None, ("no trade depot on the map — build one first "
                      "(build_depot)")
    if len(depots) > 1:
        ids = ", ".join(f"#{x.get('id')}" for x in depots)
        return None, (f"more than one trade depot ({ids}); the game "
                      "paths caravans to one of them unpredictably — "
                      "keep exactly one")
    return _req_dict(depots[0], "depot"), ""


def the_caravan(dump: dict[str, Any]) -> tuple[dict[str, Any] | None,
                                               str]:
    """Return the caravan at the depot, or (None, why not).

    A caravan in any other state (approaching, leaving, unknown) is
    not at the depot yet; the caller waits. Several caravans at once
    is refused by name rather than guessed at.
    """
    d = _req_dict(dump, "depot dump")
    at = [c for c in _req_list(d.get("caravans"), "caravans")
          if isinstance(c, dict) and c.get("trade_state") == "AtDepot"]
    if not at:
        states = ", ".join(
            f"{c.get('civ_name')}: {c.get('trade_state')}"
            for c in d.get("caravans") or [] if isinstance(c, dict))
        return None, ("no caravan at the depot"
                      + (f" ({states})" if states else "")
                      + " — nothing to trade with")
    if len(at) > 1:
        names = ", ".join(str(c.get("civ_name")) for c in at)
        return None, (f"more than one caravan at the depot ({names}); "
                      "refusing to guess which one to trade with")
    return _req_dict(at[0], "caravan"), ""


def describe_depot(depot: dict[str, Any]) -> str:
    """One plain line naming a depot and its trade flags."""
    d = _req_dict(depot, "depot")
    flags = []
    if d.get("trader_requested"):
        flags.append("trader requested")
    if d.get("anyone_can_trade"):
        flags.append("anyone may trade")
    extra = f" ({'; '.join(flags)})" if flags else ""
    return (f"depot #{d.get('id')} at {d.get('center')}, "
            f"{len(d.get('items') or [])} item(s) at the depot{extra}")


# -- screen dump -----------------------------------------------------------

def _parse_side(value: Any, field: str) -> list[dict[str, Any]]:
    out = []
    for i, raw in enumerate(_req_list(value, field)):
        rec = _req_dict(raw, f"{field}[{i}]")
        out.append({"id": _req_int(rec.get("id"), f"{field}[{i}].id"),
                    "count": _opt_int(rec.get("count"),
                                      f"{field}[{i}].count"),
                    "selected": _req_bool(
                        rec.get("selected"),
                        f"{field}[{i}].selected")})
    return out


def parse_screen_dump(data: Any) -> dict[str, Any]:
    """Public wrapper: malformed input is always a ValueError."""
    try:
        return _parse_screen_dump(data)
    except TypeError as exc:
        raise ValueError(f"trade-screen dump is malformed: {exc}") \
            from exc


def _parse_screen_dump(data: Any) -> dict[str, Any]:
    """Parse the trade-screen probe into a strict shape.

    ``data`` is ``act_trade.lua``'s ``probe_screen`` result (or a
    JSON string): ``{"ok", "is_trade_screen", "focus", ...}``. When
    the screen is the trade screen, the record also carries
    ``has_traders``, ``is_unloading``, ``depot_id``, ``caravan_entity``,
    ``trade_state``, ``trader_name``, ``broker_name``, ``trade_reply``,
    ``has_offer``, ``in_right_pane``, ``broker``, ``trader`` and
    ``counteroffer`` (item ids). Malformed input raises ValueError.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"trade-screen dump is not valid JSON: "
                             f"{exc}") from exc
    rec = _req_dict(data, "trade-screen dump")
    if not _req_bool(rec.get("ok"), "trade-screen dump ok"):
        raise ValueError("trade-screen dump failed in Lua: "
                         f"{rec.get('error')!r}")
    out: dict[str, Any] = {
        "is_trade_screen": _req_bool(rec.get("is_trade_screen"),
                                     "is_trade_screen"),
        "focus": _req_str(rec.get("focus"), "focus"),
    }
    if not out["is_trade_screen"]:
        return out
    out.update({
        "has_traders": _req_bool(rec.get("has_traders"), "has_traders"),
        "is_unloading": _req_bool(rec.get("is_unloading"),
                                  "is_unloading"),
        "depot_id": _opt_int(rec.get("depot_id"), "depot_id"),
        "caravan_entity": _opt_int(rec.get("caravan_entity"),
                                   "caravan_entity"),
        "trade_state": rec.get("trade_state"),
        "trader_name": rec.get("trader_name"),
        "broker_name": rec.get("broker_name"),
        "trade_reply": _req_str(rec.get("trade_reply"), "trade_reply"),
        "has_offer": _req_bool(rec.get("has_offer"), "has_offer"),
        "in_right_pane": _req_bool(rec.get("in_right_pane"),
                                   "in_right_pane"),
        "broker": _parse_side(rec.get("broker"), "broker"),
        "trader": _parse_side(rec.get("trader"), "trader"),
        "counteroffer": [_req_int(v, "counteroffer")
                         for v in _req_list(rec.get("counteroffer"),
                                            "counteroffer")],
    })
    return out


def screen_summary(screen: dict[str, Any]) -> str:
    """One plain line naming the screen and its selection."""
    s = _req_dict(screen, "screen")
    if not s.get("is_trade_screen"):
        return f"no trade screen (focus {s.get('focus')!r})"
    sell = sum(1 for i in s.get("broker") or [] if i.get("selected"))
    buy = sum(1 for i in s.get("trader") or [] if i.get("selected"))
    traders = "traders present" if s.get("has_traders") \
        else "no traders"
    return (f"trade screen ({traders}; {sell} to sell, {buy} to buy; "
            f"reply {s.get('trade_reply')})")


# -- plans -----------------------------------------------------------------

def plan_move_goods(dump: Any, items: Any) -> dict[str, Any]:
    """Plan marking goods for hauling to the depot.

    Refusals: no depot, more than one depot, no caravan at the depot,
    an empty item list, a duplicate id, or an item already at the
    depot. Returns ``{"ok", "depot_id", "items", "already_at_depot",
    "refusals"}``; when ``ok`` is False nothing may be written.
    """
    specs = normalise_items(items)
    parsed = _as_depot_dump(dump)
    depot, why = the_depot(parsed)
    refusals: list[str] = []
    if depot is None:
        return {"ok": False, "depot_id": None, "items": [],
                "already_at_depot": [], "refusals": [why]}
    caravan, why = the_caravan(parsed)
    if caravan is None:
        refusals.append(why)
    if not specs:
        refusals.append("no items named to move; give at least one "
                        "item id")
    have = {i["id"] for i in depot.get("items") or []}
    already = [spec["item_id"] for spec in specs
               if spec["item_id"] in have]
    if already:
        refusals.append(
            "already at the depot: "
            + ", ".join(f"#{i}" for i in already))
    return {"ok": not refusals, "depot_id": depot.get("id"),
            "items": specs, "already_at_depot": already,
            "caravan": (caravan or {}).get("civ_name"),
            "refusals": refusals}


def plan_selection(screen: Any, side: Any, items: Any) -> dict[str, Any]:
    """Plan selecting goods on one side of the trade screen.

    ``side`` is ``"sell"`` (the fort's goods, the broker list) or
    ``"buy"`` (the merchant's goods, the trader list). An item whose
    id is not on that side is refused by name — wrong-side ids are a
    common mistake and would otherwise select nothing silently.
    Returns ``{"ok", "side", "list", "items", "missing", "refusals"}``.
    """
    if side not in SIDE_LISTS:
        raise ValueError(f"unknown side {side!r} (use 'sell' or 'buy')")
    specs = normalise_items(items)
    s = _as_screen(screen)
    if not s.get("is_trade_screen"):
        return {"ok": False, "side": side, "list": SIDE_LISTS[side],
                "items": specs, "missing": [],
                "refusals": [
                    f"the trade screen is not open (focus "
                    f"{s.get('focus')!r}); call trade_enter first"]}
    if not s.get("has_traders"):
        return {"ok": False, "side": side, "list": SIDE_LISTS[side],
                "items": specs, "missing": [],
                "refusals": ["no traders are at the depot"]}
    want = SIDE_LISTS[side]
    ids = {i["id"] for i in s.get(want) or []}
    missing = [spec["item_id"] for spec in specs
               if spec["item_id"] not in ids]
    refusals = [f"item #{i} is not on the {side} list ({want} side)"
                for i in missing]
    if not specs:
        refusals.append("no items named; give at least one item id")
    return {"ok": not refusals, "side": side, "list": want,
            "items": specs, "missing": missing, "refusals": refusals}


def selection_matches(screen: Any, sell: Any = None,
                      buy: Any = None) -> dict[str, Any]:
    """Does the screen's own selection match the approved offer?

    ``sell`` and ``buy`` are item lists in the :func:`normalise_items`
    shape (None means "nothing on that side"). The check is exact on
    the set of selected ids (an extra selected stack would trade more
    than approved) and requires each requested count. Returns
    ``{"ok", "mismatches", "sell_selected", "buy_selected"}``.
    """
    s = _as_screen(screen)
    if not s.get("is_trade_screen"):
        return {"ok": False, "mismatches": ["the trade screen is not "
                                            "open"],
                "sell_selected": [], "buy_selected": []}
    sell_specs = normalise_items(sell or [])
    buy_specs = normalise_items(buy or [])
    mismatches: list[str] = []

    def _check(side: str, list_name: str,
               specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = s.get(list_name) or []
        by_id = {r["id"]: r for r in rows}
        selected = [r for r in rows if r.get("selected")]
        wanted = {spec["item_id"]: spec for spec in specs}
        for item_id, spec in wanted.items():
            row = by_id.get(item_id)
            if row is None:
                mismatches.append(f"item #{item_id} is not on the "
                                  f"{side} list")
                continue
            if not row.get("selected"):
                mismatches.append(f"item #{item_id} is not selected")
                continue
            count = row.get("count")
            if not isinstance(count, int) or count < 1:
                mismatches.append(
                    f"item #{item_id} is selected but the game shows "
                    f"count {count!r}")
                continue
            want = spec.get("count")
            if want is not None and count < want:
                mismatches.append(
                    f"item #{item_id} is selected {count}, less than "
                    f"the approved {want}")
        for row in selected:
            if row["id"] not in wanted:
                mismatches.append(
                    f"item #{row['id']} is selected but is not in the "
                    f"approved offer")
        return selected

    sell_selected = _check("sell", "broker", sell_specs)
    buy_selected = _check("buy", "trader", buy_specs)
    return {"ok": not mismatches, "mismatches": mismatches,
            "sell_selected": sell_selected,
            "buy_selected": buy_selected}


def reply_verdict(reply: Any) -> dict[str, Any]:
    """Judge the viewscreen's ``trade_reply``.

    Returns ``{"accepted": bool, "reply": str, "reason": str}``. Only
    ``TradeAccepted`` is an accepted trade. An unknown reply is a
    refusal with the raw value kept — never a guess that it worked.
    """
    name = _req_str(reply, "trade_reply")
    if name in ACCEPTED_REPLIES:
        return {"accepted": True, "reply": name,
                "reason": "the game accepted the trade"}
    reason = REPLY_REASONS.get(name)
    if reason is None:
        reason = (f"the game gave an unattested reply {name!r}; "
                  "treating it as a refusal until a live probe names it")
    return {"accepted": False, "reply": name, "reason": reason}


#: Sentinel for "the item id was absent" versus "the id is present but
#: its count could not be read" (None). The two are different answers:
#: absent means zero, unreadable means the quantity is unproven.
_MISSING = object()


def _depot_counts(items: Any, field: str) -> dict[int, Optional[int]]:
    """Item id -> stack count from a depot item list.

    Entries are the depot dump's ``{"id": int, "count": int | None}``
    or a plan's ``{"item_id": int, "count": ...}``. ``count`` is
    optional because a read-back may not give it; None means "the
    game did not say" and :func:`effect_verdict` refuses instead of
    treating it as zero.
    """
    out: dict[int, Optional[int]] = {}
    for i, raw in enumerate(_req_list(items, field)):
        rec = _req_dict(raw, f"{field}[{i}]")
        raw_id = rec["id"] if "id" in rec else rec.get("item_id")
        item_id = _req_int(raw_id, f"{field}[{i}].id")
        out[item_id] = _opt_int(rec.get("count"), f"{field}[{i}].count")
    return out


def effect_verdict(before: Any, after: Any, sell: Any = None,
                   buy: Any = None) -> dict[str, Any]:
    """Did the trade move the approved quantities, both ways?

    ``before`` and ``after`` are the depot's item lists
    (``{"id", "count"}``) read before and after the confirm; ``sell``
    and ``buy`` are the approved offer in :func:`normalise_items`
    shape.

    Sold goods: the depot's count must fall by at least the approved
    quantity. A partly sold stack may stay in the depot with less —
    the old check demanded the whole stack vanish, which is wrong for
    a count sale. Bought goods: the depot's count must rise by at
    least the approved quantity (absent before is zero; bought goods
    land in the depot).

    A count the read-back does not give is a refusal, never an
    assumption: without the numbers the trade is not proven. Returns
    ``{"ok", "mismatches", "sold", "bought", "reason"}``; the rows
    carry before, after, wanted and moved per item.
    """
    before_counts = _depot_counts(before, "before")
    after_counts = _depot_counts(after, "after")
    mismatches: list[str] = []
    sold_rows: list[dict[str, Any]] = []
    bought_rows: list[dict[str, Any]] = []

    for spec in normalise_items(sell or []):
        item_id = spec["item_id"]
        wanted = spec.get("count", 1)
        before_raw = before_counts.get(item_id, _MISSING)
        after_raw = after_counts.get(item_id, _MISSING)
        before_n = None if before_raw is _MISSING else before_raw
        after_n = None if after_raw is _MISSING else after_raw
        moved: Optional[int] = None
        ok = False
        if before_raw is _MISSING:
            mismatches.append(
                f"sold item #{item_id} is not in the depot read-back "
                "before the trade")
        elif before_n is None:
            mismatches.append(
                f"the depot read-back gives no count for sold item "
                f"#{item_id} before the trade, so the quantity cannot "
                "be verified")
        elif after_raw is not _MISSING and after_n is None:
            mismatches.append(
                f"the depot read-back gives no count for sold item "
                f"#{item_id} after the trade, so the quantity cannot "
                "be verified")
        else:
            after_count = 0 if after_raw is _MISSING else after_n
            assert before_n is not None and after_count is not None
            moved = before_n - after_count
            ok = moved >= wanted
            if not ok:
                mismatches.append(
                    f"sold item #{item_id} left {moved}, less than the "
                    f"approved {wanted}")
        sold_rows.append({
            "item_id": item_id, "wanted": wanted,
            "before": before_n,
            "after": 0 if after_raw is _MISSING else after_n,
            "moved": moved, "ok": ok})

    for spec in normalise_items(buy or []):
        item_id = spec["item_id"]
        wanted = spec.get("count", 1)
        before_raw = before_counts.get(item_id, _MISSING)
        after_raw = after_counts.get(item_id, _MISSING)
        before_n = 0 if before_raw is _MISSING else before_raw
        after_n = None if after_raw is _MISSING else after_raw
        gained: Optional[int] = None
        ok = False
        if before_raw is not _MISSING and before_n is None:
            mismatches.append(
                f"the depot read-back gives no count for bought item "
                f"#{item_id} before the trade, so the quantity cannot "
                "be verified")
        elif after_raw is _MISSING:
            mismatches.append(
                f"bought item #{item_id} did not arrive at the depot")
        elif after_n is None:
            mismatches.append(
                f"the depot read-back gives no count for bought item "
                f"#{item_id} after the trade, so the quantity cannot "
                "be verified")
        else:
            assert before_n is not None
            gained = after_n - before_n
            ok = gained >= wanted
            if not ok:
                mismatches.append(
                    f"bought item #{item_id} gained {gained}, less than "
                    f"the approved {wanted}")
        bought_rows.append({
            "item_id": item_id, "wanted": wanted,
            "before": before_n, "after": after_n,
            "gained": gained, "ok": ok})

    return {"ok": not mismatches, "mismatches": mismatches,
            "sold": sold_rows, "bought": bought_rows,
            "reason": ("; ".join(mismatches) if mismatches else
                       f"the approved quantities moved: "
                       f"{len(sold_rows)} sold, {len(bought_rows)} "
                       "bought")}
