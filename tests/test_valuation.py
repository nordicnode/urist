"""Offline tests for valuation.py.

Pure logic over fabricated probe records: no game, no daemon,
no RPC. Hand-computed values follow the wiki's "Item value"
page (DF2014, local DF wiki export) — base x material x
quality multiplier (floored) + quality bonus + decorations:

    quality:  0 -> x1 +0     1 -> x11/10 +3   2 -> x6/5 +6
              3 -> x4/3 +10  4 -> x3/2 +15    5 -> x2 +30
              artifact -> x20 +300

NOTE on the quality table: the older 23a/40d wiki pages give
x2/x3/x4/x5/x12 (artifact x120). The DF2014 page gives the
table above and the meal worked example on the same page uses
it (11/10, 6/5, 4/3...). A well-crafted copper goblet is 25
here (floor(10x2x11/10)+3); the old table would say 40. The
live-vs-estimate check (value_match) is the arbiter — if
quality items mismatch live, this table (not the live read)
is what needs correcting.
"""

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.trading import build_sell_list
from dfagent_harness.valuation import (
    category_for_type,
    compute_meal_value,
    compute_stack_value,
    compute_unit_value,
    estimate_value,
    material_kind,
    normalise_item_record,
    parse_item_values_probe,
    to_sell_list_goods,
)


def _rec(**over):
    rec = {
        "id": 1, "type": "GOBLET", "subtype": 0, "name": "copper goblet",
        "material": "INORGANIC:COPPER", "mat_type": 0, "mat_index": 1,
        # Live shape (VG-2): getItemBaseValue already includes
        # the material multiplier — copper goblet base is
        # 10 form x 2 copper = 20, not the pure form 10.
        "material_value": 2, "quality": 0, "stack_size": 1,
        "value": 20, "base_value": 20, "weight": 2,
        "weight_source": "calculateWeight",
        "artifact": False, "foreign": False, "on_ground": False,
        "in_container": False, "empty": None, "can_trade": True,
        "mandated": False, "container_material": None,
        "decorations": [], "meal_ingredients": None,
    }
    rec.update(over)
    return rec


# -- the formula, hand-computed ----------------------------------------------

def test_plain_item():
    # Granite mug: 10 x 1 x 1 + 0.
    assert compute_unit_value(10, 1) == 10


def test_quality_levels():
    # Well-crafted copper goblet: floor(10x2x11/10)+3 = 25.
    assert compute_unit_value(10, 2, 1) == 25
    # Finely-crafted steel statue: floor(25x30x6/5)+6 = 906.
    assert compute_unit_value(25, 30, 2) == 906
    # Superior iron mechanism: floor(30x10x4/3)+10 = 410.
    assert compute_unit_value(30, 10, 3) == 410
    # Exceptional silver ring: floor(10x10x3/2)+15 = 165.
    assert compute_unit_value(10, 10, 4) == 165
    # Masterful gold crown: floor(10x30x2)+30 = 630.
    assert compute_unit_value(10, 30, 5) == 630


def test_artifact_grade():
    # Granite statue, artifact: floor(25x1x20)+300 = 800.
    # The artifact row replaces the masterful row, even at
    # quality 5 (an artifact IS masterful quality).
    assert compute_unit_value(25, 1, 5, artifact=True) == 800
    assert compute_unit_value(25, 1, 0, artifact=True) == 800


def test_decorated_item():
    # Granite figurine (10) + gold band (10x30) = 310.
    deco = [{"base": 10, "material_value": 30, "quality": 0}]
    assert compute_unit_value(10, 1, 0, deco) == 310
    # Decoration quality applies to the decoration alone:
    # well-crafted gold band is floor(10x30x11/10)+3 = 333.
    deco = [{"base": 10, "material_value": 30, "quality": 1}]
    assert compute_unit_value(10, 1, 0, deco) == 10 + 333


def test_gem_decoration_base_20():
    # Copper ring (10x2=20) + ruby stud (20x40=800) = 820.
    deco = [{"base": 20, "material_value": 40, "quality": 0,
             "gem": True}]
    assert compute_unit_value(10, 2, 0, deco) == 820


