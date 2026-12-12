"""Offline tests for the caravan-leg trade feature (TRADING.md §2.3).

Two layers, no game and no daemon:

* ``trade_caravan`` is pure: fabricated depot dumps, screen dumps and
  item lists exercise every plan, gate and verdict, including the
  failure shapes the live game produces.
* The six actions in ``actions.py`` drive a scripted fake client: each
  test feeds the helper responses the real ``act_trade.lua`` would
  return, and checks the action's verdict, its reason and whether the
  helper was called at all (a refused gate must not touch the game).

The helper's Lua is checked by name only (it cannot run here; the live
steps are in proof/trade-caravan-leg/PROOF.md).
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.trade_caravan import (  # noqa: E402
    effect_verdict,
    normalise_items,
    parse_depot_dump,
    parse_screen_dump,
    plan_move_goods,
    plan_selection,
    reply_verdict,
    selection_matches,
    the_caravan,
    the_depot,
)

LUA = Path(__file__).resolve().parent.parent / "src" / \
    "dfagent_harness" / "lua" / "act_trade.lua"


# -- builders --------------------------------------------------------------

def _depot(**over):
    d = {"id": 10, "x": 112, "y": 101, "z": 175,
         "center": [114, 103, 175], "accessible": 3,
         "trader_requested": False, "anyone_can_trade": False,
         "times_used": None, "items": []}
    d.update(over)
    return d


def _caravan(**over):
    c = {"id": 0, "entity": 12, "race": "Dwarven",
         "civ_name": "The Mountainhomes", "trade_state": "AtDepot",
         "time_remaining": 36000,
         "merchants": [{"unit_id": 5407, "name": "As",
                        "at_depot": True}]}
    c.update(over)
    return c


def _depot_dump(depots=None, caravans=None, traders=None):
    return {"ok": True,
            "depots": [_depot()] if depots is None else depots,
            "caravans": [_caravan()] if caravans is None
            else caravans,
            "traders_at_depot": [5407] if traders is None else traders}


def _screen(broker=None, trader=None, reply="Welcome", **over):
    s = {"ok": True, "is_trade_screen": True,
         "focus": "tradegoods/Trading", "has_traders": True,
         "is_unloading": False, "depot_id": 10,
         "caravan_entity": 12, "trade_state": "AtDepot",
         "trader_name": "Urist", "broker_name": "As",
         "trade_reply": reply, "has_offer": False,
         "in_right_pane": True,
         "broker": broker if broker is not None
         else [{"id": 4717, "count": 1, "selected": False}],
         "trader": trader if trader is not None
         else [{"id": 9001, "count": 5, "selected": False}],
         "counteroffer": []}
    s.update(over)
    return s


class FakeTrade:
    """A client that returns scripted helper responses, in order."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0
        self.paused = True

    def call(self, method, msg, _out):
        # Pause reads/writes (the trade settle unpauses to let a
        # fed screen transition process, live-verified shape).
        if method == "SetPauseState":
            self.paused = bool(msg.Value)
            return None, ""
        if method == "GetPauseState":
            return type("S", (), {"Value": self.paused})(), ""
        raise AssertionError(f"unexpected call {method}")

    def run_lua_json(self, code, timeout=None):
        self.calls += 1
        if not self.responses:
            raise AssertionError("unexpected helper call")
        return self.responses.pop(0)


# -- pure: item specs ------------------------------------------------------

class TestItems(unittest.TestCase):

    def test_valid(self):
        assert normalise_items([{"item_id": 4717}]) == [
            {"item_id": 4717}]
        assert normalise_items([{"item_id": 1, "count": 5}]) == [
            {"item_id": 1, "count": 5}]

    def test_malformed(self):
        with pytest.raises(TypeError):
            normalise_items("4717")
        with pytest.raises(TypeError):
            normalise_items([4717])
        with pytest.raises(TypeError):
            normalise_items([{"item_id": "4717"}])
        with pytest.raises(ValueError):
            normalise_items([{"item_id": 1, "count": 0}])
        with pytest.raises(ValueError):
            normalise_items([{"item_id": 1}, {"item_id": 1}])
        with pytest.raises(TypeError):
            normalise_items([{"item_id": True}])


# -- pure: depot dump ------------------------------------------------------

