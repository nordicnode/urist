"""Offline tests for VG-52 kitchen controls (set_kitchen_exclusion).

Covers: the action's contract (stubbed Lua helpers, like
test_farming.py), the end-to-end path through act() against the
FakeGame (test_actions.py — the fake mirrors the real Lua helper's
find/add/remove + read-back semantics), the planner's kitchen
rules (decide-level, fixture states), the snapshot Kitchen section
(assembler), and the observe section (collect serves kitchen.lua).

The Lua helpers themselves are exercised live (see
INTEGRATION-VG52-KITCHEN.md §6) — no DFHack Lua runs offline.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions, assembler  # noqa: E402
from dfagent_harness.observe import collect  # noqa: E402
from dfagent_harness.planner import decide  # noqa: E402
from test_actions import FakeGame, _run_with_fake  # noqa: E402
from test_observe import FakeClient as ObserveFakeClient  # noqa: E402
from test_observe import load_fixture  # noqa: E402
from test_planner import _add_building, _set_stock, load_state  # noqa: E402


def _crop(name="MUSHROOM_HELMET_PLUMP", index=172):
    return {"ok": True, "crop": name, "index": index,
            "depth_min": 1, "depth_max": 3, "growdur": 300,
            "seasons": ["SPRING", "SUMMER", "AUTUMN", "WINTER"],
            "biome_flags": ["BIOME_SUBTERRANEAN_WATER"],
            "cur_season": 0, "cur_season_name": "spring"}


class TestSetKitchenExclusion(unittest.TestCase):
    """The action's Python half, with stubbed Lua helpers."""

    def _run(self, plant="MUSHROOM_HELMET_PLUMP", exc_type="cook",
             enable=True, crop=None, helper=None):
        crop = crop if crop is not None else _crop()
        helper = helper if helper is not None else (
            lambda c, n, p, timeout=30.0: {
                "ok": True, "action": "set-kitchen-exclusion",
                "plant": p["plant"], "plant_index": p["plant_index"],
                "exc_type": p["exc_type"], "enabled": p["enable"],
                "already": False, "before": -1, "after": 109,
                "key": {"item_type": "PLANT", "item_type_id": 53,
                        "item_subtype": -1, "mat_type": 0,
                        "mat_index": p["plant_index"]}})
        calls = {}

        def fake_run_helper(client, name, params, timeout=30.0):
            calls[name] = params
            assert name == "probe_crop.lua"
            return crop

        def fake_helper_or_fail(client, name, params, timeout=30.0):
            calls["act"] = params
            assert name == "act_kitchen.lua"
            return helper(client, name, params, timeout)

        with mock.patch.object(actions, "_run_helper",
                               side_effect=fake_run_helper), \
            mock.patch.object(actions, "_helper_or_fail",
                              side_effect=fake_helper_or_fail):
            try:
                return actions.set_kitchen_exclusion(
                    mock.Mock(), plant, exc_type, enable), calls
            except actions._Fail as exc:
                return exc, calls

    def test_forbid_cook_happy_path(self):
        res, calls = self._run()
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.action, "set_kitchen_exclusion")
        self.assertEqual(res.detail["plant_index"], 172)
        self.assertEqual(res.detail["exc_type"], "cook")
        self.assertTrue(res.detail["enable"])
        self.assertFalse(res.detail["already"])
        self.assertEqual(res.before, {"excluded": False, "row": -1})
        self.assertEqual(res.after, {"excluded": True, "row": 109})
        self.assertIn("MUSHROOM_HELMET_PLUMP", res.reason)
        self.assertIn("cook-forbidden", res.reason)
        self.assertEqual(calls["act"]["plant_index"], 172)
        self.assertEqual(calls["act"]["exc_type"], "cook")
        self.assertIs(calls["act"]["enable"], True)

    def test_forbid_brew(self):
        res, calls = self._run(exc_type="brew")
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.detail["exc_type"], "brew")
        self.assertIn("brew-forbidden", res.reason)

    def test_clear_allows_again(self):
        def helper(c, n, p, timeout=30.0):
            return {"ok": True, "action": "set-kitchen-exclusion",
                    "plant": p["plant"],
                    "plant_index": p["plant_index"],
                    "exc_type": p["exc_type"], "enabled": False,
                    "already": False, "before": 109, "after": -1,
                    "key": {"item_type": "PLANT", "item_type_id": 53,
                            "item_subtype": -1, "mat_type": 0,
                            "mat_index": p["plant_index"]}}
        res, _ = self._run(enable=False, helper=helper)
        self.assertTrue(res.ok, res.reason)
        self.assertIn("cook-allowed", res.reason)
        self.assertEqual(res.before, {"excluded": True, "row": 109})
        self.assertEqual(res.after, {"excluded": False, "row": -1})

    def test_already_excluded_is_ok_without_a_write(self):
        def helper(c, n, p, timeout=30.0):
            return {"ok": True, "action": "set-kitchen-exclusion",
                    "plant": p["plant"],
                    "plant_index": p["plant_index"],
                    "exc_type": p["exc_type"], "enabled": True,
                    "already": True, "before": 109, "after": 109,
                    "key": {"item_type": "PLANT", "item_type_id": 53,
                            "item_subtype": -1, "mat_type": 0,
                            "mat_index": p["plant_index"]}}
        res, _ = self._run(helper=helper)
        self.assertTrue(res.ok, res.reason)
        self.assertTrue(res.detail["already"])
        self.assertIn("already so", res.reason)

    def test_unknown_plant_refused(self):
        exc, calls = self._run(
            crop={"ok": False, "crop": "BOGUS_PLANT",
                  "error": "no plant raw BOGUS_PLANT"})
        self.assertIsInstance(exc, actions._Fail)
        self.assertEqual(exc.kind, "precondition")
        self.assertIn("unknown plant", exc.reason)
        self.assertNotIn("act", calls)  # refused before any write

    def test_no_live_plant_refused(self):
        def helper(c, n, p, timeout=30.0):
            raise actions._Fail(
                "precondition",
                "no PLANT item of MUSHROOM_HELMET_PLUMP in stock")
        exc, _ = self._run(helper=helper)
        self.assertIsInstance(exc, actions._Fail)
        self.assertEqual(exc.kind, "precondition")
        self.assertIn("no PLANT item", exc.reason)

    def test_malformed_inputs_refused(self):
        # Malformed-input table (AGENTS.md rule): every bad shape
        # the model could send is a precondition refusal, and the
        # helpers are never called (nothing is written).
        cases = [
            ("bad plant: None", None, "cook", True),
            ("bad plant: int", 5, "cook", True),
            ("bad plant: empty", "", "cook", True),
            ("bad exc_type: fry", "MUSHROOM_HELMET_PLUMP", "fry", True),
            ("bad exc_type: None", "MUSHROOM_HELMET_PLUMP", None, True),
            ("bad exc_type: int", "MUSHROOM_HELMET_PLUMP", 1, True),
            ("bad enable: str", "MUSHROOM_HELMET_PLUMP", "cook", "true"),
            ("bad enable: int", "MUSHROOM_HELMET_PLUMP", "cook", 1),
            ("bad enable: None", "MUSHROOM_HELMET_PLUMP", "cook", None),
        ]
        for label, plant, exc_type, enable in cases:
            with self.subTest(label=label):
                calls = {}

                def fake_run_helper(client, name, params,
                                    timeout=30.0):
                    calls[name] = params
                    return _crop()

                with mock.patch.object(actions, "_run_helper",
                                       side_effect=fake_run_helper):
                    with self.assertRaises(actions._Fail) as ctx:
                        actions.set_kitchen_exclusion(
                            mock.Mock(), plant, exc_type, enable)
                    self.assertEqual(ctx.exception.kind,
                                     "precondition", label)
                    self.assertEqual(calls, {}, label)


