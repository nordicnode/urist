"""VG-17 food counter blind to fruit (PLANT_GROWTH) and counting
inedibles as food.

Live grounding (coordinator probes fp-food*.lua, 2026-11-30
~04:33-05:05 UTC, paused 04-22 fort, tick 126939): the collect's
"food" counter read 19u / 11 stacks, of which only 2 units were
edible raw (chicory); 5 were rotten, 4 forbidden, 8 process-only
(finger millet / hemp / bitter vetch — mill/cook-only). Meanwhile
the game's own ANY_EDIBLE_RAW vector held 327 units of PLANT_GROWTH
fruit (176 stacks: bilberry/peach/raspberry), all IN_PLAY, loose
on the ground, unforbidden, unrotten — none counted. True
edible-raw stock: 329 units. The planner gathered 53x for food
that was already there while believing food was scarce.

The fix, pinned here in the same fail-without-the-fix style as the
VG-14/VG-15 tests (a collect fixture must list the fruit in food
AND in edible_raw; a fixture of inedible-only stock must fire the
cook/gather the old counter suppressed):

(a) the Lua call shape, pinned statically — no Lua interpreter
    exists offline: PLANT_GROWTH + FOOD in the food_units /
    food_stacks sums (PLANT stays: legacy food_units still counts
    inedibles); the edible_raw membership set built from
    ANY_EDIBLE_RAW BEFORE the IN_PLAY loop; the edible_raw count
    inside the loop AFTER the trader-held check (trader-held
    fruit is excluded from both); edible_raw_units/stacks emitted
    in the stocks section; FOOD never gates the edible_raw count
    (the game's category holds raw edibles only — FP3's
    breakdown of all 177 ANY_EDIBLE_RAW stacks is PLANT +
    PLANT_GROWTH, no FOOD; cooked meals sit under ANY_GOOD_FOOD);
(b) materials.eat_now_units — the single "can eat now" rule
    (edible_raw + prepared meals from items.by_type, legacy
    food_units fallback for old collects), with its
    malformed-input table;
(c) the planner's survival food rules (1b, 1d, 2b) key on
    eat-now: the live 04-22 shape (food 346 / edible raw 329)
    fires no food action; inedible-only stock (food 300 /
    edible raw 2) fires cook (kitchen) / gather (no kitchen);
    meals-only stock (food 30 / edible raw 0 / FOOD 30) fires
    nothing; a collect predating edible_raw keeps the old
    food_units behavior;
(d) the snapshot/observe rendering carries "edible raw N";
(e) the stock_low event and the low_food attention item key on
    eat-now too.

Deliberately NOT changed (see INTEGRATION-VG17.md): the trend
rules (food_units burn rate), the trading survival floor, the
postcondition food checks, the cook material requirements
(food_stacks — fruit counts, correctly), the diary ledger
(trend history), gate 2 (drink-based), and the brew rules.
"""

import copy
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_attention import StubDetector, _state as _attention_state  # noqa: E402
from test_events import by_type, load_base  # noqa: E402
from test_planner import (  # noqa: E402
    _add_building,
    _set_stock,
    _sites,
    load_state,
)

from dfagent_harness import attention as at  # noqa: E402
from dfagent_harness import events as ev  # noqa: E402
from dfagent_harness.assembler import _stocks  # noqa: E402
from dfagent_harness.materials import eat_now_units  # noqa: E402
from dfagent_harness.observe import render_text  # noqa: E402
from dfagent_harness.planner import decide, state_summary  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "stocks.lua").read_text()

GATHER_BOX = (70, 87, 175, 92, 98, 175)


