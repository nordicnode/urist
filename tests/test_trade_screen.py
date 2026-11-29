"""Offline tests for trade_screen.py (R2-5).

Pure logic over fabricated focus strings, caravan dumps and
item dicts: no game, no daemon, no RPC. The caravan records
mirror the fields DFHack's caravan.lua uses (see the module
docstring for the field contract); the item dicts mirror the
normalised shape the offer builder must produce.
"""

import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.trade_screen import (
    CARAVAN_DUMP_LUA,
    TRADE_SCREEN_DUMP_LUA,
    classify_trade_focus,
    describe_caravan,
    describe_trade_screen,
    elf_offer_allowed,
    is_trade_screen,
    parse_caravan_dump,
    parse_trade_screen_dump,
    profit_verdict,
    route_for,
    sellable,
)


def _caravan(**over):
    rec = {"id": 0, "entity": 12, "race": "Dwarven",
           "civ_name": "The Mountainhomes",
           "trade_state": "AtDepot", "time_remaining": 36000,
           "flags": {"casualty": False, "hardship": False,
                     "seized": False, "offended": False}}
    rec.update(over)
    return rec


def _item(**over):
    item = {"material": "stone", "category": None,
            "contains_banned": False, "container_material": None,
            "artifact": False, "mandated": False,
            "last_tool": False, "last_seeds": False,
            "stolen": False}
    item.update(over)
    return item


# -- screen detection -----------------------------------------------------

def test_is_trade_screen():
    assert is_trade_screen("tradegoods/NoTraders")
    assert is_trade_screen("tradegoods")
    assert not is_trade_screen("dwarfmode/Default")
    assert not is_trade_screen("topicmeeting")
    assert not is_trade_screen(None)
    assert not is_trade_screen("")


def test_classify_trade_focus_no_traders():
    # The one sub-state attested live (DIALOGS.md).
    info = classify_trade_focus("tradegoods/NoTraders")
    assert info["is_trade_screen"] is True
    assert info["substate"] == "NoTraders"
    assert "no traders" in info["summary"]


def test_classify_trade_focus_unattested_substate_is_named():
    info = classify_trade_focus("tradegoods/SomethingNew")
    assert info["is_trade_screen"] is True
    assert info["substate"] == "SomethingNew"
    assert "unattested" in info["summary"]


def test_classify_trade_focus_non_trade():
    info = classify_trade_focus("dwarfmode/Default")
    assert info["is_trade_screen"] is False
    assert info["substate"] is None


def test_classify_trade_focus_no_focus():
    assert classify_trade_focus(None)["is_trade_screen"] is False
    assert classify_trade_focus("")["is_trade_screen"] is False


# -- caravan naming --------------------------------------------------------

def test_describe_caravan_at_depot():
    car = describe_caravan(_caravan())
    assert car["state"] == "at_depot"
    assert car["race"] == "Dwarven"
    assert car["days_remaining"] == 30  # 36000 // 1200
    assert car["time_remaining_ticks"] == 36000
    assert "at the depot" in car["summary"]
    assert "30 day(s)" in car["summary"]


def test_describe_caravan_states():
    assert describe_caravan(
        _caravan(trade_state="Approaching"))["state"] == "approaching"
    assert describe_caravan(
        _caravan(trade_state="Leaving"))["state"] == "leaving"


def test_describe_caravan_unknown_state_is_named_not_guessed():
    # The full T_trade_state enum is not available locally; an
    # unattested state must come back "unknown" with the raw
    # value kept, never mapped to a guess.
    car = describe_caravan(_caravan(trade_state="Beseiged"))
    assert car["state"] == "unknown"
    assert car["state_raw"] == "Beseiged"
    assert "unknown state" in car["summary"]


def test_describe_caravan_flags_in_summary():
    car = describe_caravan(_caravan(flags={
        "casualty": False, "hardship": True,
        "seized": False, "offended": True}))
    assert car["offended"] is True
    assert car["hardship"] is True
    assert "offended" in car["summary"]


def test_describe_caravan_malformed():
    with pytest.raises(TypeError):
        describe_caravan("not a dict")
    with pytest.raises(TypeError):
        describe_caravan(_caravan(id="0"))
    with pytest.raises(TypeError):
        describe_caravan(_caravan(trade_state=3))
    with pytest.raises(ValueError):
        describe_caravan(_caravan(time_remaining=-1))
    with pytest.raises(TypeError):
        describe_caravan(_caravan(flags={"offended": "yes"}))
    with pytest.raises(TypeError):
        describe_caravan(_caravan(race=None))
    with pytest.raises(TypeError):
        describe_caravan({k: v for k, v in _caravan().items()
                          if k != "flags"})