def test_ammo_decorations_divided_by_30():
    # 25 iron bolts, unit 1x10=10, silver band 10x10=100 per
    # decoration set; (100 // 30) = 3 added per unit, so the
    # stack is (10 + 3) x 25 = 325.
    deco = [{"base": 10, "material_value": 10, "quality": 0}]
    assert compute_stack_value(1, 10, 25, 0, deco,
                               item_type="AMMO") == 325


def test_stack_multiplies_unit_value():
    # 5 plump helmets: 2 x 2 = 4 each, 20 the stack.
    assert compute_stack_value(2, 2, 5) == 20
    # 0-size stack is 0, not an error.
    assert compute_stack_value(10, 2, 0) == 0


def test_zero_base_value_edge_cases():
    # Remains: base 0 at quality 0 is 0.
    assert compute_unit_value(0, 1, 0) == 0
    # A seed: base 1 x 1 = 1.
    assert compute_unit_value(1, 1, 0) == 1


def test_meal_worked_example_from_wiki():
    # The wiki's exact example: a well-prepared stack of 11
    # mussel roasts from 5 finely-minced cow cheese (10), 3
    # finely-minced llama tripe (2), 1 finely-minced llama
    # sweetbread (2) and 2 superiorly minced mussels (2).
    # Meal part: floor(1x1x11/10)+3 = 4. Ingredients:
    # floor(10x1x6/5)=12, floor(2x1x6/5)=2, floor(2x1x6/5)=2,
    # floor(2x1x4/3)=2; (12+2+2+2)//4 = 4. Per meal 8, x11 = 88.
    ings = [
        {"base": 10, "material_value": 1, "quality": 2},
        {"base": 2, "material_value": 1, "quality": 2},
        {"base": 2, "material_value": 1, "quality": 2},
        {"base": 2, "material_value": 1, "quality": 3},
    ]
    assert compute_meal_value(1, 1, ings, 11) == 88


def test_meal_simple():
    # Well-prepared, main material 2: floor(1x2x11/10)+3 = 5.
    # One well-minced ingredient (2x2): floor(2x2x11/10) = 4.
    # Per meal 9.
    ings = [{"base": 2, "material_value": 2, "quality": 1}]
    assert compute_meal_value(1, 2, ings, 1) == 9


# -- formula input validation ------------------------------------------------

@pytest.mark.parametrize("fn,kwargs", [
    (compute_unit_value, {"base_value": -1, "material_value": 1}),
    (compute_unit_value, {"base_value": 10, "material_value": -1}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "quality": -1}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "quality": 6}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "quality": 1, "artifact": True,
                          "decorations": [{"base": 10,
                                           "material_value": -1,
                                           "quality": 0}]}),
    (compute_stack_value, {"base_value": 10, "material_value": 1,
                           "stack_size": -1}),
    (compute_meal_value, {"meal_quality": 1,
                          "main_material_value": 1,
                          "ingredients": [],
                          "stack_size": 1}),
    (compute_meal_value, {"meal_quality": 1,
                          "main_material_value": 1,
                          "ingredients": [{"base": 10,
                                           "material_value": 1,
                                           "quality": 9}],
                          "stack_size": 1}),
])
def test_formula_rejects_bad_values(fn, kwargs):
    with pytest.raises(ValueError):
        fn(**kwargs)


@pytest.mark.parametrize("fn,kwargs", [
    (compute_unit_value, {"base_value": "10", "material_value": 1}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "quality": "1"}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "quality": True}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "decorations": "gold band"}),
    (compute_unit_value, {"base_value": 10, "material_value": 1,
                          "decorations": [{"base": 10,
                                           "material_value": "30",
                                           "quality": 0}]}),
    (compute_stack_value, {"base_value": 10, "material_value": 1,
                           "stack_size": 1.5}),
    (compute_meal_value, {"meal_quality": 1,
                          "main_material_value": 1,
                          "ingredients": "cheese",
                          "stack_size": 1}),
])
def test_formula_rejects_wrong_types(fn, kwargs):
    with pytest.raises(TypeError):
        fn(**kwargs)


# -- estimate_value ------------------------------------------------------------

def test_estimate_from_record():
    # Well-crafted copper goblet, stack of 3: 25 x 3 = 75.
    rec = _rec(quality=1, stack_size=3, value=75)
    assert estimate_value(rec) == 75


def test_estimate_uses_base_table_when_probe_omits_it():
    rec = _rec(base_value=None, quality=0, value=20)
    assert estimate_value(rec) == 20