class TestStocksLua(unittest.TestCase):
    def test_food_sums_include_fruit_and_meals(self):
        # The food_units/food_stacks sums: every legacy type plus
        # PLANT_GROWTH (fruit) and FOOD (prepared meals). PLANT
        # stays in the sum — legacy food_units still counts
        # inedibles; only edible_raw tells the truth. The regex
        # ends at the next statement (local items): stone_units
        # used to follow the food sums, but since the phantom-
        # stone fix it is a loop accumulator declared before the
        # IN_PLAY loop, not a sum here.
        m = re.search(r"local food_units = (.*?)local food_stacks = (.*?)"
                      r"local items = dfh_arr\(\)", LUA, re.S)
        self.assertIsNotNone(m, "food sum block not found")
        for block in m.groups():
            for t in ("MEAT", "FISH", "FISH_RAW", "PLANT_GROWTH",
                      "CHEESE", "EGG", "FOOD"):
                self.assertIn(f"df.item_type.{t}", block,
                              f"{t} missing from a food sum")
            self.assertIn("df.item_type.PLANT)", block,
                          "plain PLANT missing from a food sum")

    def test_edible_raw_set_built_before_in_play_loop(self):
        # The ANY_EDIBLE_RAW membership set is built BEFORE the
        # IN_PLAY loop, so the trader filter inside the loop
        # applies to edible_raw exactly as to food.
        set_idx = LUA.index("ANY_EDIBLE_RAW")
        loop_idx = LUA.index(
            "for _, it in ipairs(df.global.world.items.other.IN_PLAY)")
        self.assertLess(set_idx, loop_idx,
                        "edible_raw set must be built before the loop")
        self.assertIn("edible_raw_set[it.id] = true", LUA)

    def test_edible_raw_counted_after_trader_check(self):
        # The edible_raw count sits inside the loop AFTER the
        # trader-held early-out — trader-held fruit is excluded
        # from both food and edible_raw — and before the loop's
        # continue label.
        trader_idx = LUA.index("if is_trader_held(it) then")
        inc_idx = LUA.index("edible_raw_units = edible_raw_units + qty")
        cont_idx = LUA.index("::continue::")
        self.assertLess(trader_idx, inc_idx)
        self.assertLess(inc_idx, cont_idx)
        self.assertIn("if edible_raw_set[it.id] and is_usable then", LUA)
        self.assertIn("edible_raw_stacks = edible_raw_stacks + 1", LUA)

    def test_edible_raw_emitted_in_stocks_section(self):
        self.assertIn("edible_raw_stacks = edible_raw_stacks", LUA)
        self.assertIn("edible_raw_units = edible_raw_units", LUA)

    def test_raw_food_stacks_is_food_minus_meals(self):
        # Live 2026-12-04: a manager-order meal consumes one RAW
        # stack, and food_stacks counts prepared meals — the cook
        # rules read raw_food_stacks (food_stacks minus FOOD) so
        # a fort on meals does not over-order.
        self.assertIn("raw_food_stacks = raw_food_stacks", LUA)
        self.assertIn(
            # Usable FOOD stacks since stocks-forbidden-audit.
            "local raw_food_stacks = food_stacks - "
            "getu(df.item_type.FOOD).stacks", LUA)

    def test_food_never_gates_edible_raw(self):
        # Corrected 2026-12-13 (stocks-forbidden-audit): FOOD
        # IS in ANY_EDIBLE_RAW (live meal 10529) — stocks.lua
        # filters it out when building the set, so the count
        # gate itself stays category+usable only and eat-now
        # adds meals exactly once.
        self.assertIn(
            "if it:getType() ~= df.item_type.FOOD then", LUA)
        gate = LUA[LUA.index("if edible_raw_set[it.id] and is_usable then"):
                   LUA.index("edible_raw_stacks = edible_raw_stacks + 1")]
        self.assertNotIn("FOOD", gate)


class TestEatNowUnits(unittest.TestCase):
    def test_live_0422_shape(self):
        # The live fort: food 346 (19 legacy + 327 fruit),
        # edible raw 329 (327 fruit + 2 chicory), no meals.
        self.assertEqual(
            eat_now_units({"food_units": 346,
                           "edible_raw_units": 329}, None), 329)

    def test_meals_added_from_items(self):
        self.assertEqual(
            eat_now_units(
                {"food_units": 30, "edible_raw_units": 0},
                {"by_type": [{"type": "FOOD", "units": 30}]}), 30)
        self.assertEqual(
            eat_now_units(
                {"food_units": 30, "edible_raw_units": 0},
                {"by_type": [{"type": "FOOD", "units": 30},
                             {"type": "PLANT_GROWTH", "units": 5}]}),
            30)

    def test_legacy_collect_falls_back_to_food_units(self):
        # A collect predating edible_raw_units reads as before —
        # old snapshots keep their old behavior, never a phantom
        # shortage.
        self.assertEqual(eat_now_units({"food_units": 300}, None), 300)
        self.assertEqual(eat_now_units({"food_units": 300}, {}), 300)

    def test_malformed_input_table(self):
        # Any function parsing untrusted input gets a
        # malformed-input test table (AGENTS.md): non-dict stocks,
        # non-int / bool keys, malformed items section, malformed
        # FOOD entries. Nothing raises; the answer degrades to
        # the legacy total or None (unknown, never zero).
        cases = [
            # (stocks, items, expected)
            (None, None, None),
            ("nope", None, None),
            ({}, None, None),
            ({"food_units": True}, None, None),
            ({"food_units": "300"}, None, None),
            ({"food_units": 300, "edible_raw_units": "329"}, None, 300),
            ({"food_units": 300, "edible_raw_units": True}, None, 300),
            ({"food_units": 300, "edible_raw_units": None}, None, 300),
            ({"edible_raw_units": 10}, "not-a-dict", 10),
            ({"edible_raw_units": 10}, {"by_type": "not-a-list"}, 10),
            ({"edible_raw_units": 10},
             {"by_type": [{"type": "FOOD"}]}, 10),
            ({"edible_raw_units": 10},
             {"by_type": [{"type": "FOOD", "units": {"x": 1}}]}, 10),
            ({"edible_raw_units": 10},
             {"by_type": [{"type": "FOOD", "units": [1]}]}, 10),
            ({"edible_raw_units": 10},
             {"by_type": [{"type": "FOOD", "units": "7"}]}, 17),
            ({"food_units": 5, "edible_raw_units": 2},
             {"by_type": [{"type": "FOOD", "units": 3}]}, 5),
        ]
        for stocks, items, expected in cases:
            with self.subTest(stocks=stocks, items=items):
                self.assertEqual(eat_now_units(stocks, items), expected)