class TestDepotDump(unittest.TestCase):

    def test_parses_one_depot_and_caravan(self):
        dump = parse_depot_dump(_depot_dump())
        assert dump["depots"][0]["id"] == 10
        assert dump["depots"][0]["center"] == [114, 103, 175]
        assert dump["caravans"][0]["trade_state"] == "AtDepot"
        assert dump["traders_at_depot"] == [5407]

    def test_accepts_a_json_string(self):
        import json
        assert parse_depot_dump(json.dumps(_depot_dump()))["depots"]

    def test_empty_lists_arrive_as_empty_objects(self):
        # act_trade.lua's json.encode writes an empty Lua table as {}, so
        # a real fort with no depot reads as {"depots": {}} — an empty
        # list, not malformed input (seen live 2026-12-09).
        dump = parse_depot_dump({"ok": True, "depots": {},
                                 "caravans": {}, "traders_at_depot": {}})
        assert dump["depots"] == []
        assert dump["caravans"] == []
        assert dump["traders_at_depot"] == []
        assert the_depot(dump)[0] is None
        with pytest.raises(ValueError):
            parse_depot_dump({"ok": True, "depots": {"a": 1},
                              "caravans": [], "traders_at_depot": []})

    def test_malformed(self):
        with pytest.raises(ValueError):
            parse_depot_dump("{bad json")
        with pytest.raises(ValueError):
            parse_depot_dump({"ok": True})
        with pytest.raises(ValueError):
            parse_depot_dump(_depot_dump(
                depots=[_depot(center=[1, 2])]))
        with pytest.raises(ValueError):
            parse_depot_dump(_depot_dump(
                depots=[_depot(trader_requested="yes")]))

    def test_the_depot_refuses_none_and_many(self):
        depot, why = the_depot(parse_depot_dump(_depot_dump(depots=[])))
        assert depot is None and "no trade depot" in why
        depot, why = the_depot(parse_depot_dump(_depot_dump(
            depots=[_depot(), _depot(id=11)])))
        assert depot is None and "more than one" in why
        depot, why = the_depot(parse_depot_dump(_depot_dump()))
        assert depot["id"] == 10 and why == ""

    def test_the_caravan_names_other_states(self):
        car, why = the_caravan(parse_depot_dump(_depot_dump(
            caravans=[_caravan(trade_state="Approaching")])))
        assert car is None
        assert "no caravan at the depot" in why
        assert "Approaching" in why
        car, why = the_caravan(parse_depot_dump(_depot_dump()))
        assert car["trade_state"] == "AtDepot"

    def test_two_caravans_at_depot_refused(self):
        car, why = the_caravan(parse_depot_dump(_depot_dump(
            caravans=[_caravan(), _caravan(id=1, civ_name="Others")])))
        assert car is None and "more than one" in why


# -- pure: move goods ------------------------------------------------------

class TestMoveGoodsPlan(unittest.TestCase):

    def test_ok(self):
        plan = plan_move_goods(_depot_dump(), [{"item_id": 4717}])
        assert plan["ok"] is True
        assert plan["depot_id"] == 10

    def test_no_depot(self):
        plan = plan_move_goods(_depot_dump(depots=[]),
                               [{"item_id": 4717}])
        assert plan["ok"] is False
        assert "no trade depot" in plan["refusals"][0]

    def test_no_caravan(self):
        plan = plan_move_goods(_depot_dump(caravans=[]),
                               [{"item_id": 4717}])
        assert plan["ok"] is False
        assert any("no caravan" in r for r in plan["refusals"])

    def test_already_at_depot(self):
        plan = plan_move_goods(
            _depot_dump(depots=[_depot(items=[{"id": 4717}])]),
            [{"item_id": 4717}])
        assert plan["ok"] is False
        assert plan["already_at_depot"] == [4717]
        assert any("already at the depot" in r
                   for r in plan["refusals"])

    def test_empty_list(self):
        plan = plan_move_goods(_depot_dump(), [])
        assert plan["ok"] is False


# -- pure: screen dump and selection ---------------------------------------