def test_estimate_probe_base_does_not_double_count_material():
    # VG-2 live numbers: copper pick base 44 (22x2), iron pick
    # base 220 (22x10). Estimate is the base itself at quality
    # 0 — multiplying by material_value again gave 88 / 2200.
    rec = _rec(name="copper pick", type="WEAPON", base_value=44,
               material_value=2, value=44)
    assert estimate_value(rec) == 44
    assert normalise_item_record(rec)["value_match"] is True
    rec = _rec(name="iron pick", type="WEAPON",
               material="INORGANIC:IRON", base_value=220,
               material_value=10, value=220)
    assert estimate_value(rec) == 220
    # Quality applies to the material-inclusive base:
    # well-crafted copper goblet floor(20x11/10)+3 = 25.
    assert estimate_value(_rec(quality=1)) == 25


def test_estimate_none_when_an_input_is_missing():
    # No material value but a probe base: estimable (VG-2/3 —
    # material_value was None for every live record and killed
    # value_match; the probe base needs no material value).
    assert estimate_value(_rec(material_value=None)) == 20
    # No material value and no probe base: unestimable, never 0.
    assert estimate_value(
        _rec(material_value=None, base_value=None)) is None
    # No base value and an unmapped type: unestimable.
    assert estimate_value(_rec(base_value=None, type="WIDGET")) is None
    # No stack size: unestimable.
    rec = _rec()
    del rec["stack_size"]
    assert estimate_value(rec) is None


def test_estimate_none_when_a_decoration_is_unpriced():
    rec = _rec(decorations=[{"material_value": None, "quality": 0}])
    out = normalise_item_record(rec)
    assert out["decorations_incomplete"] is True
    assert out["estimated_value"] is None
    assert out["value_match"] is None


# -- normalise_item_record -----------------------------------------------------

def test_normalise_attaches_estimate_and_match():
    out = normalise_item_record(_rec(value=20))
    assert out["estimated_value"] == 20
    assert out["value_match"] is True
    out = normalise_item_record(_rec(value=21))
    assert out["value_match"] is False
    # No live value: kept as None, never priced on the estimate.
    out = normalise_item_record(_rec(value=None))
    assert out["value"] is None
    assert out["estimated_value"] == 20
    assert out["value_match"] is None


def test_normalise_live_zero_is_kept():
    # A 0-value item (e.g. a seed the game values at 0 in this
    # context) stays 0; the estimate never overwrites it.
    rec = _rec(type="SEEDS", base_value=1, material_value=1,
               stack_size=1, value=0)
    out = normalise_item_record(rec)
    assert out["value"] == 0
    assert out["estimated_value"] == 1
    assert out["value_match"] is False


def test_normalise_missing_quality_defaults_to_zero():
    rec = _rec(quality=None)
    out = normalise_item_record(rec)
    assert out["quality"] == 0


def test_normalise_unreadable_mandate_fails_closed():
    # An unreadable mandate check (None, or the key absent)
    # refuses the item: selling a mandated good is a game
    # penalty, so unknown means mandated, never free.
    assert normalise_item_record(_rec(mandated=None))["mandated"] is True
    rec = _rec()
    del rec["mandated"]
    assert normalise_item_record(rec)["mandated"] is True


# Malformed-input table (repo rule): every bad shape raises
# loudly instead of producing a half-read record.
@pytest.mark.parametrize("bad", [
    None, [], "record", 5, True,
])
def test_normalise_rejects_non_dict(bad):
    with pytest.raises(TypeError):
        normalise_item_record(bad)


@pytest.mark.parametrize("field", [
    "id", "type", "name", "material", "stack_size",
])
def test_normalise_rejects_missing_required(field):
    rec = _rec()
    del rec[field]
    with pytest.raises(TypeError):
        normalise_item_record(rec)


def test_normalise_rejects_missing_value_key():
    # "value" must be present-or-None, never absent: the probe
    # always emits the key (None when getValue failed).
    rec = _rec()
    del rec["value"]
    with pytest.raises(ValueError):
        normalise_item_record(rec)