class TestPlannerEatNow(unittest.TestCase):
    def _food_keys(self, decisions):
        return [d.goal_key for d in decisions
                if d.goal_key.startswith("food:")]

    def _live_state(self):
        # The live 04-22 collect shape: legacy food 19 + 327
        # fruit = 346; edible raw 329 (327 fruit + 2 chicory).
        state = load_state()
        _set_stock(state, food_units=346, food_stacks=187,
                   edible_raw_units=329, edible_raw_stacks=177)
        return state

    def test_live_0422_shape_fires_no_food_action(self):
        # The VG-17 bug, as a test: the old counter read food 19
        # and the planner gathered 53x for fruit that was already
        # there. With the fixed counter the same fort fires no
        # food action at all.
        decisions = decide(self._live_state(), sites=_sites())
        self.assertEqual(self._food_keys(decisions), [])

    def test_summary_eat_now(self):
        summary = state_summary(self._live_state())
        self.assertEqual(summary["edible_raw"], 329)
        self.assertEqual(summary["eat_now"], 329)
        self.assertEqual(summary["food"], 346)

    def test_summary_legacy_falls_back(self):
        state = load_state()
        _set_stock(state, food_units=300)
        summary = state_summary(state)
        self.assertEqual(summary["eat_now"], 300)

    def test_inedible_stock_cooks(self):
        # 300 inedible plants, 2 edible units: the old counter
        # read food 300 and stayed silent while dwarves starved.
        # Eat-now reads 2 — critical — so the kitchen cooks.
        state = load_state()
        _set_stock(state, food_units=300, food_stacks=40,
                   edible_raw_units=2, edible_raw_stacks=1)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        decisions = decide(state)
        cooks = [d for d in decisions if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)
        self.assertEqual(cooks[0].action, "manager_order_create")
        self.assertEqual(cooks[0].kwargs,
                         {"job_type": "PrepareMeal", "amount": 4})
        self.assertIn("edible food 2u", cooks[0].reason)

    def test_inedible_stock_no_kitchen_gathers(self):
        state = load_state()
        _set_stock(state, food_units=300, food_stacks=40,
                   edible_raw_units=2, edible_raw_stacks=1)
        decisions = decide(state, gather_box=GATHER_BOX)
        gathers = [d for d in decisions if d.goal_key == "food:gather"]
        self.assertEqual(len(gathers), 1)
        self.assertEqual(gathers[0].action, "designate_gather")

    def test_meals_only_fires_no_food_action(self):
        # 30 prepared meals, 0 raw edibles: dwarves can eat now.
        state = load_state()
        _set_stock(state, food_units=30, food_stacks=6,
                   edible_raw_units=0, edible_raw_stacks=0)
        state["items"]["by_type"].append(
            {"type": "FOOD", "units": 30, "stacks": 6})
        _add_building(state, "Workshop", "Kitchen", bid=11)
        decisions = decide(state, sites=_sites())
        self.assertEqual(self._food_keys(decisions), [])

    def test_meals_only_without_meals_entry_cooks(self):
        # Same numbers, but the items section carries no FOOD
        # entry — eat-now is 0, so the kitchen cooks. This is
        # what distinguishes the meals from the raw count.
        state = load_state()
        _set_stock(state, food_units=30, food_stacks=6,
                   edible_raw_units=0, edible_raw_stacks=0)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        decisions = decide(state)
        cooks = [d for d in decisions if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)

    def test_legacy_collect_keeps_old_behavior(self):
        # A collect predating edible_raw_units: food 300 reads
        # as before (no food action), food 3 still cooks.
        state = load_state()
        _set_stock(state, food_units=300)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        self.assertEqual(self._food_keys(decide(state)), [])
        state = load_state()
        _set_stock(state, food_units=3)
        _add_building(state, "Workshop", "Kitchen", bid=11)
        cooks = [d for d in decide(state) if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)

    def test_items_section_missing_reads_no_meals(self):
        # Stocks and items share one Lua call, so a missing items
        # section means a failed collect — the rule errs toward
        # feeding rather than assuming meals it cannot see.
        state = load_state()
        _set_stock(state, food_units=30, food_stacks=6,
                   edible_raw_units=0, edible_raw_stacks=0)
        del state["items"]
        _add_building(state, "Workshop", "Kitchen", bid=11)
        cooks = [d for d in decide(state) if d.goal_key == "food:cook"]
        self.assertEqual(len(cooks), 1)