class TestScreenAndSelection(unittest.TestCase):

    def test_parses_a_screen(self):
        s = parse_screen_dump(_screen())
        assert s["is_trade_screen"] is True
        assert s["has_traders"] is True
        assert s["broker"][0]["id"] == 4717
        assert s["trade_reply"] == "Welcome"

    def test_not_a_screen(self):
        s = parse_screen_dump({"ok": True, "is_trade_screen": False,
                               "focus": "dwarfmode/Default"})
        assert s["is_trade_screen"] is False
        assert "broker" not in s

    def test_malformed(self):
        with pytest.raises(ValueError):
            parse_screen_dump({"ok": True, "is_trade_screen": True})
        with pytest.raises(ValueError):
            parse_screen_dump("{bad json")
        with pytest.raises(ValueError):
            parse_screen_dump({"ok": False, "error": "boom"})

    def test_plan_selection_wrong_side_is_named(self):
        plan = plan_selection(_screen(), "sell", [{"item_id": 9001}])
        assert plan["ok"] is False
        assert plan["missing"] == [9001]
        assert any("not on the sell list" in r
                   for r in plan["refusals"])

    def test_plan_selection_screen_not_open(self):
        plan = plan_selection(
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"}, "sell", [{"item_id": 1}])
        assert plan["ok"] is False
        assert any("not open" in r for r in plan["refusals"])

    def test_plan_selection_no_traders(self):
        plan = plan_selection(_screen(has_traders=False), "buy",
                              [{"item_id": 9001}])
        assert plan["ok"] is False
        assert any("no traders" in r for r in plan["refusals"])

    def test_plan_selection_ok_on_each_side(self):
        assert plan_selection(_screen(), "sell",
                              [{"item_id": 4717}])["ok"] is True
        assert plan_selection(_screen(), "buy",
                              [{"item_id": 9001}])["ok"] is True

    def test_selection_matches_exact(self):
        s = _screen(broker=[{"id": 4717, "count": 1,
                             "selected": True}],
                    trader=[{"id": 9001, "count": 5,
                             "selected": True}])
        out = selection_matches(s, [{"item_id": 4717}],
                               [{"item_id": 9001, "count": 5}])
        assert out["ok"] is True

    def test_selection_matches_reports_every_gap(self):
        s = _screen(broker=[{"id": 4717, "count": 1,
                             "selected": False},
                            {"id": 4718, "count": 1,
                             "selected": True}],
                    trader=[{"id": 9001, "count": 5,
                             "selected": True}])
        out = selection_matches(s, [{"item_id": 4717}],
                               [{"item_id": 9001}])
        assert out["ok"] is False
        assert any("not selected" in m for m in out["mismatches"])
        assert any("not in the approved offer" in m
                   for m in out["mismatches"])

    def test_selection_matches_count_and_zero(self):
        s = _screen(broker=[{"id": 4717, "count": 2,
                             "selected": True}])
        out = selection_matches(s, [{"item_id": 4717, "count": 5}],
                               [])
        assert out["ok"] is False
        assert any("not the approved" in m
                   for m in out["mismatches"])
        # A zero count is not a stack: the dump is malformed, and
        # the refusal names it instead of reading it as a selection.
        s = _screen(broker=[{"id": 4717, "count": 0,
                             "selected": True}])
        with pytest.raises(ValueError, match="count must be >= 1"):
            selection_matches(s, [{"item_id": 4717}], [])


# -- pure: verdicts --------------------------------------------------------

class TestVerdicts(unittest.TestCase):

    def test_only_trade_accepted_is_a_trade(self):
        assert reply_verdict("TradeAccepted")["accepted"] is True
        gift = reply_verdict("OfferAccepted")
        assert gift["accepted"] is False
        assert "GIFT" in gift["reason"]

    def test_refusals_are_named(self):
        for reply, word in (
                ("RefusedLoss", "lose money"),
                ("RefusedTooHeavy", "weight limit"),
                ("RefusedLossTooHeavy", "too small a profit"),
                ("Counteroffer", "does not haggle"),
                ("EmptyTrade", "empty"),
                ("HalfEmptyBroker", "fort's side"),
                ("OffendedBoth", "offended"),
                ("Seizure", "never seizes")):
            out = reply_verdict(reply)
            assert out["accepted"] is False, reply
            assert word in out["reason"], reply

    def test_unknown_reply_is_a_refusal_not_a_guess(self):
        out = reply_verdict("Result17")
        assert out["accepted"] is False
        assert "unattested" in out["reason"]
        assert "Result17" in out["reason"]

    def test_effect_sold_and_bought_quantities(self):
        out = effect_verdict(
            [{"id": 4717, "count": 5}],
            [{"id": 4717, "count": 3},
             {"id": 9001, "count": 5}],
            [{"item_id": 4717, "count": 2}],
            [{"item_id": 9001, "count": 5}])
        assert out["ok"] is True
        assert out["sold"][0]["moved"] == 2
        assert out["bought"][0]["gained"] == 5

    def test_effect_a_partly_sold_stack_may_stay(self):
        # The old check demanded the whole id vanish; a count sale
        # leaves the rest of the stack in the depot.
        out = effect_verdict([{"id": 4717, "count": 5}],
                             [{"id": 4717, "count": 4}],
                             [{"item_id": 4717}])
        assert out["ok"] is True
        assert out["sold"][0]["after"] == 4

    def test_effect_short_sale_is_named(self):
        out = effect_verdict([{"id": 4717, "count": 5}],
                             [{"id": 4717, "count": 4}],
                             [{"item_id": 4717, "count": 2}])
        assert out["ok"] is False
        assert "left 1, not the approved 2" in out["reason"]

    def test_effect_sold_goods_still_there(self):
        out = effect_verdict([{"id": 4717, "count": 1}],
                             [{"id": 4717, "count": 1}],
                             [{"item_id": 4717}])
        assert out["ok"] is False
        assert "left 0" in out["reason"]

    def test_effect_sold_item_missing_before(self):
        out = effect_verdict([], [{"id": 4717, "count": 1}],
                             [{"item_id": 4717}])
        assert out["ok"] is False
        assert "not in the depot read-back before" in out["reason"]

    def test_effect_bought_item_must_arrive(self):
        out = effect_verdict([], [], [], [{"item_id": 9001}])
        assert out["ok"] is False
        assert "did not arrive at the depot" in out["reason"]

    def test_effect_short_buy_is_named(self):
        out = effect_verdict([{"id": 9001, "count": 2}],
                             [{"id": 9001, "count": 4}],
                             [], [{"item_id": 9001, "count": 5}])
        assert out["ok"] is False
        assert "gained 2, not the approved 5" in out["reason"]

    def test_effect_an_unread_count_is_a_refusal(self):
        # No count means the quantity is unproven; never treat it as
        # zero or as a pass.
        out = effect_verdict([{"id": 4717, "count": None}],
                             [{"id": 9001, "count": 1}],
                             [{"item_id": 4717}], [{"item_id": 9001}])
        assert out["ok"] is False
        assert "no count for sold item #4717" in out["reason"]
        assert "cannot be verified" in out["reason"]
        out = effect_verdict([], [{"id": 9001, "count": None}],
                             [], [{"item_id": 9001}])
        assert out["ok"] is False
        assert "no count for bought item #9001" in out["reason"]


# -- the Lua helper --------------------------------------------------------

class TestLuaHelper(unittest.TestCase):

    def test_hardening_tokens(self):
        # The Lua cannot run offline; pin the mechanisms the critic
        # round added so a later edit cannot silently drop them.
        src = LUA.read_text()
        for token in (
                "rolled back", "removeJob", "valid_id",
                "cursor did not move", "buildjob",
                "tradeability could not be",
                "could not read the items of depot",
                "m.entity == car.entity",
                "has_offer is unreadable",
                "nothing is selected on either side",
                "PARAMS.broker_only must be a boolean",
                "PARAMS.mode must be",
                "exceeds its stack"):
            assert token in src, token
        # The old silent defaults must not come back.
        assert "depot_items(b) or {}" not in src
        assert "vs.has_offer ~= 0" not in src


    def test_names_the_real_structures_and_the_recipe(self):
        src = LUA.read_text()
        for token in (
                "viewscreen_tradegoodsst.T_trade_reply",
                "broker_items", "broker_selected", "broker_count",
                "trader_items", "trader_selected", "trader_count",
                "BringItemToDepot",
                "df.job_item_ref.T_role.Hauled",
                "general_ref_building_holderst",
                "trade_flags.trader_requested",
                "trade_flags.anyone_can_trade",
                "require('gui').simulateInput",
                "BUILDJOB_DEPOT_TRADE", "TRADE_TRADE",
                "getStackSize"):
            assert token in src, token

    def test_every_op_is_dispatched(self):
        src = LUA.read_text()
        for op in ("probe_depot", "probe_screen", "enter", "leave",
                   "select", "confirm", "move_goods",
                   "request_trader"):
            assert f'op == "{op}"' in src, op

    def test_never_seizes_or_gifts(self):
        src = LUA.read_text()
        assert "TRADE_SEIZE" not in src
        assert "TRADE_OFFER" not in src

    def test_returned_lists_are_dfh_arr_wrapped(self):
        # Live-found 2026-12-11: the harness JSON encoder only
        # encodes dfh_arr()-wrapped tables as arrays; plain tables
        # arrived as {"1": ...} dicts and parse_depot_dump refused
        # a real depot. Every list the helper returns must wrap.
        src = LUA.read_text()
        for token in ("depots = dfh_arr()", "caravans = dfh_arr()",
                      "traders_at_depot = dfh_arr()",
                      "center = dfh_arr({x, y, z})",
                      "local rows = dfh_arr()",
                      "local counter = dfh_arr()",
                      "local jobs = dfh_arr()",
                      "local written = dfh_arr()"):
            assert token in src, token

    def test_live_verified_field_names(self):
        # Live-found 2026-12-11 against a real caravan: caravan_state
        # has no id (identity is the ui.caravans index) and
        # unit_flags1 has no dead field (isDead is the API).
        src = LUA.read_text()
        assert "car.id" not in src
        assert "id = car_idx" in src
        assert "flags1.dead" not in src
        assert "dfhack.units.isDead(u)" in src
        # simulateInput is require('gui'), not dfhack.gui
        # (live-verified 2026-12-12: enter died on a nil call).
        assert "dfhack.gui.simulateInput" not in src
        assert "require('gui').simulateInput" in src
        # The q menu key is D_BUILDJOB; plain BUILDJOB is not an
        # interface_key (live-verified 2026-12-12).
        assert '"D_BUILDJOB"' in src
        assert '"BUILDJOB"' not in src
        assert "revealInDwarfmodeMap" in src
        assert '"QueryBuilding"' in src


# -- actions ---------------------------------------------------------------

class TestTradeActions(unittest.TestCase):

    def _jobs(self, job_ids, jtype="BringItemToDepot"):
        return {"list": [{"id": i, "type": jtype} for i in job_ids]}

    def test_enter_success(self):
        client = FakeTrade(_depot_dump(),
                           {"ok": True, "screen": _screen()})
        with mock.patch.object(actions, "_read_section"):
            out = actions.trade_enter(client)
        assert out.ok is True
        assert out.action == "trade_enter"
        assert "trade screen open" in out.reason
        assert client.calls == 2

    def test_enter_no_caravan(self):
        client = FakeTrade(_depot_dump(caravans=[]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert caught.value.kind == "precondition"
        assert "no caravan at the depot" in caught.value.reason
        assert client.calls == 1

    def test_enter_no_trader(self):
        client = FakeTrade(_depot_dump(traders=[]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert caught.value.kind == "precondition"
        assert "no trader is at depot #10" in caught.value.reason
        assert "trade_request_trader" in caught.value.reason
        assert client.calls == 1

    def test_enter_refused_by_another_screen(self):
        client = FakeTrade(_depot_dump(), {
            "ok": False, "kind": "precondition",
            "error": "another screen is up (topicmeeting); close it "
                     "before entering the trade screen"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert caught.value.kind == "precondition"
        assert "another screen is up" in caught.value.reason

    def test_enter_screen_does_not_open(self):
        client = FakeTrade(_depot_dump(), {
            "ok": False, "kind": "verification",
            "error": "the trade screen did not open (focus "
                     "buildjob/Depot)"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert caught.value.kind == "verification"
        assert "did not open" in caught.value.reason

    def test_enter_opened_without_traders(self):
        client = FakeTrade(_depot_dump(), {
            "ok": False, "kind": "precondition",
            "error": "the trade screen opened with no traders at the "
                     "depot"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert caught.value.kind == "precondition"
        assert "no traders" in caught.value.reason

    def test_move_goods_success(self):
        client = FakeTrade(_depot_dump(), {
            "ok": True, "depot_id": 10, "center": [114, 103, 175],
            "jobs": [{"item_id": 4717, "job_id": 900}]})
        with mock.patch.object(actions, "_read_section",
                               return_value=self._jobs([900])):
            out = actions.trade_move_goods(
                client, [{"item_id": 4717}])
        assert out.ok is True
        assert "marked 1 item(s)" in out.reason
        assert out.after["jobs"] == [900]

    def test_move_goods_jobs_not_created(self):
        client = FakeTrade(_depot_dump(), {
            "ok": True, "depot_id": 10, "center": [114, 103, 175],
            "jobs": [{"item_id": 4717, "job_id": 900}]})
        with mock.patch.object(actions, "_read_section",
                               return_value={"list": []}):
            with pytest.raises(actions._Fail) as caught:
                actions.trade_move_goods(
                    client, [{"item_id": 4717}])
        assert caught.value.kind == "verification"
        assert "0 of 1" in caught.value.reason

    def test_move_goods_already_at_depot_never_writes(self):
        client = FakeTrade(_depot_dump(
            depots=[_depot(items=[{"id": 4717}])]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_move_goods(client, [{"item_id": 4717}])
        assert caught.value.kind == "precondition"
        assert "already at the depot" in caught.value.reason
        assert client.calls == 1

    def test_move_goods_refused_by_game_before_writing(self):
        client = FakeTrade(_depot_dump(), {
            "ok": False, "kind": "precondition",
            "error": "cannot move goods to the depot: #4717 (forbidden)"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_move_goods(client, [{"item_id": 4717}])
        assert caught.value.kind == "precondition"
        assert "forbidden" in caught.value.reason

    def test_request_trader_success(self):
        client = FakeTrade(_depot_dump(), {
            "ok": True, "depot_id": 10, "trader_requested": True,
            "anyone_can_trade": False})
        out = actions.trade_request_trader(client)
        assert out.ok is True
        assert out.after["trader_requested"] is True
        assert "a dwarf must still walk there" in out.reason

    def test_request_trader_flag_did_not_take(self):
        client = FakeTrade(_depot_dump(), {
            "ok": True, "depot_id": 10, "trader_requested": False,
            "anyone_can_trade": False})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_request_trader(client)
        assert caught.value.kind == "verification"
        assert "did not read back" in caught.value.reason

    def test_request_trader_no_depot(self):
        client = FakeTrade(_depot_dump(depots=[]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_request_trader(client)
        assert caught.value.kind == "precondition"
        assert "no trade depot" in caught.value.reason

    def test_sell_success(self):
        client = FakeTrade(_screen(), {
            "ok": True, "written": [4717],
            "screen": _screen(
                broker=[{"id": 4717, "count": 1,
                         "selected": True}])})
        out = actions.trade_sell(client, [{"item_id": 4717}])
        assert out.ok is True
        assert out.action == "trade_sell"

    def test_sell_wrong_id_never_writes(self):
        client = FakeTrade(_screen())
        with pytest.raises(actions._Fail) as caught:
            actions.trade_sell(client, [{"item_id": 9001}])
        assert caught.value.kind == "precondition"
        assert "not on the sell list" in caught.value.reason
        assert client.calls == 1

    def test_sell_selection_did_not_take(self):
        client = FakeTrade(_screen(), {
            "ok": True, "written": [4717], "screen": _screen()})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_sell(client, [{"item_id": 4717}])
        assert caught.value.kind == "verification"
        assert "did not take the selection" in caught.value.reason

    def test_sell_screen_not_open(self):
        client = FakeTrade({"ok": True, "is_trade_screen": False,
                            "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_sell(client, [{"item_id": 4717}])
        assert caught.value.kind == "precondition"
        assert "not open" in caught.value.reason

    def test_buy_success(self):
        client = FakeTrade(_screen(), {
            "ok": True, "written": [9001],
            "screen": _screen(
                trader=[{"id": 9001, "count": 5,
                         "selected": True}])})
        out = actions.trade_buy(client, [{"item_id": 9001,
                                          "count": 5}])
        assert out.ok is True
        assert out.action == "trade_buy"

    def test_buy_count_clamped_is_named(self):
        client = FakeTrade(_screen(), {
            "ok": True, "written": [9001],
            "screen": _screen(
                trader=[{"id": 9001, "count": 2,
                         "selected": True}])})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_buy(client, [{"item_id": 9001,
                                        "count": 5}])
        assert caught.value.kind == "verification"
        assert "not the requested 5" in caught.value.reason

    def test_leave_closes_the_screen(self):
        # Probe (open), one LEAVESCREEN feed, settle probe
        # (closed): the feed processes on the next game tick.
        client = FakeTrade(
            _screen(),
            {"ok": True, "written": [], "screen": _screen()},
            {"ok": True, "written": [], "screen": _screen()},
            {"ok": True, "feeds": 1, "pending": True,
             "is_trade_screen": True,
             "focus": "tradegoods/Trading"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        out = actions.trade_leave(client)
        assert out.ok is True
        assert "closed after 1 LEAVESCREEN" in out.reason
        assert out.after["focus"] == "dwarfmode/Default"
        assert client.paused is True  # settle re-paused

    def test_leave_when_no_screen_is_open(self):
        client = FakeTrade({"ok": True, "is_trade_screen": False,
                            "focus": "dwarfmode/Default"})
        out = actions.trade_leave(client)
        assert out.ok is True
        assert "nothing to close" in out.reason

    def test_leave_that_does_not_close_is_a_failure(self):
        responses = [_screen(),
                     {"ok": True, "written": [],
                      "screen": _screen()},
                     {"ok": True, "written": [],
                      "screen": _screen()}]
        for _ in range(4):
            responses.append({"ok": True, "feeds": 1,
                              "pending": True,
                              "is_trade_screen": True,
                              "focus": "tradegoods/Trading"})
            responses.extend([_screen()] * 2)
        client = FakeTrade(*responses)
        with pytest.raises(actions._Fail) as caught:
            actions.trade_leave(client, timeout=0.2)
        assert caught.value.kind == "verification"
        assert "still open after 4 LEAVESCREEN" in caught.value.reason


    def test_enter_wrong_depot_screen_is_closed(self):
        # An already-open screen for another depot must not be
        # traded on: identity is checked and the screen closed.
        client = FakeTrade(
            _depot_dump(),
            {"ok": True, "already_open": True,
             "screen": _screen(depot_id=99)},
            _screen(depot_id=99),
            {"ok": True, "feeds": 1, "pending": True,
             "is_trade_screen": True,
             "focus": "tradegoods/Trading"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert "screen is for depot #99" in caught.value.reason
        assert "closed again" in caught.value.reason

    def test_enter_malformed_readback_closes_screen(self):
        client = FakeTrade(
            _depot_dump(),
            {"ok": True, "screen": {"ok": True,
                                    "is_trade_screen": True}},
            _screen(),
            {"ok": True, "feeds": 1, "pending": True,
             "is_trade_screen": True,
             "focus": "tradegoods/Trading"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert caught.value.kind == "transport"
        assert "closed again" in caught.value.reason

    def test_enter_no_traders_readback_closes_screen(self):
        client = FakeTrade(
            _depot_dump(),
            {"ok": True, "screen": _screen(has_traders=False)},
            _screen(has_traders=False),
            {"ok": True, "feeds": 1, "pending": True,
             "is_trade_screen": True,
             "focus": "tradegoods/Trading"},
            {"ok": True, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_enter(client)
        assert "shows no traders" in caught.value.reason
        assert "closed again" in caught.value.reason

    def test_lua_kind_is_sanitised(self):
        # A Lua kind of "transport" would make the rehearsal restart
        # the game over a refusal; it must not pass through.
        client = FakeTrade(_screen(), {
            "ok": False, "kind": "transport",
            "error": "the selection failed in Lua"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_sell(client, [{"item_id": 4717}])
        assert caught.value.kind == "precondition"

    def test_leave_missing_readback_field_fails(self):
        # A screen probe missing is_trade_screen is malformed,
        # never read as "closed".
        client = FakeTrade({"ok": True,
                            "focus": "dwarfmode/Default"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_leave(client)
        assert caught.value.kind == "transport"
        assert "malformed" in caught.value.reason

    def test_broker_only_must_be_bool(self):
        with pytest.raises(actions._Fail) as caught:
            actions.trade_request_trader(FakeTrade(),
                                         broker_only="yes")
        assert caught.value.kind == "precondition"

    def test_move_goods_duplicate_job_ids_fail(self):
        client = FakeTrade(_depot_dump(), {
            "ok": True, "depot_id": 10,
            "jobs": [{"item_id": 4717, "job_id": 900},
                     {"item_id": 4718, "job_id": 900}]})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_move_goods(
                client, [{"item_id": 4717}, {"item_id": 4718}])
        assert caught.value.kind == "verification"
        assert "one distinct job per item" in caught.value.reason

    def test_confirm_empty_offer_never_confirms(self):
        client = FakeTrade(_screen(broker=[], trader=[]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(client, [], [],
                                  offer_approved=True)
        assert "empty on both sides" in caught.value.reason
        assert client.calls == 1

    def test_confirm_refused_without_approval(self):
        client = FakeTrade()
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(client, [{"item_id": 4717}],
                                  [{"item_id": 9001}])
        assert caught.value.kind == "precondition"
        assert "has not approved a named offer" in caught.value.reason
        assert client.calls == 0

    def test_confirm_selection_mismatch_never_confirms(self):
        client = FakeTrade(_screen(
            broker=[{"id": 4717, "count": 1, "selected": True},
                    {"id": 4718, "count": 1, "selected": True}],
            trader=[{"id": 9001, "count": 5,
                     "selected": True}]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(
                client, [{"item_id": 4717}], [{"item_id": 9001}],
                offer_approved=True)
        assert caught.value.kind == "precondition"
        assert "does not match the approved offer" in caught.value.reason
        assert "not in the approved offer" in caught.value.reason
        assert client.calls == 1

    def test_confirm_game_refuses(self):
        client = FakeTrade(_screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[{"id": 9001, "count": 5, "selected": True}]),
            _depot_dump(depots=[_depot(items=[{"id": 4717}])]),
            {"ok": True, "screen": _screen(
                reply="RefusedLoss",
                broker=[{"id": 4717, "count": 1, "selected": True}],
                trader=[{"id": 9001, "count": 5,
                         "selected": True}])})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(
                client, [{"item_id": 4717}], [{"item_id": 9001}],
                offer_approved=True)
        assert caught.value.kind == "verification"
        assert "RefusedLoss" in caught.value.reason
        assert "lose money" in caught.value.reason

    def test_confirm_counteroffer_is_a_refusal(self):
        client = FakeTrade(_screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[{"id": 9001, "count": 5, "selected": True}]),
            _depot_dump(depots=[_depot(items=[{"id": 4717}])]),
            {"ok": True, "screen": _screen(
                reply="Counteroffer",
                broker=[{"id": 4717, "count": 1, "selected": True}],
                trader=[{"id": 9001, "count": 5,
                         "selected": True}])})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(
                client, [{"item_id": 4717}], [{"item_id": 9001}],
                offer_approved=True)
        assert caught.value.kind == "verification"
        assert "does not haggle" in caught.value.reason

    def test_confirm_accepted_and_quantities_verified(self):
        client = FakeTrade(_screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[{"id": 9001, "count": 5, "selected": True}]),
            _depot_dump(depots=[_depot(items=[{"id": 4717,
                                             "count": 1}])]),
            {"ok": True, "screen": _screen(
                reply="TradeAccepted",
                broker=[{"id": 4717, "count": 1, "selected": False}],
                trader=[{"id": 9001, "count": 5,
                         "selected": False}])},
            _depot_dump(depots=[_depot(items=[{"id": 9001,
                                             "count": 5}])]))
        out = actions.trade_confirm(
            client, [{"item_id": 4717}], [{"item_id": 9001}],
            offer_approved=True)
        assert out.ok is True
        assert out.after["reply"] == "TradeAccepted"
        assert out.after["sold"][0]["moved"] == 1
        assert out.after["bought"][0]["gained"] == 5
        assert out.detail["effect"]["ok"] is True

    def test_confirm_accepted_but_goods_still_there(self):
        client = FakeTrade(_screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[{"id": 9001, "count": 5, "selected": True}]),
            _depot_dump(depots=[_depot(items=[{"id": 4717,
                                             "count": 1}])]),
            {"ok": True, "screen": _screen(reply="TradeAccepted")},
            _depot_dump(depots=[_depot(items=[{'id': 4717,
                                              'count': 1},
                                             {'id': 9001,
                                              'count': 5}])]))
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(
                client, [{"item_id": 4717}], [{"item_id": 9001}],
                offer_approved=True)
        assert caught.value.kind == "verification"
        assert "left 0" in caught.value.reason
        assert caught.value.evidence["effect"]["sold"][0]["ok"] is False

    def test_confirm_screen_closed_without_reply(self):
        client = FakeTrade(_screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[{"id": 9001, "count": 5, "selected": True}]),
            _depot_dump(depots=[_depot(items=[{"id": 4717}])]),
            {"ok": False, "kind": "verification",
             "error": "the trade screen closed without a readable "
                      "reply; the trade may or may not have happened "
                      "— re-read the depot before any retry"})
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(
                client, [{"item_id": 4717}], [{"item_id": 9001}],
                offer_approved=True)
        assert caught.value.kind == "verification"
        assert "may or may not have happened" in caught.value.reason

    def test_confirm_offer_approved_must_be_bool(self):
        with pytest.raises(actions._Fail) as caught:
            actions.trade_confirm(FakeTrade(), [], [],
                                  offer_approved="yes")
        assert caught.value.kind == "precondition"
        assert "must be a bool" in caught.value.reason


class TestExactCountsAndMalformed(unittest.TestCase):
    """Critic round: exact counts, empty offers, malformed dumps."""

    def test_selection_more_than_approved_refuses(self):
        screen = _screen(
            broker=[{"id": 4717, "count": 5, "selected": True}],
            trader=[])
        out = selection_matches(screen, [{"item_id": 4717,
                                          "count": 2}], [])
        assert out["ok"] is False
        assert "selected 5, not the approved 2" in out["mismatches"][0]

    def test_empty_offer_never_ok(self):
        screen = _screen(broker=[], trader=[])
        assert selection_matches(screen, [], [])["ok"] is False
        assert effect_verdict([], [], [], [])["ok"] is False
        assert "empty on both sides" in effect_verdict(
            [], [], [], [])["reason"]

    def test_same_item_both_sides_refuses(self):
        screen = _screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[{"id": 4717, "count": 1, "selected": True}])
        with pytest.raises(ValueError, match="both sides"):
            parse_screen_dump(screen)
        clean = _screen(
            broker=[{"id": 4717, "count": 1, "selected": True}],
            trader=[])
        out = selection_matches(clean, [{"item_id": 4717}],
                                [{"item_id": 4717}])
        assert out["ok"] is False
        assert any("both" in m for m in out["mismatches"])

    def test_effect_more_than_approved_refuses(self):
        out = effect_verdict([{"id": 4717, "count": 5}], [],
                             [{"item_id": 4717, "count": 2}], [])
        assert out["ok"] is False
        assert "left 5, not the approved 2" in out["reason"]
        out = effect_verdict([], [{"id": 9001, "count": 9}], [],
                             [{"item_id": 9001, "count": 5}])
        assert out["ok"] is False
        assert "gained 9, not the approved 5" in out["reason"]

    def test_malformed_dump_table(self):
        cases = [
            # duplicate / negative / bool / zero-count item rows
            lambda: parse_depot_dump(_depot_dump(depots=[_depot(
                items=[{"id": 1, "count": 1},
                       {"id": 1, "count": 2}])])),
            lambda: parse_depot_dump(_depot_dump(depots=[_depot(
                items=[{"id": -1, "count": 1}])])),
            lambda: parse_depot_dump(_depot_dump(depots=[_depot(
                items=[{"id": 1, "count": True}])])),
            lambda: parse_depot_dump(_depot_dump(depots=[_depot(
                items=[{"id": 1, "count": 0}])])),
            lambda: parse_depot_dump(_depot_dump(
                depots=[_depot(), _depot()])),
            lambda: parse_depot_dump(_depot_dump(
                caravans=[_caravan(), _caravan()])),
            lambda: parse_depot_dump(_depot_dump(traders=[5407, 5407])),
            lambda: parse_depot_dump(_depot_dump(traders=[-1])),
            lambda: parse_screen_dump(_screen(broker=[
                {"id": 1, "count": 1, "selected": True},
                {"id": 1, "count": 1, "selected": False}])),
            lambda: parse_screen_dump(_screen(depot_id=-3)),
            lambda: parse_screen_dump(_screen(trader_name=42)),
            lambda: parse_screen_dump(_screen(counteroffer=[5, 5])),
            lambda: normalise_items([{"item_id": -1}]),
            lambda: effect_verdict(
                [{"id": 1, "count": 1}, {"id": 1, "count": 9}], [],
                [{"item_id": 1}], []),
            lambda: effect_verdict([{"count": 1}], [],
                                   [{"item_id": 1}], []),
            lambda: effect_verdict("nope", [], [{"item_id": 1}], []),
        ]
        for fn in cases:
            with pytest.raises(ValueError):
                fn()

    def test_parsed_shape_is_revalidated_not_trusted(self):
        # A hand-built "already parsed" dict missing keys must be a
        # ValueError naming the field, not a KeyError in a planner.
        with pytest.raises(ValueError):
            plan_move_goods({"depots": [{"id": 10}], "caravans": []},
                            [{"item_id": 1}])
        with pytest.raises(ValueError):
            plan_selection({"is_trade_screen": True}, "sell",
                           [{"item_id": 1}])
        with pytest.raises(ValueError):
            selection_matches({"is_trade_screen": True},
                              [{"item_id": 1}], [])
        with pytest.raises(ValueError):
            plan_move_goods(None, [{"item_id": 1}])

    def test_move_goods_count_refused(self):
        dump = parse_depot_dump(_depot_dump())
        plan = plan_move_goods(dump, [{"item_id": 4717, "count": 2}])
        assert plan["ok"] is False
        assert any("count is not supported" in r
                   for r in plan["refusals"])


if __name__ == "__main__":
    unittest.main()