@pytest.mark.parametrize("field,bad", [
    ("id", "1"), ("id", True), ("id", 1.5),
    ("type", 7), ("name", None), ("material", 3),
    ("quality", "1"), ("quality", True), ("quality", 1.5),
    ("stack_size", "1"), ("value", "20"), ("value", True),
    ("weight", "2"), ("base_value", 10.5),
    ("artifact", 1), ("mandated", "no"),
    ("decorations", "gold band"),
    ("decorations", [{"base": 10, "material_value": "30",
                      "quality": 0}]),
    ("meal_ingredients", [{"base": 10, "material_value": 1,
                           "quality": "2"}]),
])
def test_normalise_rejects_wrong_types(field, bad):
    with pytest.raises(TypeError):
        normalise_item_record(_rec(**{field: bad}))


@pytest.mark.parametrize("field,bad", [
    ("quality", -1), ("quality", 6),
    ("stack_size", -1),
    ("value", -1), ("weight", -1),
    ("material_value", -1), ("base_value", -1),
    ("decorations", [{"base": -10, "material_value": 30,
                      "quality": 0}]),
    ("decorations", [{"base": 10, "material_value": 30,
                      "quality": 6}]),
    ("meal_ingredients", [{"base": -1, "material_value": 1,
                           "quality": 0}]),
])
def test_normalise_rejects_bad_values(field, bad):
    with pytest.raises(ValueError):
        normalise_item_record(_rec(**{field: bad}))


# -- parse_item_values_probe ---------------------------------------------------

def test_parse_probe_json_string_and_dict():
    payload = {"ok": True, "section": "item_values",
               "items": [_rec(), _rec(id=2, stack_size=5, value=100)],
               "total": 2, "valued": 2, "unvalued": 0}
    import json
    assert len(parse_item_values_probe(json.dumps(payload))) == 2
    assert len(parse_item_values_probe(payload)) == 2
    assert parse_item_values_probe({"ok": True, "section": "item_values",
                                    "items": []}) == []


@pytest.mark.parametrize("bad", [
    {"ok": False, "section": "item_values", "error": "boom",
     "items": []},
    {"ok": True, "section": "wealth", "items": []},
    {"ok": True, "section": "item_values"},
    {"ok": True, "section": "item_values", "items": {}},
    {"ok": True, "section": "item_values",
     "items": [_rec(value="20")]},
    {"ok": True, "section": "item_values", "items": [None]},
    "not json at all",
    "[1, 2]",
    42,
])
def test_parse_probe_rejects_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        parse_item_values_probe(bad)


# -- material_kind / category_for_type ----------------------------------------

@pytest.mark.parametrize("token,kind", [
    ("INORGANIC:GRANITE", "stone"),
    ("INORGANIC:IRON", "metal"),  # VG-3: was "stone" live
    ("INORGANIC:COPPER", "metal"),
    ("INORGANIC:STEEL", "metal"),
    ("INORGANIC:STERLING_SILVER", "metal"),
    ("INORGANIC:CALCITE", "flux stone"),  # are both elf-safe
    ("INORGANIC:LIMESTONE", "flux stone"),
    ("WOOD:OAK", "wood"),
    ("PLANT:PLUMP_HELMET", "plant"),
    ("CREATURE:DOG:LEATHER", "leather"),
    ("CREATURE:CAT:BONE", "bone"),
    ("GLASS_GREEN", "green_glass"),
    ("GLASS_CLEAR", "clear_glass"),
    ("INORGANIC:UNKNOWN_STONE", "stone"),
    ("UNKNOWN", "unknown"),
])
def test_material_kind(token, kind):
    assert material_kind(token) == kind


@pytest.mark.parametrize("type_,category", [
    ("GOBLET", "other"), ("DRINK", "drink"), ("MEAT", "food"),
    ("WOOD", "wood"), ("CLOTH", "cloth"), ("LEATHER", "leather"),
    ("BAR", "bars"), ("BOULDER", "stone"), ("SEEDS", "seeds"),
    ("AMMO", "ammo"), ("WEAPON", "weapons"),
])
def test_category_for_type(type_, category):
    assert category_for_type(type_) == category


# -- to_sell_list_goods ---------------------------------------------------------