class TestSnapshotRendering(unittest.TestCase):
    def test_assembler_head_line_carries_edible_raw(self):
        st = {"stocks": {"drink_units": 9, "food_units": 346,
                         "food_stacks": 187, "edible_raw_units": 329,
                         "edible_raw_stacks": 177, "wood_units": 211,
                         "stone_units": 500, "by_material": []}}
        text, short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("edible raw 329", head)
        self.assertIn("edible raw 329", short)

    def test_assembler_head_line_without_key_is_unchanged(self):
        st = {"stocks": {"drink_units": 9, "food_units": 25,
                         "wood_units": 211, "stone_units": 500,
                         "by_material": []}}
        text, _short = _stocks(st, None, 0)
        self.assertNotIn("edible raw", text)

    def test_assembler_head_line_glosses_food_total(self):
        # Audit #13: the food number is the total and edible raw
        # is its eat-now subset — one entry states the
        # relationship, and the number appears exactly once.
        st = {"stocks": {"drink_units": 9, "food_units": 346,
                         "food_stacks": 187, "edible_raw_units": 329,
                         "edible_raw_stacks": 177, "wood_units": 211,
                         "stone_units": 500, "by_material": []}}
        text, short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("food 346 total (edible raw 329)", head)
        self.assertIn("food 346 total (edible raw 329)", short)
        self.assertEqual(head.count("edible raw"), 1)
        self.assertNotIn("food 346,", head)

    def test_assembler_head_line_food_total_without_key(self):
        # Old collect, no edible_raw key: the bare food number
        # is still labelled the total, never a bare "food N".
        st = {"stocks": {"drink_units": 9, "food_units": 25,
                         "wood_units": 211, "stone_units": 500,
                         "by_material": []}}
        text, short = _stocks(st, None, 0)
        head = text.split("\n")[0]
        self.assertIn("food 25 total", head)
        self.assertIn("food 25 total", short)

    def test_observe_line_carries_edible_raw(self):
        # Audit #13 gloss, same as the assembler head: food is
        # the total (incl. inedible + meals) and edible raw is
        # its eat-now subset; "in N stacks" states the
        # unit/stack relation. Exact strings pinned.
        state = load_state()
        state["stocks"]["food_units"] = 346
        state["stocks"]["food_stacks"] = 187
        state["stocks"]["edible_raw_units"] = 329
        text = render_text(state)
        line = [ln for ln in text.split("\n")
                if ln.startswith("Stocks:")][0]
        self.assertIn(
            "food 346u total in 187 stacks "
            "(usable stock: incl. process-only plants "
            "+ prepared meals, excl. rotten/forbidden), "
            "edible raw 329u (eat-now subset: raw edibles "
            "only, excl. rotten/forbidden/meals)",
            line,
        )

    def test_observe_line_without_key_is_unchanged(self):
        # Old collect, no edible_raw key: no edible-raw clause
        # and no VG-17 incl./excl. detail — but the food number
        # is still labelled the total, never a bare "food N",
        # exactly as the assembler head does.
        state = load_state()
        text = render_text(state)
        line = [ln for ln in text.split("\n")
                if ln.startswith("Stocks:")][0]
        self.assertNotIn("edible raw", line)
        self.assertNotIn("incl. rotten", line)
        self.assertIn("food 45u total in 9 stacks", line)

    def test_observe_gloss_agrees_with_assembler_head(self):
        # The two renderings must agree on what the numbers
        # mean: same fixture, both call food the total and
        # edible raw its eat-now subset, and each number
        # appears exactly once per rendering.
        st = {"stocks": {"drink_units": 9, "food_units": 346,
                         "food_stacks": 187, "edible_raw_units": 329,
                         "edible_raw_stacks": 177, "wood_units": 211,
                         "stone_units": 500, "by_material": []}}
        head, _short = _stocks(st, None, 0)
        head = head.split("\n")[0]
        state = load_state()
        state["stocks"].update(st["stocks"])
        line = [ln for ln in render_text(state).split("\n")
                if ln.startswith("Stocks:")][0]
        for rendering in (head, line):
            self.assertIn("food 346", rendering)
            self.assertIn("total", rendering)
            self.assertIn("edible raw 329", rendering)
            self.assertEqual(rendering.count("edible raw"), 1)
            self.assertNotIn("food 346,", rendering)
        # Observe states the subset relationship in words;
        # the head states it by nesting edible raw inside the
        # food entry ("food 346 total (edible raw 329)").
        self.assertIn("eat-now subset", line)
        self.assertIn("food 346 total (edible raw 329)", head)


