"""Flood-probe-latency equivalence tests.

Live probe_ms: flood 21763 ms. The fixes are exact-shape
optimisations (rect index, citizen-neighbourhood set, one-pass
counts/stats, scan-identity rising/plan caches, bbox-block Lua
scan, lazy connectivity blocks, cross-tick nobles cache) — so
these tests pin EQUIVALENCE against brute-force references and
the uncached paths, plus cache invalidation, not new semantics.
"""

import random
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import daemon as daemon_mod  # noqa: E402
from dfagent_harness.flood import (  # noqa: E402
    FLOOD_CONNECTIVITY_LUA,
    FORT_WATER_SCAN_LUA,
    _RectIndex,
    _tile_in_rect,
    detect_flood,
    plan_response,
)


def _rand_rect(rng, big=False):
    x1 = rng.randint(-40, 120)
    y1 = rng.randint(-40, 120)
    w = rng.randint(200, 400) if big else rng.randint(0, 20)
    h = rng.randint(200, 400) if big else rng.randint(0, 20)
    return {"x1": x1, "y1": y1, "x2": x1 + w, "y2": y1 + h,
            "z": rng.randint(0, 3)}


class TestRectIndexEquivalence(unittest.TestCase):
    def test_randomised_vs_brute_force(self):
        rng = random.Random(20261211)
        rects = [_rand_rect(rng) for _ in range(300)]
        rects += [_rand_rect(rng, big=True) for _ in range(5)]
        index = _RectIndex(rects)
        for _ in range(4000):
            x, y = rng.randint(-60, 300), rng.randint(-60, 300)
            z = rng.randint(0, 3)
            want = [i for i, r in enumerate(rects)
                    if _tile_in_rect(x, y, z, r)]
            self.assertEqual(sorted(index.hits(x, y, z)), want)
            self.assertEqual(index.contains(x, y, z), bool(want))

    def test_empty_index(self):
        index = _RectIndex([])
        self.assertEqual(index.hits(1, 2, 3), [])
        self.assertFalse(index.contains(1, 2, 3))


def _scenario(seed):
    rng = random.Random(seed)
    tiles = []
    for _ in range(600):
        tiles.append({
            "x": rng.randint(0, 60), "y": rng.randint(0, 60),
            "z": rng.choice((1, 1, 1, 2)),
            "depth": rng.randint(0, 7),
            "liquid": rng.choice(("water", "water", "magma"))})
    # Dedupe positions (conflicting liquids would raise).
    seen = {}
    for t in tiles:
        seen.setdefault((t["x"], t["y"], t["z"]), t)
    tiles = list(seen.values())
    buildings = []
    for i in range(80):
        r = _rand_rect(rng)
        r["x1"] = max(0, min(r["x1"], 55))
        r["y1"] = max(0, min(r["y1"], 55))
        r["x2"] = r["x1"] + rng.randint(0, 5)
        r["y2"] = r["y1"] + rng.randint(0, 5)
        r["z"] = rng.choice((1, 2))
        buildings.append({"id": i, "type": rng.choice(
            ("Workshop", "Stockpile", "Well")),
            "center": [r["x1"], r["y1"], r["z"]], **r})
    citizens = [{"id": i, "name": f"D{i}",
                 "pos": [rng.randint(0, 60), rng.randint(0, 60),
                         rng.choice((1, 2))]}
                for i in range(12)]
    state = {"units": {"citizens": citizens},
             "buildings": {"list": buildings}}
    normal = [{"x1": 0, "y1": 0, "x2": 8, "y2": 8, "z": 1},
              {"x1": 50, "y1": 50, "x2": 60, "y2": 60, "z": 2}]
    areas = [{"x1": 0, "y1": 0, "x2": 60, "y2": 60, "z": 1}]
    return tiles, state, normal, areas


