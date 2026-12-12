"""Offline tests for trading.py.

Pure logic over fabricated observe states, site dicts, goods,
buy lists and animal dicts: no game, no daemon, no RPC. The
state shapes mirror the observe sections (stocks keys, status
population, buildings list); the item dicts mirror the
normalised shape the offer builder must produce (see
trade_screen.sellable); the survey flags mirror TRADING.md
§4.1. Numbers in the tests are the doc's own: 5 food, 1 log,
5 cloth/leather per dwarf (§2.6); depot 5x5, 3 materials,
10 tiles from the edge (§2.2); merchant accepts at 50
percent real profit (§2.3).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.trading import (
    agreement_record,
    animal_buy_ok,
    animal_purchase_verified,
    animal_sell_ok,
    build_buy_list,
    build_offer,
    build_sell_list,
    caravan_days_remaining,
    depot_material_available,
    depot_site_ok,
    agreement_presentation,
    describe_liaison_meeting,
    next_caravan,
    plan_agreement,
    plan_depot,
    plan_trade_goods,
    trade_snapshot_lines,
    trade_steps,
)
from dfagent_harness.trade_screen import describe_caravan


def _state(**over):
    state = {
        "stocks": {
            "stone_units": 50, "wood_units": 80,
            "food_units": 100, "food_stacks": 40,
            "cloth_units": 50, "metal_bar_units": 10,
            "drink_units": 50, "seeds_units": 20,
            "barrels": 10, "bins": 10,
        },
        "status": {"population": {"citizens": 9}},
        "buildings": [],
    }
    state.update(over)
    return state


def _site(**over):
    site = {"pos": (40, 40, 100), "free": True, "inside": True,
            "wagon_accessible": True, "parking_free": True,
            "edge_distance": 20, "near_stockpile": True,
            "blocks_corridor": False}
    site.update(over)
    return site


def _good(**over):
    good = {"name": "stone mug", "category": "finished_goods",
            "material": "stone", "value": 10, "weight": 1,
            "count": 40, "renewable": True,
            "artifact": False, "mandated": False,
            "last_tool": False, "last_seeds": False,
            "stolen": False, "contains_banned": False,
            "container_material": None}
    good.update(over)
    return good


def _buy_entry(item, want, have=None, factor="scarcity"):
    return {"item": item, "want": want, "have": have,
            "reason": f"test need for {item}",
            "rank_factor": factor, "caravan_race": None}


def _caravan(**over):
    return describe_caravan({
        "id": 0, "entity": 12, "race": "Dwarven",
        "civ_name": "The Mountainhomes",
        "trade_state": "AtDepot", "time_remaining": 36000,
        "flags": {"casualty": False, "hardship": False,
                  "seized": False, "offended": False},
        **over})


def _animal(**over):
    animal = {"kind": "sheep", "role": "wool", "sex": "female",
              "is_breeding_pair": False, "is_war_dog": False,
              "is_breeding_stock": False,
              "cage_material": None}
    animal.update(over)
    return animal


def _animal_state(**over):
    state = {"pasture_exists": True, "nest_boxes": 2,
             "grazer_food": True, "has_handler": True,
             "hauling_shortage": False,
             "can_feed": True, "can_house": True}
    state.update(over)
    return state


# -- depot planning -------------------------------------------------------

def test_plan_depot_accepts_observe_buildings_dict():
    # The real observe state carries buildings as a dict
    # ({"summary": [...], "list": [...]}, buildings.lua), not a
    # bare list. plan_depot must read the depot from the list key.
    state = _state(buildings={"summary": [{"type": "TradeDepot",
                                           "count": 1}],
                            "list": [{"id": 12,
                                      "type": "TradeDepot"}]})
    plan = plan_depot(state, [_site()])
    assert plan["buildable"] is False
    assert any("already exists" in r for r in plan["refusals"])


def test_snapshot_lines_accepts_observe_buildings_dict():
    state = _state(buildings={"summary": [{"type": "TradeDepot",
                                           "count": 1}],
                            "list": [{"id": 12,
                                      "type": "TradeDepot"}]})
    lines = trade_snapshot_lines(state, buy=[], sell=[])
    assert lines[0].startswith("Trade: depot #12.")


def test_plan_depot_buildable_with_stone():
    plan = plan_depot(_state(), [_site()])
    assert plan["buildable"] is True
    assert plan["site"]["pos"] == (40, 40, 100)
    assert plan["material"]["stock"] == "stone_units"
    assert plan["material"]["job_type"] == "masonry"
    assert plan["refusals"] == []
    assert "caveat" in plan  # stone is a proxy for non-economic


def test_plan_depot_prefers_stone_over_wood():
    plan = plan_depot(_state(), [_site()])
    assert plan["material"]["stock"] == "stone_units"


def test_plan_depot_falls_back_to_wood():
    state = _state(stocks={"stone_units": 2, "wood_units": 5,
                           "metal_bar_units": 0})
    plan = plan_depot(state, [_site()])
    assert plan["buildable"] is True
    assert plan["material"]["stock"] == "wood_units"
    assert plan["material"]["job_type"] == "carpentry"


def test_plan_depot_falls_back_to_metal():
    state = _state(stocks={"stone_units": 0, "wood_units": 0,
                           "metal_bar_units": 3})
    plan = plan_depot(state, [_site()])
    assert plan["buildable"] is True
    assert plan["material"]["stock"] == "metal_bar_units"
    assert plan["material"]["job_type"] == "metalsmithing"


def test_plan_depot_no_material():
    state = _state(stocks={"stone_units": 1, "wood_units": 2,
                           "metal_bar_units": 0})
    plan = plan_depot(state, [_site()])
    assert plan["buildable"] is False
    assert plan["material"] is None
    assert len(plan["shortages"]) == 3
    assert all("dig stone" in s["fix"] or "chop trees" in s["fix"]
               or "smelt bars" in s["fix"]
               for s in plan["shortages"])


def test_plan_depot_existing_depot_refuses():
    state = _state(buildings=[{"id": 12, "type": "TradeDepot"}])
    plan = plan_depot(state, [_site()])
    assert plan["buildable"] is False
    assert any("already exists" in r for r in plan["refusals"])


def test_plan_depot_no_legal_site():
    plan = plan_depot(_state(), [_site(free=False),
                                 _site(wagon_accessible=False)])
    assert plan["buildable"] is False
    assert plan["site"] is None
    assert any("no legal depot site" in r for r in plan["refusals"])


def test_plan_depot_first_legal_site_wins():
    plan = plan_depot(_state(), [_site(free=False),
                                 _site(pos=(41, 41, 100))])
    assert plan["buildable"] is True
    assert plan["site"]["pos"] == (41, 41, 100)


def test_depot_site_ok_edge_rule():
    assert depot_site_ok(_site(edge_distance=9))["ok"] is False
    assert depot_site_ok(_site(edge_distance=10))["ok"] is True


def test_depot_site_ok_unknown_gate_refuses():
    site = _site()
    del site["wagon_accessible"]
    verdict = depot_site_ok(site)
    assert verdict["ok"] is False
    assert any("unknown" in r for r in verdict["refusals"])


def test_depot_site_ok_bad_pos_raises():
    with pytest.raises(TypeError):
        depot_site_ok(_site(pos=(40, 40)))


def test_depot_material_unknown_stock():
    verdict = depot_material_available({})
    assert verdict["material"] is None
    assert "unknown" in verdict["summary"]


def test_plan_depot_malformed():
    with pytest.raises(TypeError):
        plan_depot("not a state", [_site()])
    with pytest.raises(TypeError):
        plan_depot(_state(), "not a list")


# -- buy list -------------------------------------------------------------

def test_buy_list_survival_floor():
    state = _state(stocks={"food_units": 30, "wood_units": 80,
                           "cloth_units": 50})
    result = build_buy_list(state)
    food = [e for e in result["buy"] if e["item"] == "food"]
    assert len(food) == 1
    assert food[0]["want"] == 45  # 5 per dwarf x 9 citizens
    assert food[0]["have"] == 30
    assert food[0]["rank_factor"] == "survival"


def test_buy_list_no_shortage_no_survival():
    result = build_buy_list(_state())
    assert not [e for e in result["buy"]
                if e["rank_factor"] == "survival"]


def test_buy_list_unproducible_steel_and_flux():
    result = build_buy_list(_state(),
                            survey={"has_flux": False,
                                    "has_iron_ore": True})
    names = [e["item"] for e in result["buy"]]
    assert "steel bars" in names
    assert "flux stone" in names


def test_buy_list_survey_unknown_not_listed():
    result = build_buy_list(_state(), survey={})
    names = [e["item"] for e in result["buy"]]
    assert "sand" not in names
    assert "clay" not in names
    assert "silk thread" not in names
    # Books cannot be made locally, so they are always listed.
    assert "books" in names


def test_buy_list_elf_filter():
    result = build_buy_list(
        _state(), survey={"has_sand": False, "has_flux": False,
                          "has_iron_ore": True,
                          "has_cave_spiders": False},
        next_caravan_race="elf")
    names = [e["item"] for e in result["buy"]]
    deferred = [e["item"] for e in result["deferred"]]
    assert "steel bars" in deferred  # elves do not carry steel
    assert "sand" in deferred
    assert "silk thread" in names


def test_buy_list_dwarf_filter():
    state = _state(stocks={"food_units": 30, "wood_units": 80,
                           "cloth_units": 10})
    result = build_buy_list(state, next_caravan_race="dwarf")
    names = [e["item"] for e in result["buy"]]
    deferred = [e["item"] for e in result["deferred"]]
    assert "cloth" in deferred  # dwarves do not carry cloth
    assert "food" in names


def test_buy_list_unknown_race_no_filter():
    result = build_buy_list(_state(),
                            survey={"has_sand": False})
    assert result["deferred"] == []


def test_buy_list_rank_order():
    result = build_buy_list(
        _state(stocks={"food_units": 30}),
        survey={"has_flux": False, "has_iron_ore": True,
                "has_sand": False})
    factors = [e["rank_factor"] for e in result["buy"]]
    assert factors == sorted(
        factors, key=lambda f: {"survival": 0, "unblocking": 1,
                                "scarcity": 2,
                                "value_density": 3}[f])


def test_buy_list_leather_by_material():
    state = _state(stocks={"food_units": 100})
    state["stocks"]["by_material"] = [
        {"type": "leather", "material": "leather", "units": 10}]
    result = build_buy_list(state)
    leather = [e for e in result["buy"] if e["item"] == "leather"]
    assert len(leather) == 1
    assert leather[0]["want"] == 45
    assert leather[0]["have"] == 10


def test_buy_list_malformed():
    with pytest.raises(TypeError):
        build_buy_list("not a state")
    with pytest.raises(TypeError):
        build_buy_list(_state(), survey="not a dict")


# -- sell list ------------------------------------------------------------

def test_sell_list_value_density_rank():
    goods = [_good(name="stone mug", value=10, weight=1),
             _good(name="stone craft", value=20, weight=5)]
    result = build_sell_list(_state(), goods)
    assert [g["name"] for g in result["sell"]] == [
        "stone mug", "stone craft"]


def test_sell_list_reserve_blocks_food():
    # Food reserve is 45 (floor) + 45 (one season) = 90.
    goods = [_good(name="plump helmet", category="food",
                   material="plant", value=5, weight=1, count=50)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert result["never_sell"][0]["name"] == "plump helmet"
    assert any("reserve" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_artifact_refused():
    goods = [_good(name="artifact mug", artifact=True)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert any("artifact" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_mandated_refused():
    goods = [_good(name="mandated mug", mandated=True)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert any("mandate" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_bars_refused():
    goods = [_good(name="iron bar", category="bars",
                   material="metal", value=10, weight=1)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert any("finished goods" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_flux_refused():
    goods = [_good(name="flux stone", category="stone",
                   material="flux", value=10, weight=1)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert any("kept for steel" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_elf_filter():
    wood = _good(name="wooden cup", material="wood", value=5,
                 weight=1)
    stone = _good(name="stone mug", material="stone", value=10,
                  weight=1)
    result = build_sell_list(_state(), [wood, stone], race="elf")
    assert [g["name"] for g in result["sell"]] == ["stone mug"]
    assert result["never_sell"][0]["name"] == "wooden cup"


def test_sell_list_no_value_refused():
    goods = [_good(name="mystery mug", value=None)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert any("no live value" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_container_not_empty():
    goods = [_good(name="bin of mugs", is_container=True,
                   empty=False)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert any("not empty" in r
               for r in result["never_sell"][0]["reasons"])


def test_sell_list_renewable_first_within_density():
    a = _good(name="mug A", value=10, weight=1, renewable=False)
    b = _good(name="mug B", value=10, weight=1, renewable=True)
    result = build_sell_list(_state(), [a, b])
    assert [g["name"] for g in result["sell"]] == ["mug B", "mug A"]


def test_sell_list_weight_zero_priced_at_one():
    # VG-4: weight 0 = under 1 whole unit; density at weight 1
    # is a lower bound, and the good is offered.
    goods = [_good(name="silk thread", category="thread",
                   material="silk", value=30, weight=0, count=5)]
    result = build_sell_list(_state(), goods)
    assert result["sell"][0]["density"] == 30.0
    assert "lower bound" in result["sell"][0]["reason"]


def test_sell_list_zero_value_and_refuse_refused():
    goods = [_good(name="Remains", category="refuse",
                   material="bone", value=0, weight=1, count=1),
             _good(name="worthless trinket", value=0, weight=1)]
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert len(result["never_sell"]) == 2


def test_sell_list_reserve_judged_on_category_total():
    # VG-6: wine group (25) exceeds a small reserve on its own
    # but it is ALL the drink; selling it leaves 0.
    state = _state(status={"population": {"citizens": 2}})
    goods = [_good(name="dwarven wine", category="drink",
                   material="plant", value=50, weight=2, count=25)]
    result = build_sell_list(state, goods)
    assert result["sell"] == []
    # Surplus above the reserve does sell: 200 drink, reserve
    # 20, selling a group of 100 leaves 100.
    goods = [_good(name="dwarven wine", category="drink",
                   material="plant", value=200, weight=8,
                   count=100),
             _good(name="strawberry wine", category="drink",
                   material="plant", value=200, weight=8,
                   count=100)]
    result = build_sell_list(state, goods)
    assert len(result["sell"]) == 2


def test_sell_list_essentials_kept():
    goods = [_good(name="iron anvil", type="ANVIL",
                   material="metal", value=100, weight=78, count=1),
             _good(name="copper pick", type="WEAPON",
                   material="metal", value=88, weight=10, count=2),
             _good(name="iron battle axe", type="WEAPON",
                   material="metal", value=200, weight=8, count=1),
             _good(name="toy axe", type="TOY", material="wood",
                   value=10, weight=1, count=1)]
    result = build_sell_list(_state(), goods)
    assert [g["name"] for g in result["sell"]] == ["toy axe"]
    assert len(result["never_sell"]) == 3


@pytest.mark.parametrize("bad", [
    {"count": -1}, {"count": "2"}, {"count": True},
    {"type": 7}, {"value": "10"}, {"weight": True},
])
def test_sell_list_malformed_goods(bad):
    with pytest.raises((TypeError, ValueError)):
        build_sell_list(_state(), [_good(**bad)])


def test_sell_list_malformed():
    with pytest.raises(TypeError):
        build_sell_list(_state(), ["not a dict"])
    with pytest.raises(TypeError):
        build_sell_list("not a state", [])


# -- trade-goods pipeline -------------------------------------------------

def test_plan_trade_goods_stone_first():
    buy = [_buy_entry("flux stone", 20, factor="unblocking")]
    plan = plan_trade_goods(
        _state(), buy, workshops=["Craftsdwarf"],
        buy_values={"flux stone": 10})
    assert plan["route"]["route"] == "stone_mugs"
    # Target is 20 x 10 x 1.5 = 300; mugs are 10 each.
    assert plan["target_value"] == 300
    assert plan["jobs"][0]["count"] == 30


def test_plan_trade_goods_target_needs_values():
    buy = [_buy_entry("flux stone", 20, factor="unblocking")]
    plan = plan_trade_goods(_state(), buy,
                            workshops=["Craftsdwarf"])
    assert plan["target_value"] is None
    assert plan["route"]["route"] == "stone_mugs"
    assert plan["jobs"][0]["count"] == 0


def test_plan_trade_goods_no_workshop():
    buy = [_buy_entry("flux stone", 20, factor="unblocking")]
    plan = plan_trade_goods(_state(), buy, workshops=[])
    assert plan["route"] is None
    assert plan["jobs"] == []
    assert any("no Craftsdwarf workshop" in s["reason"]
               for s in plan["shortfalls"])


def test_plan_trade_goods_metal_fallback():
    buy = [_buy_entry("steel bars", 20, factor="unblocking")]
    plan = plan_trade_goods(
        _state(), buy, workshops=["Mechanics"],
        buy_values={"steel bars": 30})
    assert plan["route"]["route"] == "metal_mechanisms"
    # Target is 20 x 30 x 1.5 = 900; mechanisms are 30 each.
    assert plan["jobs"][0]["count"] == 30


def test_plan_trade_goods_accepts_full_buy_dict():
    buy = build_buy_list(_state(), survey={"has_flux": False,
                                           "has_iron_ore": True})
    plan = plan_trade_goods(_state(), buy, workshops=["Craftsdwarf"],
                            buy_values={"flux stone": 10,
                                        "steel bars": 30,
                                        "books": 20})
    assert plan["route"]["route"] == "stone_mugs"
    assert plan["target_value"] is not None


# -- offer and trade steps -------------------------------------------------

def _offer_fixture():
    state = _state()
    buy = [_buy_entry("flux stone", 20, factor="unblocking"),
           _buy_entry("silk thread", 10, factor="scarcity"),
           _buy_entry("books", 5, factor="scarcity")]
    goods = [_good(name="stone mug", value=10, weight=1, count=40)]
    values = {"flux stone": 10, "silk thread": 10, "books": 4}
    return state, buy, goods, values


def test_build_offer_covers_take():
    state, buy, goods, values = _offer_fixture()
    offer = build_offer(state, goods, buy[:1], buy_values=values)
    assert offer["take_value"] == 200
    assert offer["offer_value"] == 400
    assert offer["profit_pct"] == 100.0
    assert offer["verdict"]["verdict"] == "accept"
    assert offer["verdict"]["color"] == "green"


def test_build_offer_shrinks_take():
    state, buy, goods, values = _offer_fixture()
    offer = build_offer(state, goods, buy, buy_values=values)
    # Take is 200 + 100 + 20 = 320; the 400 of mugs cannot
    # cover 320 x 1.5 = 480, so books and silk drop and only
    # flux remains (200 x 1.5 = 300 <= 400).
    assert [t["item"] for t in offer["take"]] == ["flux stone"]
    assert offer["take_value"] == 200
    assert any("books" in r for r in offer["refusals"])
    assert any("silk thread" in r for r in offer["refusals"])


def test_build_offer_nothing_to_offer():
    state, buy, _, values = _offer_fixture()
    offer = build_offer(state, [], buy, buy_values=values)
    assert offer["offer"] == []
    assert offer["take"] == []
    assert any("no surplus goods" in r
               for r in offer["refusals"])


def test_build_offer_unpriced_take_deferred():
    state, buy, goods, _ = _offer_fixture()
    offer = build_offer(state, goods, buy, buy_values={})
    assert offer["take"] == []
    assert any("no live value" in r for r in offer["refusals"])


def test_trade_steps_refuse_no_approval():
    _, buy, goods, values = _offer_fixture()
    offer = build_offer(_state(), goods, buy[:1],
                        buy_values=values)
    steps = trade_steps(offer, caravan=_caravan(),
                        focus="tradegoods",
                        offer_approved=False)
    assert steps["outcome"] == "refuse"
    assert steps["steps"][-1]["step"] == "refuse"


def test_trade_steps_human_confirm():
    _, buy, goods, values = _offer_fixture()
    offer = build_offer(_state(), goods, buy[:1],
                        buy_values=values)
    steps = trade_steps(offer, caravan=_caravan(),
                        focus="tradegoods", offer_approved=True,
                        programmatic_route_proven=False)
    assert steps["outcome"] == "human_confirm"
    assert steps["steps"][-1]["step"] == "human_confirm"


def test_trade_steps_execute():
    _, buy, goods, values = _offer_fixture()
    offer = build_offer(_state(), goods, buy[:1],
                        buy_values=values)
    steps = trade_steps(offer, caravan=_caravan(),
                        focus="tradegoods", offer_approved=True,
                        programmatic_route_proven=True)
    assert steps["outcome"] == "execute"
    assert steps["steps"][-1]["step"] == "confirm"
    assert steps["steps"][-1]["feed_keys"] == ["TRADE_TRADE"]


def test_trade_steps_seize_refused_on_every_path():
    _, buy, goods, values = _offer_fixture()
    offer = build_offer(_state(), goods, buy[:1],
                        buy_values=values)
    steps = trade_steps(offer, caravan=_caravan(),
                        focus="tradegoods", offer_approved=True,
                        programmatic_route_proven=True,
                        seize_requested=True)
    assert steps["outcome"] == "refuse"
    assert "seiz" in steps["summary"].lower()


def test_trade_steps_not_trade_screen():
    _, buy, goods, values = _offer_fixture()
    offer = build_offer(_state(), goods, buy[:1],
                        buy_values=values)
    steps = trade_steps(offer, focus="dwarfmode/Default",
                        offer_approved=True)
    assert steps["outcome"] == "not_trade_screen"


def test_trade_steps_no_traders():
    _, buy, goods, values = _offer_fixture()
    offer = build_offer(_state(), goods, buy[:1],
                        buy_values=values)
    steps = trade_steps(offer, focus="tradegoods/NoTraders",
                        offer_approved=True)
    assert steps["outcome"] == "refuse"
    assert "no traders" in steps["summary"]


# -- trade agreement ------------------------------------------------------

def test_plan_agreement_requests_unproducible_first():
    buy = [_buy_entry("food", 45, have=30, factor="survival"),
           _buy_entry("steel bars", 20, factor="unblocking"),
           _buy_entry("books", 5, factor="scarcity")]
    plan = plan_agreement(buy, race="dwarf")
    assert [r["item"] for r in plan["requests"]] == [
        "steel bars", "books", "food"]


def test_plan_agreement_survival_warning():
    buy = [_buy_entry("food", 45, have=30, factor="survival")]
    plan = plan_agreement(buy)
    assert len(plan["warnings"]) == 1
    assert "more expensive" in plan["warnings"][0]


def test_plan_agreement_max_requests():
    buy = [_buy_entry("steel bars", 20, factor="unblocking"),
           _buy_entry("flux stone", 20, factor="unblocking"),
           _buy_entry("books", 5, factor="scarcity")]
    plan = plan_agreement(buy, max_requests=1)
    assert len(plan["requests"]) == 1
    assert plan["requests"][0]["item"] == "steel bars"


def test_plan_agreement_negative_max_raises():
    with pytest.raises(ValueError):
        plan_agreement([], max_requests=-1)


def test_agreement_record():
    plan = plan_agreement(
        [_buy_entry("steel bars", 20, factor="unblocking")])
    plan["civ_prices"] = {"stone mug": 12}
    record = agreement_record(plan, tick=1000, year=125,
                              season="autumn",
                              civ="The Mountainhomes",
                              race="dwarf")
    assert record["kind"] == "trade_agreement"
    assert record["tick"] == 1000
    assert record["civ"] == "The Mountainhomes"
    assert record["requests"][0]["item"] == "steel bars"
    assert record["civ_prices"] == {"stone mug": 12}
    assert "steel bars" in record["summary"]


def test_agreement_record_malformed():
    with pytest.raises(TypeError):
        agreement_record({"requests": []}, tick="soon", year=125,
                         season="autumn", civ="X")


# -- liaison meeting ------------------------------------------------------

def test_liaison_no_meeting():
    result = describe_liaison_meeting("dwarfmode/Default",
                                      has_depot=True)
    assert result["is_meeting"] is False
    assert result["options"] == []


def test_liaison_surface_when_depot():
    result = describe_liaison_meeting("topicmeeting",
                                      has_depot=True)
    assert result["is_meeting"] is True
    assert result["recommendation"] == "surface_to_agent"
    assert "draw up the trade agreement" in result["wants"]


def test_liaison_end_when_no_depot():
    result = describe_liaison_meeting("topicmeeting",
                                      has_depot=False)
    assert result["recommendation"] == "end_meeting"
    reason = result["options"][0]["reason"]
    assert "resolve_topicmeeting" in reason
    assert "never plain" in reason


def test_liaison_no_agreement_when_leader_gone():
    result = describe_liaison_meeting("topicmeeting",
                                      has_depot=True,
                                      leader_available=False)
    assert result["recommendation"] == "end_meeting"
    assert any(o["option"] == "no_agreement"
               for o in result["options"])


def test_liaison_promotion_want():
    result = describe_liaison_meeting(
        "topicmeeting", has_depot=True,
        fort_qualifies_promotion=True)
    assert any("promotion" in w for w in result["wants"])


def test_liaison_unattested_substate_named():
    result = describe_liaison_meeting("topicmeeting/Whatever",
                                      has_depot=True)
    assert result["is_meeting"] is True
    assert result["substate"] == "Whatever"
    assert "unattested" in result["summary"]


def test_liaison_takerequests():
    result = describe_liaison_meeting(
        "topicmeeting_takerequests", has_depot=True)
    assert result["is_meeting"] is True
    assert result["substate"] == "takerequests"
    assert "agreement negotiation" in result["summary"]


# -- animals --------------------------------------------------------------

def test_animal_buy_milk_needs_pasture():
    result = animal_buy_ok(_animal(role="milk"),
                           _animal_state(pasture_exists=False))
    assert result["allowed"] is False
    assert any("pasture" in r for r in result["reasons"])


def test_animal_buy_milk_ok():
    result = animal_buy_ok(_animal(role="milk"),
                           _animal_state())
    assert result["allowed"] is True


def test_animal_buy_eggs_needs_nest_boxes():
    result = animal_buy_ok(_animal(role="eggs", kind="hen"),
                           _animal_state(nest_boxes=0))
    assert result["allowed"] is False
    assert any("nest box" in r for r in result["reasons"])


def test_animal_buy_exotic_needs_handler():
    result = animal_buy_ok(_animal(role="exotic",
                                   kind="giant tiger"),
                           _animal_state(has_handler=False))
    assert result["allowed"] is False
    assert any("handler" in r for r in result["reasons"])


def test_animal_buy_pack_needs_shortage():
    result = animal_buy_ok(_animal(role="pack", kind="mule"),
                           _animal_state(hauling_shortage=False))
    assert result["allowed"] is False
    assert any("hauling shortage" in r for r in result["reasons"])


def test_animal_buy_war_dog_ok_without_pasture():
    result = animal_buy_ok(_animal(role="war", kind="dog"),
                           _animal_state(pasture_exists=False))
    assert result["allowed"] is True


def test_animal_buy_unknown_role():
    with pytest.raises(ValueError):
        animal_buy_ok(_animal(role="pet"), _animal_state())


def test_animal_sell_breeding_pair_refused():
    result = animal_sell_ok(_animal(is_breeding_pair=True),
                            _animal_state())
    assert result["allowed"] is False
    assert any("breeding pair" in r for r in result["reasons"])


def test_animal_sell_war_dog_refused():
    result = animal_sell_ok(_animal(role="war", kind="dog",
                                    is_war_dog=True),
                            _animal_state())
    assert result["allowed"] is False
    assert any("war dogs" in r for r in result["reasons"])


def test_animal_sell_surplus_ok():
    result = animal_sell_ok(_animal(), _animal_state())
    assert result["allowed"] is True


def test_animal_sell_elf_cage():
    result = animal_sell_ok(
        _animal(cage_material="wood"), _animal_state(),
        race="elf")
    assert result["allowed"] is False
    assert any("cage material" in r for r in result["reasons"])


def test_animal_purchase_verified():
    units = [{"id": 7, "owned": True}, {"id": 8, "owned": False}]
    assert animal_purchase_verified(7, units)["verified"] is True
    assert animal_purchase_verified(8, units)["verified"] is False
    assert "Bug 10162" in animal_purchase_verified(
        8, units)["reason"]
    assert animal_purchase_verified(9, units)["verified"] is False


# -- caravan calendar -----------------------------------------------------

def test_next_caravan_seasons():
    assert next_caravan("spring")["race"] == "elf"
    assert next_caravan("summer")["race"] == "human"
    assert next_caravan("autumn")["race"] == "dwarf"
    assert next_caravan("winter")["race"] == "none"


def test_next_caravan_bad_season():
    with pytest.raises(ValueError):
        next_caravan("monsoon")


def test_caravan_days_remaining():
    assert caravan_days_remaining(36000) == 30
    assert caravan_days_remaining(0) == 0
    with pytest.raises(ValueError):
        caravan_days_remaining(-1)


# -- snapshot lines -------------------------------------------------------

def test_snapshot_lines_no_depot():
    buy = [_buy_entry("flux stone", 20, have=0,
                      factor="unblocking"),
           _buy_entry("clay", 15, have=0, factor="scarcity"),
           _buy_entry("silk thread", 10, have=0,
                      factor="scarcity")]
    lines = trade_snapshot_lines(_state(), buy=buy, sell=[])
    assert len(lines) == 3
    assert lines[0].startswith("Trade: no depot.")
    assert "wagon-accessible" in lines[0]
    assert "no caravan" in lines[0]
    assert "broker: none appointed" in lines[0]
    assert lines[1] == ("Buy: flux stone 20 (0 in stock), clay 15 "
                        "(0 in stock), silk thread 10 (0 in stock).")
    assert lines[2].startswith("Sell: 0 trade goods ready.")


def test_snapshot_lines_with_depot_and_caravan():
    state = _state(buildings=[{"id": 12, "type": "TradeDepot"}])
    lines = trade_snapshot_lines(
        state, buy=[], sell=[], caravan=_caravan(),
        broker="Moldath")
    assert "depot #12" in lines[0]
    assert "Dwarven caravan" in lines[0]
    assert "broker: Moldath" in lines[0]
    assert lines[1] == "Buy: nothing wanted."


def test_snapshot_lines_caps_buy_at_three():
    buy = [_buy_entry(f"item{i}", 5, have=0) for i in range(5)]
    lines = trade_snapshot_lines(_state(), buy=buy, sell=[])
    assert "item3" not in lines[1]
    assert "item2" in lines[1]


def test_snapshot_lines_sell_total():
    sell = [{"name": "stone mug", "value": 10, "count": 40,
             "category": "finished_goods", "material": "stone",
             "weight": 1, "density": 10.0, "renewable": True,
             "reason": "x"}]
    lines = trade_snapshot_lines(_state(), buy=[], sell=sell)
    assert lines[2] == "Sell: 1 trade goods ready, value 400."


def test_snapshot_lines_malformed():
    with pytest.raises(TypeError):
        trade_snapshot_lines("not a state")
    with pytest.raises(TypeError):
        trade_snapshot_lines(_state(), buy=["not a dict"])

def test_snapshot_lines_depot_plan_buildable():
    plan = {"buildable": True,
            "site": {"pos": [40, 40, 100], "wagon_path_length": 37},
            "material": {"stock": "stone_units"},
            "summary": "buildable at (40, 40, 100)"}
    lines = trade_snapshot_lines(_state(), buy=[], sell=[],
                                 depot_plan=plan)
    assert len(lines) == 3
    assert "no depot" in lines[0]
    assert "Plan: buildable at [40, 40, 100]" in lines[0]
    assert "wagon path 37" in lines[0]


def test_snapshot_lines_depot_plan_refused():
    plan = {"buildable": False, "site": None, "material": None,
            "summary": "no legal site: all 3 rects refused"}
    lines = trade_snapshot_lines(_state(), buy=[], sell=[],
                                 depot_plan=plan)
    assert "Plan refused: no legal site" in lines[0]


def test_snapshot_lines_depot_plan_refused_without_summary():
    plan = {"buildable": False, "site": None, "material": None}
    lines = trade_snapshot_lines(_state(), buy=[], sell=[],
                                 depot_plan=plan)
    assert "Plan refused." in lines[0]


def test_snapshot_lines_depot_exists_ignores_plan():
    # A built depot wins: the plan is history, not the line.
    state = _state(buildings=[{"id": 12, "type": "TradeDepot"}])
    plan = {"buildable": True,
            "site": {"pos": [40, 40, 100], "wagon_path_length": 37},
            "material": {"stock": "stone_units"},
            "summary": "buildable at (40, 40, 100)"}
    lines = trade_snapshot_lines(state, buy=[], sell=[],
                                 depot_plan=plan)
    assert "depot #12" in lines[0]
    assert "Plan:" not in lines[0]


def test_snapshot_lines_depot_plan_malformed_site_is_refused():
    # A buildable flag with an unreadable site is a refusal, not
    # a buildable line — the site is what the model would act on.
    plan = {"buildable": True, "site": "not a dict",
            "material": {"stock": "stone_units"},
            "summary": "buildable at (40, 40, 100)"}
    lines = trade_snapshot_lines(_state(), buy=[], sell=[],
                                 depot_plan=plan)
    assert "Plan refused: buildable at (40, 40, 100)" in lines[0]


# -- depot radius refusal -------------------------------------------------
# The depot derivation passes its search radius to the finder. A
# radius the finder could not honour (the map edge cut it) is a
# refusal with the radius named, never a plan built on a smaller
# search than the caller asked for.


def test_plan_depot_refuses_a_radius_the_finder_could_not_honour():
    plan = plan_depot(_state(), [_site()], radius=20,
                      radius_honored=False,
                      radius_clipped={"west": 15, "north": 15})
    assert plan["buildable"] is False
    assert plan["site"] is None
    assert any("cannot be honoured" in r and "west 15" in r
               for r in plan["refusals"])
    assert plan["radius"] == 20
    assert plan["radius_honored"] is False
    assert plan["radius_used"] == 5


def test_plan_depot_unhonoured_radius_picks_no_site_even_when_legal():
    plan = plan_depot(_state(), [_site()], radius=20,
                      radius_honored=False)
    assert plan["site"] is None
    assert plan["buildable"] is False


def test_plan_depot_carries_the_radius_on_success():
    plan = plan_depot(_state(), [_site()], radius=20,
                      radius_honored=True, radius_clipped={})
    assert plan["buildable"] is True
    assert plan["radius"] == 20
    assert plan["radius_honored"] is True
    assert plan["radius_clipped"] == {}
    assert plan["radius_used"] == 20


def test_plan_depot_radius_fields_absent_when_no_radius_given():
    plan = plan_depot(_state(), [_site()])
    assert "radius" not in plan
    assert "radius_honored" not in plan


# -- depot radius refusal on the clean base -------------------------------
# The parked track/depot-plan-radius branch ran the finder on a clean
# base (region2-00125-04-01, anchor (93,105), surface z 175) at r20 and
# r30 and wagon-probed the r30 rects. The live geometry is replayed
# here as data: radius 30 renders, is honoured by the map, and every
# rect is still refused by the site gates (open sky, no wagon path, no
# stockpile). This test pins the honest outcome on that base, so a
# later change cannot turn it into "no site within the radius".

def _clean_base_r30_sites():
    # proof/depot-plan-radius/live-proof.jsonl, variant B/D/F:
    # [112,101,175] [113,101,175] [114,105,175] [114,104,175]
    # [114,106,175]; edge distances are derived from the 192x192 map.
    return [
        _site(pos=(112, 101, 175), inside=False,
              wagon_accessible=False, parking_free=False,
              edge_distance=79, near_stockpile=None),
        _site(pos=(113, 101, 175), inside=False,
              wagon_accessible=False, edge_distance=78,
              near_stockpile=None),
        _site(pos=(114, 105, 175), inside=False,
              wagon_accessible=False, edge_distance=77,
              near_stockpile=None),
        _site(pos=(114, 104, 175), inside=False,
              wagon_accessible=False, edge_distance=77,
              near_stockpile=None),
        _site(pos=(114, 106, 175), inside=False,
              wagon_accessible=False, edge_distance=77,
              near_stockpile=None),
    ]


def test_clean_base_depot_plan_refuses_every_r30_site_by_name():
    plan = plan_depot(_state(), _clean_base_r30_sites(), radius=30,
                      radius_honored=True, radius_clipped={})
    assert plan["buildable"] is False
    assert plan["site"] is None
    refusal = " | ".join(plan["refusals"])
    assert "no legal depot site" in refusal
    assert refusal.count("site at") == 5
    # `inside` is not a gate (Mikey, 2026-12-09: a depot is legal
    # outdoors), so an open-sky site is refused by the other gates.
    assert "not inside the fort" not in refusal
    assert "no wagon path from the map edge" in refusal
    assert "near_stockpile unknown" in refusal
    assert "no 3x4 parking space" in refusal


def test_clean_base_radius_is_honoured_so_the_sites_are_the_block():
    plan = plan_depot(_state(), _clean_base_r30_sites(), radius=30,
                      radius_honored=True, radius_clipped={})
    assert plan["radius_honored"] is True
    assert plan["radius_used"] == 30
    assert not any("cannot be honoured" in r for r in plan["refusals"])


def test_clean_base_r20_sites_are_refused_by_the_same_gates():
    # The finder's r20 search on this base returned hilltop rects at
    # z 176 (surface+1), also open to the sky; the refusal names the
    # gates, not the radius.
    r20 = [_site(pos=(93, 87, 176), inside=False,
                 wagon_accessible=False, edge_distance=87,
                 near_stockpile=None)]
    plan = plan_depot(_state(), r20, radius=20,
                      radius_honored=True, radius_clipped={})
    assert plan["buildable"] is False
    assert plan["site"] is None
    # Refused for the wagon path (and the other real gates), not for
    # standing under the open sky.
    assert "no wagon path from the map edge" in " | ".join(
        plan["refusals"])
    assert "not inside the fort" not in " | ".join(plan["refusals"])


def test_outdoor_site_is_legal_when_the_wagon_path_is_real():
    # Mikey, 2026-12-09: a DF trade depot may stand outdoors. A site
    # exposed to the open sky, with a real 3-wide wagon route to the
    # map edge, 3x4 parking, near the stockpile, off the corridor, is
    # a legal depot site.
    site = _site(pos=(60, 80, 65), inside=False, wagon_accessible=True,
                 parking_free=True, edge_distance=40,
                 near_stockpile=True, blocks_corridor=False)
    result = depot_site_ok(site)
    assert result["ok"] is True, result["summary"]
    assert result["refusals"] == []


def test_outdoor_site_without_an_inside_key_is_not_refused_for_it():
    site = _site(pos=(60, 80, 65), wagon_accessible=True,
                 parking_free=True, edge_distance=40,
                 near_stockpile=True, blocks_corridor=False)
    site.pop("inside", None)
    result = depot_site_ok(site)
    assert result["ok"] is True, result["summary"]
    assert not any("inside" in r for r in result["refusals"])


def test_plan_depot_rejects_a_bad_radius():
    with pytest.raises(ValueError):
        plan_depot(_state(), [_site()], radius=-1)
    with pytest.raises(ValueError):
        plan_depot(_state(), [_site()], radius_honored="yes")


# -- agreement presentation ----------------------------------------------
# plan_agreement is pure and was never presented. agreement_presentation
# is what the agent sees in the liaison meeting: a headline naming the
# requests, and the named options with their cost.


def _agreement_plan(**over):
    plan = {"requests": [
        {"item": "steel bars", "want": 20, "reason": "unblocking"},
        {"item": "flux stone", "want": 20, "reason": "unblocking"},
        {"item": "books", "want": 5, "reason": "value_density"},
    ], "warnings": [], "summary": "agreement requests 3 items"}
    plan.update(over)
    return plan


def test_agreement_presentation_names_the_plan_and_its_options():
    out = agreement_presentation(_agreement_plan(), race="dwarf")
    assert out["ready"] is True
    assert out["race"] == "dwarf"
    assert len(out["requests"]) == 3
    assert "steel bars" in out["headline"]
    assert "3 item(s)" in out["headline"]
    names = [o["option"] for o in out["options"]]
    assert names == ["accept_plan", "request_fewer", "skip_agreement"]
    assert out["recommendation"] == "accept_plan"
    assert "accept_plan" in out["summary"]


def test_agreement_presentation_warning_comes_first():
    out = agreement_presentation(_agreement_plan(
        warnings=["food: a survival item"]), race="elf")
    assert out["warnings"] == ["food: a survival item"]
    assert "1 warning(s)" in out["headline"]
    assert out["options"][0]["option"] == "drop_warned_items"
    assert "survival item" in out["options"][0]["reason"]
    assert out["recommendation"] == "drop_warned_items"


def test_agreement_presentation_empty_plan_asks_for_nothing():
    out = agreement_presentation({"requests": [], "warnings": [],
                                 "summary": "nothing"}, race="dwarf")
    assert out["ready"] is True
    assert out["requests"] == []
    assert "request nothing" in out["headline"]
    assert [o["option"] for o in out["options"]] == ["accept_plan"]


def test_agreement_presentation_without_a_plan_is_honest():
    out = agreement_presentation(None)
    assert out["ready"] is False
    assert "no plan yet" in out["headline"]
    assert [o["option"] for o in out["options"]] == [
        "surface_without_plan"]
    assert out["recommendation"] == "surface_without_plan"


def test_agreement_presentation_caps_the_headline():
    out = agreement_presentation(_agreement_plan(), max_shown=1)
    assert "steel bars" in out["headline"]
    assert "flux stone" not in out["headline"]
    assert "+2 more" in out["headline"]


def test_agreement_presentation_refuses_a_malformed_plan():
    bad = {"requests": [{"want": 3, "reason": "x"}], "warnings": []}
    with pytest.raises(ValueError):
        agreement_presentation(bad)
    with pytest.raises(ValueError):
        agreement_presentation({"requests": "steel", "warnings": []})
    with pytest.raises(ValueError):
        agreement_presentation(_agreement_plan(), max_shown=0)


def test_snapshot_trade_section_presents_the_agreement():
    pres = agreement_presentation(_agreement_plan())
    lines = trade_snapshot_lines(_state(), buy=[], sell=[],
                                 agreement=pres)
    assert len(lines) == 4
    assert lines[3].startswith("Agreement: trade agreement with the")
    assert "accept_plan" in lines[3]
    assert "skip_agreement" in lines[3]
    # Without an agreement the section stays three lines.
    assert len(trade_snapshot_lines(_state(), buy=[], sell=[])) == 3


def test_plan_depot_radius_validation_table():
    for kwargs in (
            {"radius": 2}, {"radius": 31}, {"radius": True},
            {"radius": 20, "radius_honored": True,
             "radius_clipped": {"west": 5}},
            {"radius_honored": False},
            {"radius_clipped": {"west": 5}},
            {"radius": 20, "radius_honored": False,
             "radius_clipped": {"up": 5}},
            {"radius": 20, "radius_honored": False,
             "radius_clipped": {"west": 0}},
            {"radius": 20, "radius_honored": False,
             "radius_clipped": {"west": 21}},
            {"radius": 20, "radius_honored": False,
             "radius_clipped": {"west": True}},
            {"radius": 20, "radius_clipped": [("west", 5)]},
    ):
        with pytest.raises(ValueError):
            plan_depot(_state(), [_site()], **kwargs)


def test_agreement_presentation_malformed_table():
    for bad in (
            _agreement_plan(warnings="food is survival"),
            _agreement_plan(warnings=[42]),
            _agreement_plan(requests=[
                {"item": "steel", "want": 0, "reason": "x"}]),
            _agreement_plan(requests=[
                {"item": "steel", "want": -3, "reason": "x"}]),
            _agreement_plan(requests=[
                {"item": " ", "want": 3, "reason": "x"}]),
            _agreement_plan(requests=[
                {"item": "steel", "want": 3, "reason": "x"},
                {"item": "steel", "want": 1, "reason": "y"}]),
    ):
        with pytest.raises(ValueError):
            agreement_presentation(bad)