class TestEventsEatNow(unittest.TestCase):
    def setUp(self):
        self.det = ev.DiffDetector()
        self.base = load_base()

    def test_stock_levels_key_on_eat_now(self):
        levels = ev.DiffDetector._stock_levels(
            {"drink_units": 30, "food_units": 10,
             "edible_raw_units": 329})
        self.assertEqual(levels["food"], "ok")
        levels = ev.DiffDetector._stock_levels(
            {"drink_units": 30, "food_units": 300,
             "edible_raw_units": 2})
        self.assertEqual(levels["food"], "critical")
        # Meals count: 2 raw + 30 meals is fine.
        levels = ev.DiffDetector._stock_levels(
            {"drink_units": 30, "food_units": 30,
             "edible_raw_units": 0},
            {"by_type": [{"type": "FOOD", "units": 30}]})
        self.assertEqual(levels["food"], "ok")

    def test_no_stock_low_when_fruit_is_plentiful(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["stocks"]["food_units"] = 10
        s2["stocks"]["edible_raw_units"] = 329
        found = self.det.detect(s2)
        self.assertEqual(by_type(found, "stock_low"), [])

    def test_stock_low_fires_on_inedible_stock(self):
        self.det.detect(self.base)
        s2 = copy.deepcopy(self.base)
        s2["stocks"]["food_units"] = 300
        s2["stocks"]["edible_raw_units"] = 2
        found = self.det.detect(s2)
        low = by_type(found, "stock_low")
        self.assertEqual(len(low), 1)
        self.assertEqual(low[0]["data"]["kind"], "food")
        self.assertEqual(low[0]["data"]["units"], 2)
        self.assertEqual(low[0]["severity"], "critical")


class TestAttentionEatNow(unittest.TestCase):
    def _kinds(self, state):
        return [it["kind"] for it in
                at.build_attention(state, StubDetector([]))]

    def test_no_low_food_when_fruit_is_plentiful(self):
        state = _attention_state()
        state["stocks"] = {"drink_units": 30, "food_units": 10,
                           "edible_raw_units": 329}
        self.assertNotIn("low_food", self._kinds(state))

    def test_low_food_on_inedible_stock(self):
        state = _attention_state()
        state["stocks"] = {"drink_units": 30, "food_units": 300,
                           "edible_raw_units": 2}
        items = at.build_attention(state, StubDetector([]))
        food = [it for it in items if it["kind"] == "low_food"]
        self.assertEqual(len(food), 1)
        self.assertEqual(food[0]["priority"], 1)
        self.assertIn("2 edible units", food[0]["text"])

    def test_legacy_collect_falls_back(self):
        state = _attention_state()
        state["stocks"] = {"drink_units": 30, "food_units": 3}
        items = at.build_attention(state, StubDetector([]))
        food = [it for it in items if it["kind"] == "low_food"]
        self.assertEqual(len(food), 1)

    def test_meals_only_is_not_low(self):
        state = _attention_state()
        state["stocks"] = {"drink_units": 30, "food_units": 30,
                           "edible_raw_units": 0}
        state["items"] = {"by_type": [{"type": "FOOD", "units": 30}]}
        self.assertNotIn("low_food", self._kinds(state))


if __name__ == "__main__":
    unittest.main()