def test_parse_caravan_dump_list_and_json():
    recs = [_caravan(), _caravan(id=1, race="Elven",
                                 trade_state="Approaching")]
    assert len(parse_caravan_dump(recs)) == 2
    assert len(parse_caravan_dump(json.dumps(recs))) == 2
    assert parse_caravan_dump([]) == []
    assert parse_caravan_dump("[]") == []
    # An empty dict is an empty list: the Lua dump emits an empty
    # table (no JSON array form) when no caravans are on the map
    # (verified live 2026-11-29 — it used to fail every collect).
    assert parse_caravan_dump({}) == []
    assert parse_caravan_dump("{}") == []


def test_parse_caravan_dump_malformed():
    with pytest.raises(ValueError):
        parse_caravan_dump("{not json")
    with pytest.raises(ValueError):
        parse_caravan_dump({"id": 0})
    with pytest.raises(ValueError):
        parse_caravan_dump([_caravan(id="x")])


# -- Lua probes ------------------------------------------------------------

def test_lua_probes_are_present_and_targeted():
    # The probes are string constants the caller runs; they must
    # name what they dump. The caravan dump reads the field
    # caravan.lua uses; the screen dump enumerates the
    # viewscreen's keys instead of assuming a layout.
    assert "df.global.ui.caravans" in CARAVAN_DUMP_LUA
    assert "T_trade_state" in CARAVAN_DUMP_LUA
    assert "tradegoods" in TRADE_SCREEN_DUMP_LUA
    assert "pairs(vs)" in TRADE_SCREEN_DUMP_LUA


def test_parse_trade_screen_dump_trade_screen():
    dump = {"ok": True, "is_trade_screen": True,
            "viewscreen": "viewscreen_tradegoodsst",
            "focus": "tradegoods/NoTraders", "field_count": 3,
            "fields": [{"key": "in_edit", "type": "boolean"},
                       {"key": "trader", "type": "userdata"}],
            "caravans": 1}
    out = parse_trade_screen_dump(dump)
    assert out["is_trade_screen"] is True
    assert out["field_count"] == 3
    assert out["caravans"] == 1
    # The JSON-string form parses the same way.
    assert parse_trade_screen_dump(json.dumps(dump)) == out


def test_parse_trade_screen_dump_not_a_trade_screen():
    dump = {"ok": True, "is_trade_screen": False,
            "viewscreen": "viewscreen_dwarfmodest",
            "focus": "dwarfmode/Default"}
    out = parse_trade_screen_dump(dump)
    assert out["is_trade_screen"] is False
    assert "fields" not in out


def test_parse_trade_screen_dump_malformed():
    with pytest.raises(ValueError):
        parse_trade_screen_dump({"ok": False, "error": "boom"})
    with pytest.raises(ValueError):
        parse_trade_screen_dump("{bad json")
    with pytest.raises(ValueError):
        parse_trade_screen_dump({"ok": True})
    with pytest.raises(ValueError):
        parse_trade_screen_dump(
            {"ok": True, "is_trade_screen": True,
             "viewscreen": "viewscreen_tradegoodsst",
             "focus": "tradegoods", "field_count": 1,
             "fields": [{"key": 5, "type": "boolean"}],
             "caravans": 0})


# -- elf filter ------------------------------------------------------------

@pytest.mark.parametrize("material", [
    "stone", "metal", "green_glass", "ceramic", "gem", "block",
    "plant", "silk", "honey", "mead", "wax", "cheese", "milk",
])
def test_elf_filter_allows_safe_materials(material):
    allowed, _ = elf_offer_allowed(_item(material=material))
    assert allowed is True


@pytest.mark.parametrize("material", [
    "wood", "ash", "potash", "pearlash", "charcoal", "lye",
    "tallow_soap", "clear_glass", "crystal_glass", "bone",
    "shell", "horn", "ivory", "hair", "chitin", "scales",
    "leather", "parchment", "wool", "meat", "fish", "fat",
    "tallow", "eggs", "blood", "corpse",
])
def test_elf_filter_refuses_banned_materials(material):
    allowed, reason = elf_offer_allowed(_item(material=material))
    assert allowed is False
    assert "banned" in reason


def test_elf_filter_refuses_banned_category_and_container():
    allowed, _ = elf_offer_allowed(
        _item(material="stone", category="meat"))
    assert allowed is False
    allowed, reason = elf_offer_allowed(
        _item(material="stone", container_material="wood"))
    assert allowed is False
    assert "container" in reason
    # A banned meal is refused even when its own material is safe.
    allowed, _ = elf_offer_allowed(
        _item(material="meal", contains_banned=True))
    assert allowed is False


def test_elf_filter_fail_closed_on_unknown_material():
    # An unmapped material is never guessed safe: a wrong allow
    # ends the session and can lead to war.
    allowed, reason = elf_offer_allowed(_item(material="unobtanium"))
    assert allowed is False
    assert "not in the known" in reason


def test_elf_filter_malformed():
    with pytest.raises(TypeError):
        elf_offer_allowed("stone")
    with pytest.raises(TypeError):
        elf_offer_allowed(_item(material=5))
    with pytest.raises(TypeError):
        elf_offer_allowed(_item(contains_banned="no"))