class TestSetKitchenExclusionEndToEnd(unittest.TestCase):
    """Through act() against the FakeGame (real _run_helper /
    _helper_or_fail, real pause gate, fake Lua semantics)."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_forbid_then_clear_round_trip(self):
        res = actions.act(self.client, "set_kitchen_exclusion",
                          plant="MUSHROOM_HELMET_PLUMP",
                          exc_type="cook", enable=True)
        self.assertTrue(res.ok, res.reason)
        self.assertIn((1, 172), self.game.kitchen)
        self.assertEqual(res.detail["key"]["mat_index"], 172)
        # Idempotent re-fire: ok, already, set unchanged.
        res2 = actions.act(self.client, "set_kitchen_exclusion",
                           plant="MUSHROOM_HELMET_PLUMP",
                           exc_type="cook", enable=True)
        self.assertTrue(res2.ok, res2.reason)
        self.assertTrue(res2.detail["already"])
        self.assertEqual(len(self.game.kitchen), 1)
        # Clear: the pair leaves the set.
        res3 = actions.act(self.client, "set_kitchen_exclusion",
                           plant="MUSHROOM_HELMET_PLUMP",
                           exc_type="cook", enable=False)
        self.assertTrue(res3.ok, res3.reason)
        self.assertNotIn((1, 172), self.game.kitchen)
        # Cook and brew are independent exclusions.
        actions.act(self.client, "set_kitchen_exclusion",
                    plant="MUSHROOM_HELMET_PLUMP",
                    exc_type="brew", enable=True)
        self.assertIn((2, 172), self.game.kitchen)
        self.assertNotIn((1, 172), self.game.kitchen)

    def test_unknown_plant_is_precondition(self):
        res = actions.act(self.client, "set_kitchen_exclusion",
                          plant="BOGUS_PLANT",
                          exc_type="cook", enable=True)
        self.assertFalse(res.ok)
        self.assertEqual(res.error_kind, "precondition")
        self.assertIn("unknown plant", res.reason)

    def test_no_live_plant_is_precondition(self):
        # Cave wheat has a raw (173) but no live PLANT item.
        res = actions.act(self.client, "set_kitchen_exclusion",
                          plant="GRASS_WHEAT_CAVE",
                          exc_type="cook", enable=True)
        self.assertFalse(res.ok)
        self.assertEqual(res.error_kind, "precondition")
        self.assertIn("no PLANT item", res.reason)
        self.assertEqual(self.game.kitchen, set())


def _brewable_state(state, units=15, plant="MUSHROOM_HELMET_PLUMP"):
    """Replace the fixture by_material with one brewable PLANT entry."""
    state["stocks"]["by_material"] = [
        {"type": "PLANT",
         "material": f"PLANT:{plant}:STRUCTURAL",
         "brewable": True, "units": units}]


def _kitchen_section(state, brewable=()):
    state["kitchen"] = {
        "count": 110 + len(brewable), "seed_cook_ban": 110,
        "other": 0,
        "brewable": [{"plant": p, "type": t,
                      "item_type": "PLANT", "item_subtype": -1,
                      "mat_type": 0, "mat_index": 172}
                     for p, t in brewable]}


class TestKitchenRules(unittest.TestCase):
    """The planner's VG-52 rules, decide-level on fixture states.

    Fixture baseline: drink 60, food 45 (eat_now falls back to
    food_units — the fixture predates edible_raw), 15u plump helmet
    (brewable by the type fallback), 7 citizens, Wagon only.
    """

    def _state(self, drink=2, food=45, brewable=15):
        state = load_state()
        _set_stock(state, drink_units=drink, food_units=food)
        _brewable_state(state, units=brewable)
        return state

    def _with_workshops(self, state, still=True, kitchen=True):
        if still:
            _add_building(state, "Workshop", "Still", bid=10)
        if kitchen:
            _add_building(state, "Workshop", "Kitchen", bid=11)
        return state

    def _kitchen_decisions(self, decisions, goal_prefix):
        return [d for d in decisions
                if d.goal_key.startswith(goal_prefix)]

    def test_k1_forbids_cooking_brewable_when_drink_critical(self):
        state = self._with_workshops(self._state(drink=2))
        decisions = decide(state)
        k1 = self._kitchen_decisions(decisions, "kitchen:cook:")
        self.assertEqual(len(k1), 1)
        self.assertEqual(k1[0].action, "set_kitchen_exclusion")
        self.assertEqual(k1[0].kwargs,
                         {"plant": "MUSHROOM_HELMET_PLUMP",
                          "exc_type": "cook", "enable": True})
        self.assertEqual(k1[0].priority, 2)
        # The brew itself still fires alongside the protection.
        brews = [d for d in decisions if d.goal_key == "drink:brew"]
        self.assertEqual(len(brews), 1)

    def test_k1_priority_2_at_warn(self):
        # P2 since brew-warn-priority (warn chain on the
        # survival budget; was P3).
        state = self._with_workshops(self._state(drink=16))
        decisions = decide(state)
        k1 = self._kitchen_decisions(decisions, "kitchen:cook:")
        self.assertEqual(len(k1), 1)
        self.assertEqual(k1[0].priority, 2)

    def test_k1_silent_when_drink_healthy(self):
        state = self._with_workshops(self._state(drink=60))
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions, "kitchen:"))

    def test_k1_silent_without_kitchen(self):
        # No Kitchen workshop: nothing can cook the plants.
        state = self._with_workshops(self._state(drink=2),
                                     kitchen=False)
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:cook:"))

    def test_k1_silent_when_brewables_are_the_last_food(self):
        # Starving (eat_now 5) and the brewables are most of it:
        # cooking them is the food supply, never forbid it.
        state = self._with_workshops(self._state(drink=2, food=5))
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:cook:"))

    def test_k1_fires_when_both_critical_but_other_food_exists(self):
        # Drink AND food critical, but other food (eat_now 20,
        # brewable 3) stays above critical without the plants:
        # drink protection outranks meal protection.
        state = self._with_workshops(
            self._state(drink=2, food=20, brewable=3))
        decisions = decide(state)
        k1 = self._kitchen_decisions(decisions, "kitchen:cook:")
        self.assertEqual(len(k1), 1)

    def test_k1_silent_when_already_excluded(self):
        state = self._with_workshops(self._state(drink=2))
        _kitchen_section(state, [("MUSHROOM_HELMET_PLUMP", "cook")])
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:cook:"))

    def test_k2_forbids_brewing_when_food_critical_drink_ok(self):
        state = self._with_workshops(self._state(drink=30, food=3))
        decisions = decide(state)
        k2 = self._kitchen_decisions(decisions, "kitchen:brew:")
        self.assertEqual(len(k2), 1)
        self.assertEqual(k2[0].kwargs,
                         {"plant": "MUSHROOM_HELMET_PLUMP",
                          "exc_type": "brew", "enable": True})
        self.assertEqual(k2[0].priority, 2)

    def test_k2_silent_when_drink_also_critical(self):
        # Drink outranks meal: brewing is the drink supply.
        state = self._with_workshops(self._state(drink=2, food=3))
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:brew:"))

    def test_k2_silent_without_still(self):
        state = self._with_workshops(self._state(drink=30, food=3),
                                     still=False)
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:brew:"))

    def test_k3_clears_cook_ban_when_drink_recovers(self):
        state = self._with_workshops(self._state(drink=60))
        _kitchen_section(state, [("MUSHROOM_HELMET_PLUMP", "cook")])
        decisions = decide(state)
        k3 = self._kitchen_decisions(decisions, "kitchen:clear:cook:")
        self.assertEqual(len(k3), 1)
        self.assertEqual(k3[0].kwargs,
                         {"plant": "MUSHROOM_HELMET_PLUMP",
                          "exc_type": "cook", "enable": False})

    def test_k3_keeps_cook_ban_while_drink_low(self):
        state = self._with_workshops(self._state(drink=2))
        _kitchen_section(state, [("MUSHROOM_HELMET_PLUMP", "cook")])
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:clear:"))

    def test_k3_clears_brew_ban_when_food_recovers(self):
        state = self._with_workshops(self._state(drink=30, food=45))
        _kitchen_section(state, [("MUSHROOM_HELMET_PLUMP", "brew")])
        decisions = decide(state)
        k3 = self._kitchen_decisions(decisions, "kitchen:clear:brew:")
        self.assertEqual(len(k3), 1)
        self.assertEqual(k3[0].kwargs["enable"], False)

    def test_k3_silent_without_kitchen_section(self):
        # Unknown section clears nothing (fail closed).
        state = self._with_workshops(self._state(drink=60))
        del state["kitchen"]
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:clear:"))
        # ...but the forbid rules still work off the stocks alone.
        state2 = self._with_workshops(self._state(drink=2))
        del state2["kitchen"]
        decisions2 = decide(state2)
        self.assertEqual(len(self._kitchen_decisions(
            decisions2, "kitchen:cook:")), 1)

    def test_k4_gathers_when_buffer_thin(self):
        state = self._with_workshops(
            self._state(drink=10, brewable=3))
        decisions = decide(
            state, gather_box=(70, 87, 175, 92, 98, 175))
        k4 = self._kitchen_decisions(decisions, "kitchen:buffer:")
        self.assertEqual(len(k4), 1)
        self.assertEqual(k4[0].action, "designate_gather")
        self.assertEqual(k4[0].goal_key, "kitchen:buffer:gather")

    def test_k4_silent_when_buffer_empty_or_healthy(self):
        # Zero is rule 2's gather, not K4's.
        state = self._with_workshops(
            self._state(drink=10, brewable=0))
        decisions = decide(
            state, gather_box=(70, 87, 175, 92, 98, 175))
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:buffer:"))
        # Above the buffer floor, no top-up.
        state = self._with_workshops(
            self._state(drink=10, brewable=6))
        decisions = decide(
            state, gather_box=(70, 87, 175, 92, 98, 175))
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:buffer:"))

    def test_k4_silent_when_drink_healthy(self):
        state = self._with_workshops(
            self._state(drink=60, brewable=3))
        decisions = decide(
            state, gather_box=(70, 87, 175, 92, 98, 175))
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:buffer:"))

    def test_dead_fort_stays_silent(self):
        # LP-21: a genuinely dead fort (0 citizens) decides
        # nothing — even with drink/food critical, a still, a
        # kitchen, and brewables in stock.
        state = self._with_workshops(
            self._state(drink=2, food=0, brewable=15))
        state["units"]["citizens"] = []
        state["units"]["citizen_count"] = 0
        decisions = decide(state)
        self.assertFalse(self._kitchen_decisions(decisions,
                                                 "kitchen:"))


class TestKitchenSection(unittest.TestCase):
    """The assembler's Kitchen section."""

    def test_missing_section_is_unavailable(self):
        state = load_state()
        del state["kitchen"]
        text, short = assembler._kitchen(state)
        self.assertIn("unavailable", text)

    def test_vanilla_default(self):
        state = load_state()  # fixture kitchen: 110 seed bans
        text, short = assembler._kitchen(state)
        self.assertIn("110 exclusions", text)
        self.assertIn("110 Cook on seeds", text)
        self.assertIn("Cook-forbidden brewables: none.", text)
        self.assertIn("Brew-forbidden brewables: none.", text)
        self.assertIn("110 exclusions", short)
        self.assertIn("no brewable forbidden", short)

    def test_forbidden_brewables_listed(self):
        state = load_state()
        _kitchen_section(
            state, [("MUSHROOM_HELMET_PLUMP", "cook"),
                    ("GRASS_WHEAT_CAVE", "brew")])
        text, short = assembler._kitchen(state)
        # Each name carries its in-stock units from the fixture
        # by_material: 15u plump helmet in stock, no cave wheat
        # plants at all (only brewed drink + seeds).
        self.assertIn("Cook-forbidden brewables: "
                      "MUSHROOM_HELMET_PLUMP (15u).", text)
        self.assertIn("Brew-forbidden brewables: "
                      "GRASS_WHEAT_CAVE (0u — none in stock).", text)
        self.assertIn("MUSHROOM_HELMET_PLUMP (15u)", short)

    def test_stale_name_annotated_zero(self):
        # The live bug (2026-12-07): an exclusion row outlives
        # the stock that justified it, so the name must read
        # stale at a glance instead of looking live.
        state = load_state()
        state["stocks"]["by_material"] = []
        _kitchen_section(state, [("MUSHROOM_HELMET_PLUMP", "cook")])
        text, short = assembler._kitchen(state)
        self.assertIn("MUSHROOM_HELMET_PLUMP (0u — none in stock).",
                      text)
        self.assertIn("MUSHROOM_HELMET_PLUMP (0u)", short)

    def test_annotation_absent_without_stocks(self):
        # Unknown stock must never invent a zero: a state with
        # no stocks section (or a malformed by_material) renders
        # the bare names, as before.
        for stocks in (None, {"by_material": "junk"}):
            state = load_state()
            if stocks is None:
                del state["stocks"]
            else:
                state["stocks"] = stocks
            _kitchen_section(state,
                             [("MUSHROOM_HELMET_PLUMP", "cook")])
            text, short = assembler._kitchen(state)
            self.assertIn("Cook-forbidden brewables: "
                          "MUSHROOM_HELMET_PLUMP.", text)
            self.assertIn("MUSHROOM_HELMET_PLUMP", short)
            self.assertNotIn("(0u", text)

    def test_long_list_capped(self):
        state = load_state()
        _kitchen_section(state, [(f"PLANT_{i:02d}", "cook")
                                 for i in range(12)])
        text, _ = assembler._kitchen(state)
        self.assertIn("(+4 more)", text)
        self.assertNotIn("PLANT_11", text)

    def test_malformed_section_never_raises(self):
        for bad in ("junk", [], {"brewable": "junk"},
                    {"brewable": [{"plant": 5, "type": None}]},
                    {"count": "many"}):
            with self.subTest(bad=bad):
                text, short = assembler._kitchen({"kitchen": bad})
                self.assertIsInstance(text, str)
                self.assertIsInstance(short, str)

    def test_assemble_includes_kitchen_section(self):
        snap = assembler.assemble(load_state())
        self.assertIn("kitchen", snap["sections"])
        self.assertIn("110 exclusions",
                      snap["sections"]["kitchen"])


class TestKitchenObserve(unittest.TestCase):
    """collect() serves the kitchen section from kitchen.lua."""

    def test_collect_includes_kitchen(self):
        fixture = load_fixture()
        client = ObserveFakeClient(fixture)
        state = collect(client)
        self.assertIn("kitchen", state)
        self.assertEqual(state["kitchen"]["count"], 110)
        self.assertEqual(state["kitchen"]["seed_cook_ban"], 110)
        self.assertEqual(state["kitchen"]["brewable"], [])
        self.assertEqual(state["errors"], [])


if __name__ == "__main__":
    unittest.main()
