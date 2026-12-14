"""RR3-1: usable thread/cloth is REACHABLE thread/cloth.

Grounded in the live census (stocks-forbidden-audit proof,
2026-12-13): thread headline 1164u, all cavern webs z2-42,
0 reachable — while snapshot/attention/hospital/mood/trading/
materials consumers read the headline as usable stock. The
weave rule was already probe-gated; this suite pins every
other consumer, the cloth mirror, the pre-loom anchor, and
the probe's usable population (forbidden/trader thread must
not read as reachable).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import clothing as cl  # noqa: E402
from dfagent_harness import thread_reach as tr  # noqa: E402
from test_clothing import _clean_base_state  # noqa: E402

LUA = (Path(__file__).resolve().parent.parent / "src"
       / "dfagent_harness" / "lua" / "probe_thread_reach.lua")


def _cavern_state(**over):
    """The 1164u cavern-web fort: headline rich, reachable 0."""
    state = _clean_base_state()
    state["stocks"].update({
        "thread_units": 1164, "cloth_units": 5,
        "thread_reachable_units": 0,
        "thread_reachable_known": True,
        "thread_reach_levels": [
            {"z": 2, "units": 400, "tested": 4,
             "reachable": False},
            {"z": 42, "units": 764, "tested": 4,
             "reachable": False}],
        "cloth_reachable_units": 5,
        "cloth_reachable_known": True,
        "cloth_reach_levels": [
            {"z": 175, "units": 5, "tested": 4,
             "reachable": True}],
    })
    state["stocks"].update(over)
    return state


class TestReachableStock(unittest.TestCase):
    def test_known_reach_wins_over_headline(self):
        stocks = _cavern_state()["stocks"]
        self.assertEqual(
            tr.reachable_stock(stocks, "thread_units"), 0)
        self.assertEqual(
            tr.reachable_stock(stocks, "cloth_units"), 5)

    def test_unknown_reach_falls_back_to_headline(self):
        self.assertEqual(
            tr.reachable_stock({"thread_units": 1164},
                               "thread_units"), 1164)

    def test_unreadable_is_unknown_never_zero(self):
        self.assertIsNone(tr.reachable_stock({}, "thread_units"))
        self.assertIsNone(tr.reachable_stock(None, "thread_units"))
        self.assertIsNone(tr.reachable_stock(
            {"thread_units": True}, "thread_units"))

    def test_reach_clamped_to_headline(self):
        # Probe and collect are two reads; a weave between
        # them must not invent reachable stock.
        stocks = {"thread_units": 10,
                  "thread_reachable_units": 12,
                  "thread_reachable_known": True}
        self.assertEqual(
            tr.reachable_stock(stocks, "thread_units"), 10)

    def test_malformed_reach_ignored(self):
        for bad in (True, -1, "0", None):
            stocks = {"thread_units": 7,
                      "thread_reachable_units": bad,
                      "thread_reachable_known": True}
            self.assertEqual(
                tr.reachable_stock(stocks, "thread_units"), 7,
                bad)


class TestAnchor(unittest.TestCase):
    def test_loom_first_then_clothier_then_building(self):
        state = _clean_base_state()
        # Clean base: only a carpenter's — still an anchor, so
        # reach is known before a loom stands.
        self.assertEqual(tr.anchor_position(state), (93, 105, 175))
        state["buildings"]["list"].append(
            {"id": 25, "type": "Workshop", "subtype": "Clothiers",
             "center": [89, 77, 175]})
        self.assertEqual(tr.anchor_position(state), (89, 77, 175))
        state["buildings"]["list"].append(
            {"id": 23, "type": "Workshop", "subtype": "Loom",
             "center": [77, 97, 175]})
        self.assertEqual(tr.anchor_position(state), (77, 97, 175))
        self.assertEqual(tr.loom_position(state), (77, 97, 175))

    def test_citizen_fallback_and_none(self):
        state = {"buildings": {"list": [
                     {"type": "FarmPlot", "center": [1, 2, 3]}]},
                 "units": {"citizens": [{"pos": [10, 11, 12]}]}}
        self.assertEqual(tr.anchor_position(state), (10, 11, 12))
        self.assertIsNone(tr.anchor_position({}))
        self.assertIsNone(tr.anchor_position(
            {"buildings": {"list": [{"center": [True, 1, 2]}]}}))


class TestClothingSummary(unittest.TestCase):
    def test_unreachable_named_separately(self):
        s = cl.compute_clothing(_cavern_state())
        self.assertEqual(s["thread"], 1164)
        self.assertEqual(s["thread_reachable"], 0)
        self.assertEqual(s["thread_unreachable"], 1164)
        self.assertEqual(s["weaveable"], 0)
        lines = cl.clothing_snapshot_lines(s)
        self.assertIn("thread 1164, 0 reachable, "
                      "1164 unreachable", lines[0])

    def test_stranded_cloth_not_makeable(self):
        state = _cavern_state(
            cloth_units=20, cloth_reachable_units=3,
            thread_units=100, thread_reachable_units=100)
        s = cl.compute_clothing(state)
        self.assertEqual(s["cloth_unreachable"], 17)
        # 3 reachable - 5 reserve: nothing makeable.
        self.assertEqual(s["makeable"], 0)
        lines = cl.clothing_snapshot_lines(s)
        self.assertIn("cloth 20 (3 reachable, 17 unreachable)",
                      lines[0])

    def test_all_stranded_bottleneck(self):
        state = _cavern_state(cloth_units=5,
                              cloth_reachable_units=0)
        s = cl.compute_clothing(state)
        self.assertIn("no reachable cloth or thread",
                      s["bottleneck"])
        self.assertIn("1164 thread / 5 cloth stranded",
                      s["bottleneck"])


class TestConsumers(unittest.TestCase):
    def test_materials_precondition_blocks_weave_and_garment(self):
        from dfagent_harness import materials
        stocks = _cavern_state()["stocks"]
        shortages = materials.check_job("weave_cloth", stocks)
        self.assertTrue(shortages)
        self.assertEqual(shortages[0]["have"], 0)
        stocks = _cavern_state(cloth_reachable_units=0)["stocks"]
        shortages = materials.check_job("make_shoes", stocks)
        self.assertTrue(shortages)
        self.assertEqual(shortages[0]["have"], 0)
        # Unknown reach: headline behaviour preserved.
        self.assertEqual(materials.check_job(
            "weave_cloth", {"thread_units": 1164}), [])

    def test_hospital_have_is_reachable(self):
        from dfagent_harness import hospital
        out = hospital.supply_status(
            _cavern_state()["stocks"], patients=2)
        self.assertEqual(out["supplies"]["thread"]["have"], 0)
        self.assertIn("thread", out["shortfalls"])

    def test_mood_demand_not_satisfied_by_cavern_webs(self):
        from dfagent_harness import moods
        out = moods.demand_have_need(
            [{"item_type": "THREAD", "quantity": 1,
              "material": None, "label": "thread"}],
            _cavern_state()["stocks"])
        entry = out["demands"][0]
        self.assertEqual(entry["have"], 0)
        self.assertFalse(entry["satisfied"])

    def test_trading_cloth_floor_reads_reachable(self):
        from dfagent_harness import trading
        stocks = _cavern_state(cloth_units=100,
                              cloth_reachable_units=0)["stocks"]
        needs = trading._survival_needs(stocks, citizens=7)
        cloth = [n for n in needs if n["item"] == "cloth"]
        self.assertEqual(len(cloth), 1)
        self.assertEqual(cloth[0]["have"], 0)

    def test_attention_fires_on_stranded_stock(self):
        from test_attention import StubDetector
        from dfagent_harness import attention
        state = _cavern_state(cloth_units=5,
                              cloth_reachable_units=0)
        items = attention.build_attention(state, StubDetector([]))
        empty = [i for i in items
                 if i["kind"] == "empty_cloth_stock"]
        self.assertEqual(len(empty), 1)
        self.assertIn("1169 stranded", empty[0]["text"])

    def test_observe_gloss_names_unreachable(self):
        from dfagent_harness import observe
        state = _cavern_state()
        for citizen in state["units"]["citizens"]:
            citizen.update({"age": 60, "sex": 0})
        text = observe.render_text(state)
        self.assertIn("thread 1164 (0 reachable, "
                      "1164 unreachable)", text)

    def test_suspended_weave_diagnoses_no_material(self):
        from dfagent_harness import suspended_job
        state = _cavern_state()
        state["buildings"]["list"].append(
            {"id": 23, "type": "Workshop", "subtype": "Loom",
             "x1": 95, "y1": 95, "x2": 99, "y2": 99, "z": 175,
             "center": [97, 97, 175], "jobs": 1})
        job = {"id": 99, "type": "WeaveCloth", "reaction": None,
               "pos": [97, 97, 175], "suspend": False,
               "repeat_": False}
        verdict = suspended_job.diagnose_job(
            job, state, suspended_job.STUCK_AFTER_TICKS + 600)
        self.assertEqual(verdict["cause"], "no_material")


class TestProbePopulation(unittest.TestCase):
    """Static pins: the Lua probe counts the stocks population."""

    def test_lua_usable_trader_in_play_cloth(self):
        lua = LUA.read_text()
        self.assertIn("items.other.IN_PLAY", lua)
        self.assertIn("it.flags.forbid", lua)
        self.assertIn("container_forbidden", lua)
        self.assertIn("trader_held", lua)
        self.assertIn("df.item_type.CLOTH", lua)
        # RR4-4: per-kind fields built as <kind>_reachable_units
        self.assertIn("'_reachable_units'", lua)
        self.assertIn("'cloth', 'wood', 'stone'", lua)
        self.assertNotIn("world.items.all", lua)

    def test_apply_to_stocks_malformed(self):
        stocks = {"thread_units": 5}
        tr.apply_to_stocks(stocks, {"reachable_units": True})
        self.assertNotIn("thread_reachable_known", stocks)
        tr.apply_to_stocks(stocks, {
            "reachable_units": 2, "levels": [],
            "cloth_reachable_units": 1, "cloth_levels": []})
        self.assertEqual(stocks["thread_reachable_units"], 2)
        self.assertEqual(stocks["cloth_reachable_units"], 1)
        tr.apply_to_stocks(None, {"reachable_units": 2})
        tr.apply_to_stocks(stocks, None)


if __name__ == "__main__":
    unittest.main()