class TestDetectEquivalence(unittest.TestCase):
    def test_at_risk_counts_vs_brute_force(self):
        for seed in range(6):
            tiles, state, normal, areas = _scenario(seed)
            det = detect_flood(tiles, fort_areas=areas,
                               normal_water=normal, state=state,
                               tick=5, rising=True)
            flooded = {(t["x"], t["y"], t["z"])
                       for c in det["clusters"]
                       for t in c["tiles"]}
            want = {}
            for b in state["buildings"]["list"]:
                hit = sum(1 for (x, y, z) in flooded
                          if _tile_in_rect(x, y, z, b))
                if hit:
                    want[b["id"]] = hit
            got = {e["id"]: e["flooded_tiles"]
                   for e in (det["at_risk"]["workshops"]
                             + det["at_risk"]["stockpiles"])}
            self.assertEqual(got, want, f"seed {seed}")

    def test_lived_classification_vs_brute_force(self):
        # No lived blocks: lived iff building touch or citizen
        # Chebyshev-1 (same z) — recomputed brute-force here.
        for seed in range(6):
            tiles, state, normal, areas = _scenario(seed + 100)
            det = detect_flood(tiles, fort_areas=areas,
                               normal_water=normal, state=state)
            rects = state["buildings"]["list"]
            citizens = [tuple(c["pos"])
                        for c in state["units"]["citizens"]]

            def lived(cluster):
                for t in cluster["tiles"]:
                    if any(_tile_in_rect(t["x"], t["y"], t["z"], r)
                           for r in rects):
                        return True
                    if any(cz == t["z"] and abs(cx - t["x"]) <= 1
                           and abs(cy - t["y"]) <= 1
                           for cx, cy, cz in citizens):
                        return True
                return False

            for c in det["clusters"]:
                self.assertTrue(lived(c), f"seed {seed}")
            for c in det["isolated_clusters"]:
                self.assertFalse(lived(c), f"seed {seed}")

    def test_malformed_tiles_still_raise(self):
        # The _water_tile fast path must not swallow bad input.
        areas = [{"x1": 0, "y1": 0, "x2": 9, "y2": 9, "z": 1}]
        for bad in ({"x": True, "y": 1, "z": 1, "depth": 3},
                    {"x": 1, "y": 1, "z": 1, "depth": 99},
                    {"x": 1, "y": 1, "z": 1, "depth": 3,
                     "liquid": "lava"},
                    {"x": 10 ** 7, "y": 1, "z": 1, "depth": 3},
                    {"x": 1, "y": 1, "z": 1},
                    "not-a-tile"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                detect_flood([bad], fort_areas=areas)


class TestLuaShape(unittest.TestCase):
    def test_scan_iterates_bbox_blocks_only(self):
        self.assertIn("getTileBlock", FORT_WATER_SCAN_LUA)
        self.assertNotIn("ipairs(m.map_blocks)",
                         FORT_WATER_SCAN_LUA)
        # Cheap check first: flow_size read before tile_info.
        self.assertLess(FORT_WATER_SCAN_LUA.index("flow_size > 0"),
                        FORT_WATER_SCAN_LUA.index(
                            "tile_info(blk.tiletype"))

    def test_connectivity_lazy_blocks(self):
        self.assertIn("getTileBlock", FLOOD_CONNECTIVITY_LUA)
        self.assertNotIn("ipairs(m.map_blocks)",
                         FLOOD_CONNECTIVITY_LUA)


WORKSHOP = {"id": 1, "type": "Workshop", "x1": 20, "y1": 20,
            "x2": 22, "y2": 22, "z": 1, "center": [21, 21, 1]}


def _state(citizens=None):
    return {
        "status": {"year": 125, "year_tick": 72000,
                   "paused": True,
                   "population": {"citizens": 7}},
        "buildings": {"list": [dict(WORKSHOP)], "summary": []},
        "units": {"citizens": citizens or [], "hostiles": []},
        "stocks": {}, "jobs": {"list": []},
        "map": {"size_tiles": [60, 60], "z_levels": 3},
    }


def _tiles():
    return [{"x": x, "y": y, "z": 1, "depth": 7,
             "liquid": "water"}
            for x in range(20, 23) for y in range(20, 23)]


class TestDaemonCaches(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = daemon_mod.Daemon(
            state_dir=Path(self.tmp.name))
        self.daemon.journal = mock.Mock()
        self.daemon.bus = mock.Mock()
        self.daemon.planner = SimpleNamespace(ticks=0)
        self.daemon._flood_scan = _tiles()
        self.daemon._flood_scan_tick = 100000
        # Off-cadence tick: no new scan, detection on cached.
        self.daemon.planner.ticks = 11

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_cached_and_snapshot_equivalent(self):
        state1, state2 = _state(), _state()
        with mock.patch(
                "dfagent_harness.flood.plan_response",
                wraps=plan_response) as spy:
            self.daemon._detect_flood(state1)
            self.daemon._detect_flood(state2)
        # Second tick served the plan from cache...
        self.assertEqual(spy.call_count, 1)
        # ...with an identical snapshot payload.
        self.assertEqual(state1["flood"], state2["flood"])
        self.assertEqual(state1["flood_plan"],
                         state2["flood_plan"])
        # Mutating the served plan cannot poison the cache.
        state2["flood_plan"]["steps"].clear()
        state3 = _state()
        self.daemon._detect_flood(state3)
        self.assertEqual(state3["flood_plan"],
                         state1["flood_plan"])

    def test_dwarf_entering_water_replans(self):
        state1 = _state()
        self.daemon._detect_flood(state1)
        self.assertNotIn(
            "rescue drowning dwarves",
            [s["task"] for s in state1["flood_plan"]["steps"]])
        wet = [{"id": 9, "name": "Wet", "pos": [21, 21, 1]}]
        state2 = _state(citizens=wet)
        self.daemon._detect_flood(state2)
        self.assertIn(
            "rescue drowning dwarves",
            [s["task"] for s in state2["flood_plan"]["steps"]])

    def test_new_scan_misses_plan_and_rising_caches(self):
        self.daemon._flood_prev_scan = []
        self.daemon._flood_prev_scan_tick = 99000
        state1 = _state()
        self.daemon._detect_flood(state1)
        self.assertTrue(state1["flood"]["flood"])
        # New scan object (same tiles): caches must miss, the
        # detection/plan stay equivalent.
        self.daemon._flood_prev_scan = self.daemon._flood_scan
        self.daemon._flood_prev_scan_tick = 100000
        self.daemon._flood_scan = _tiles()
        self.daemon._flood_scan_tick = 101000
        with mock.patch(
                "dfagent_harness.flood.plan_response",
                wraps=plan_response) as spy:
            state2 = _state()
            self.daemon._detect_flood(state2)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(state2["flood_plan"],
                         state1["flood_plan"])


class TestNoblesCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.daemon = daemon_mod.Daemon(
            state_dir=Path(self.tmp.name))
        self.daemon.client = mock.Mock()
        self.daemon.planner = SimpleNamespace(ticks=0)
        self.probe = {"ok": True, "nobles": {
            "MANAGE_PRODUCTION": [{"id": 1, "unit_id": 5}],
            "TRADE": [], "MEET_WORKERS": []}}
        self.calls = 0

        def fake(client, timeout=30.0):
            self.calls += 1
            return self.probe

        self.patch = mock.patch(
            "dfagent_harness.actions.nobles", side_effect=fake)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_cross_tick_ttl_and_expiry(self):
        self.assertTrue(self.daemon._manager_present())
        self.daemon.planner.ticks = 2
        self.assertTrue(self.daemon._manager_present())
        self.assertEqual(self.calls, 1)
        self.daemon.planner.ticks = (
            daemon_mod.NOBLES_CACHE_TICKS)
        self.assertTrue(self.daemon._manager_present())
        self.assertEqual(self.calls, 2)

    def test_appoint_invalidates(self):
        self.assertTrue(self.daemon._manager_present())
        with mock.patch.object(
                daemon_mod, "ui_appoint_noble",
                return_value={"ok": True}):
            self.daemon._ui_appoint_noble(
                self.daemon.client, position="broker")
        self.daemon.planner.ticks = 1
        self.assertTrue(self.daemon._manager_present())
        self.assertEqual(self.calls, 2)

    def test_failure_not_cached_across_ticks(self):
        self.probe = {"ok": False, "error": "boom"}
        self.assertIsNone(self.daemon._manager_present())
        self.assertIsNone(self.daemon._manager_present())
        self.assertEqual(self.calls, 1)  # same tick
        self.daemon.planner.ticks = 1
        self.assertIsNone(self.daemon._manager_present())
        self.assertEqual(self.calls, 2)  # next tick retries


if __name__ == "__main__":
    unittest.main()