def test_grouping_sums_stacks_and_counts_units():
    goods = to_sell_list_goods([
        _rec(id=1, stack_size=1, value=20, weight=2),
        _rec(id=2, stack_size=2, value=40, weight=4),
    ])
    assert len(goods) == 1
    good = goods[0]
    assert good["value"] == 60
    assert good["weight"] == 6
    assert good["count"] == 3
    assert good["category"] == "other"
    assert good["material"] == "metal"
    assert good["type"] == "GOBLET"


def test_grouping_splits_on_quality():
    goods = to_sell_list_goods([
        _rec(id=1, quality=0, value=20),
        _rec(id=2, quality=1, value=25),
    ])
    assert len(goods) == 2


def test_grouping_keeps_unvalued_and_unweighed_goods_unpriced():
    goods = to_sell_list_goods([_rec(value=None)])
    assert goods[0]["value"] is None
    goods = to_sell_list_goods([_rec(weight=None)])
    assert goods[0]["weight"] is None


def test_grouping_flags():
    goods = to_sell_list_goods([
        _rec(name="artifact goblet", artifact=True),
        _rec(id=2, name="mandated goblet", mandated=True),
        _rec(id=3, name="flux goblet", material="INORGANIC:CALCITE"),
        _rec(id=4, name="empty barrel", type="BARREL", empty=True),
        _rec(id=5, name="full barrel", type="BARREL", empty=False),
        _rec(id=6, name="untradable goblet", can_trade=False),
    ])
    by_name = {g["name"]: g for g in goods}
    assert by_name["artifact goblet"]["artifact"] is True
    assert by_name["mandated goblet"]["mandated"] is True
    assert by_name["flux goblet"]["material"] == "flux stone"
    assert by_name["empty barrel"]["is_container"] is True
    assert by_name["empty barrel"]["empty"] is True
    assert by_name["full barrel"]["empty"] is False
    assert by_name["untradable goblet"]["can_trade"] is False


def test_grouping_banned_tokens():
    goods = to_sell_list_goods(
        [_rec(material="WOOD:OAK")], banned_tokens={"wood"})
    assert goods[0]["contains_banned"] is True
    goods = to_sell_list_goods(
        [_rec(material="INORGANIC:COPPER")], banned_tokens={"wood"})
    assert goods[0]["contains_banned"] is False


def test_grouping_rejects_malformed_records():
    with pytest.raises(ValueError):
        to_sell_list_goods([None])
    with pytest.raises(ValueError):
        to_sell_list_goods([_rec(value="20")])


# -- end to end: probe records -> goods -> real sell list ----------------------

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


def test_probe_goods_feed_the_real_sell_list():
    goods = to_sell_list_goods([
        _rec(id=1, stack_size=10, value=200, weight=20),
        _rec(id=2, type="BARREL", name="oak barrel",
             material="WOOD:OAK", material_value=1, base_value=10,
             stack_size=1, value=10, weight=10, empty=True),
    ])
    result = build_sell_list(_state(), goods)
    assert len(result["sell"]) == 2
    assert result["sell"][0]["name"] == "copper goblet"
    assert result["sell"][0]["density"] == 10.0
    # The wooden barrel is a container and empty, so it lands in
    # sell, not never_sell (no race given, so no elf refusal).
    assert result["never_sell"] == []


def test_grouping_weight_zero_counts_one_per_stack():
    # VG-4: light goods read weight 0 (under 1 whole unit).
    # Each such stack counts weight 1 (upper bound), so the
    # group is priced instead of refused.
    goods = to_sell_list_goods([
        _rec(id=1, name="silk glove", type="GLOVES", value=30,
             weight=0, stack_size=1),
        _rec(id=2, name="silk glove", type="GLOVES", value=30,
             weight=0, stack_size=1),
    ])
    assert goods[0]["weight"] == 2
    result = build_sell_list(_state(), goods)
    assert [g["name"] for g in result["sell"]] == ["silk glove"]
    assert result["sell"][0]["density"] == 30.0


def test_refuse_and_zero_value_never_offered():
    # VG-6 live: partial skeletons, body parts, "Remains"
    # (value 0.0) were on the sell list.
    goods = to_sell_list_goods([
        _rec(id=1, name="Remains", type="REMAINS", value=0,
             base_value=0, weight=0),
        _rec(id=2, name="dwarf left lower leg",
             type="CORPSEPIECE", value=5, base_value=0, weight=3),
        _rec(id=3, name="partial skeleton", type="CORPSE",
             value=5, base_value=0, weight=10),
    ])
    assert [g["category"] for g in goods] == ["refuse"] * 3
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    assert len(result["never_sell"]) == 3