# -- never-sell / mandate filter -------------------------------------------

def test_sellable_clean_item():
    assert sellable(_item()) == {"allowed": True, "refusals": []}


@pytest.mark.parametrize("flag,word", [
    ("artifact", "artifact"),
    ("mandated", "mandate"),
    ("last_tool", "last of a needed tool"),
    ("last_seeds", "last seeds"),
    ("stolen", "red-marked"),
])
def test_sellable_refusals(flag, word):
    out = sellable(_item(**{flag: True}))
    assert out["allowed"] is False
    assert any(word in r for r in out["refusals"])


def test_sellable_lists_every_refusal():
    out = sellable(_item(artifact=True, mandated=True, stolen=True))
    assert out["allowed"] is False
    assert len(out["refusals"]) == 3


def test_sellable_elf_filter_only_for_elves():
    wood = _item(material="wood")
    assert sellable(wood, race="elf")["allowed"] is False
    assert sellable(wood, race="dwarf")["allowed"] is True
    assert sellable(wood, race="human")["allowed"] is True
    assert sellable(wood)["allowed"] is True


def test_sellable_malformed():
    with pytest.raises(TypeError):
        sellable("item")
    with pytest.raises(TypeError):
        sellable(_item(artifact="yes"))


# -- profit verdict ----------------------------------------------------------

def test_profit_verdict_accept_at_and_above_50():
    for pct in (50.0, 50, 75, 200):
        out = profit_verdict(pct, True)
        assert out["verdict"] == "accept"
        assert out["color"] == "green"


def test_profit_verdict_reject_below_zero():
    out = profit_verdict(-1, True)
    assert out["verdict"] == "reject"
    assert out["color"] == "red"
    assert "always rejected" in out["reason"]
    out = profit_verdict(-5, False)
    assert out["verdict"] == "reject"
    assert "estimated" in out["reason"]


def test_profit_verdict_uncertain_between_zero_and_50():
    for pct in (0, 0.0, 10, 49.9):
        out = profit_verdict(pct, True)
        assert out["verdict"] == "uncertain"
        assert out["color"] == "yellow"


def test_profit_verdict_malformed():
    with pytest.raises(TypeError):
        profit_verdict("50", True)
    with pytest.raises(TypeError):
        profit_verdict(True, True)
    with pytest.raises(ValueError):
        profit_verdict(math.nan, True)
    with pytest.raises(ValueError):
        profit_verdict(math.inf, True)
    with pytest.raises(TypeError):
        profit_verdict(10, "yes")


# -- screen naming and the route ---------------------------------------------

def test_describe_trade_screen():
    assert describe_trade_screen("dwarfmode/Default") == (
        "not a trade screen (focus 'dwarfmode/Default')")
    assert "no traders" in describe_trade_screen(
        "tradegoods/NoTraders")
    car = describe_caravan(_caravan())
    assert "at the depot" in describe_trade_screen(
        "tradegoods", car)


def test_route_not_a_trade_screen():
    out = route_for("dwarfmode/Default")
    assert out["action"] == "not_trade_screen"


def test_route_seize_is_always_refused():
    # Seizing is never done, even with an approved offer and a
    # proven route.
    out = route_for("tradegoods", offer_approved=True,
                    programmatic_route_proven=True,
                    seize_requested=True)
    assert out["action"] == "refuse"
    assert "seizing" in out["reason"]


def test_route_no_traders_refused():
    out = route_for("tradegoods/NoTraders")
    assert out["action"] == "refuse"
    assert "no traders" in out["reason"]


def test_route_caravan_not_at_depot_refused():
    car = describe_caravan(_caravan(trade_state="Approaching"))
    out = route_for("tradegoods", caravan=car,
                    offer_approved=True,
                    programmatic_route_proven=True)
    assert out["action"] == "refuse"
    assert "not at the depot" in out["reason"]


def test_route_no_approved_offer_refused():
    # A game-committing modal is never chosen for the player.
    out = route_for("tradegoods")
    assert out["action"] == "refuse"
    assert "no offer has been approved" in out["reason"]


def test_route_approved_offer_without_proof_is_human_confirm():
    out = route_for("tradegoods", offer_approved=True)
    assert out["action"] == "human_confirm"
    assert "hands the final confirm to a human" in out["reason"]


def test_route_execute_only_when_proven():
    car = describe_caravan(_caravan())
    out = route_for("tradegoods", caravan=car, offer_approved=True,
                    programmatic_route_proven=True)
    assert out["action"] == "execute"
    assert out["feed_keys"] == ["TRADE_TRADE"]
    assert "at the depot" in (out["caravan"] or "")


def test_route_malformed_flags():
    with pytest.raises(TypeError):
        route_for("tradegoods", offer_approved="yes")
    with pytest.raises(TypeError):
        route_for("tradegoods", programmatic_route_proven=1)