def test_essentials_and_drink_reserve_not_offered():
    # VG-6 live shape: only iron anvil, both copper picks,
    # dwarven wine while drink is scarce.
    goods = to_sell_list_goods([
        _rec(id=1, name="iron anvil", type="ANVIL",
             material="INORGANIC:IRON", material_value=10,
             base_value=100, value=100, weight=78),
        _rec(id=2, name="copper pick", type="WEAPON",
             base_value=44, value=44, weight=5, stack_size=2),
        _rec(id=3, name="dwarven wine", type="DRINK",
             material="PLANT:PLUMP_HELMET:DRINK",
             material_value=2, base_value=2, value=50,
             weight=2, stack_size=25),
    ])
    result = build_sell_list(_state(), goods)
    assert result["sell"] == []
    reasons = {g["name"]: " ".join(g["reasons"])
               for g in result["never_sell"]}
    assert "essential anvil" in reasons["iron anvil"]
    assert "essential pick" in reasons["copper pick"]
    assert "reserve" in reasons["dwarven wine"]


def test_surplus_essentials_can_sell():
    # 5 picks in one group, keep 2: selling the group of 3
    # leaves 2, so it is offered; the group of 2 would leave
    # 3 and is also offered (per-group semantics, as reserves).
    goods = to_sell_list_goods([
        _rec(id=1, name="copper pick", type="WEAPON",
             base_value=44, value=132, weight=15, stack_size=3),
        _rec(id=2, name="iron pick", type="WEAPON",
             material="INORGANIC:IRON", material_value=10,
             base_value=220, value=440, weight=10, stack_size=2),
        _rec(id=3, name="iron anvil", type="ANVIL",
             material="INORGANIC:IRON", material_value=10,
             base_value=100, value=100, weight=78),
        _rec(id=4, name="steel anvil", type="ANVIL",
             material="INORGANIC:STEEL", material_value=30,
             base_value=300, value=300, weight=78),
    ])
    result = build_sell_list(_state(), goods)
    assert {g["name"] for g in result["sell"]} == {
        "copper pick", "iron pick", "iron anvil", "steel anvil"}


@pytest.mark.parametrize("field,bad", [
    ("base_value", "20"), ("base_value", True),
    ("material_value", "2"), ("material_value", 2.5),
])
def test_estimate_rejects_malformed_probe_base(field, bad):
    with pytest.raises(TypeError):
        estimate_value(_rec(**{field: bad}))


def test_estimate_rejects_negative_material_value():
    with pytest.raises(ValueError):
        estimate_value(_rec(material_value=-1))


def test_probe_lua_reads_material_value_field():
    # VG-3 regression guard: df.material's field is
    # material_value; .material.value read nil live for all
    # 3,132 records. No Lua interpreter on the VM, so this
    # source check plus live re-probe is the guard.
    repo = Path(__file__).resolve().parent.parent
    lua = (repo / "src" / "dfagent_harness" / "lua"
           / "probe_item_values.lua").read_text()
    assert "decoded.material.material_value" in lua


def test_probe_lua_references_only_real_item_types():
    """The probe Lua must not name an item_type that does not exist.

    Regression for the live failure 2026-11-29: probe_item_values.lua
    referenced df.item_type.BAG, which is not in the 0.47.05 enum
    (91 types in the fixture, 92 live values incl. NONE at -1,
    live-verified) — the CONTAINERS table constructor
    failed with "table index is nil" and the whole probe returned
    ok: False. There is no Lua interpreter on this VM, so the live
    run is the first parse; this test is the offline guard.
    """
    repo = Path(__file__).resolve().parent.parent
    enums = json.loads(
        (repo / "tests" / "fixtures"
         / "runtime-enums-0.47.05-r8.json").read_text())
    real = set(enums["item_types"])
    lua = (repo / "src" / "dfagent_harness" / "lua"
           / "probe_item_values.lua").read_text()
    refs = set(re.findall(r"df\.item_type\.([A-Z_]+)", lua))
    assert refs, "probe references no item types at all?"
    assert refs <= real, (
        f"probe names item_type values that do not exist in 0.47.05: "
        f"{sorted(refs - real)}")
