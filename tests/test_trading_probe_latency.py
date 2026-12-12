"""Trading probe latency: item-values gate + adaptive interval,
coarse depot-refusal signature, nested probe_ms.

Live context: trading probe_ms 126223 ms (1 call) of a 169 s
pre_snapshot, tick period ~276 s, no depot/caravan/broker. The
item-values walk runs under a 120 s timeout every 600 s of wall
clock regardless of depot/caravan -- that is the 126 s. Offline
only: fake probes, no game.
"""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.daemon import (  # noqa: E402
    DEPOT_PLAN_REFUSAL_CACHE_S,
    ITEM_VALUES_MAX_INTERVAL_S,
    ITEM_VALUES_REPROBE_S,
    Daemon,
    DaemonConfig,
)
from dfagent_harness.trading import trade_snapshot_lines  # noqa: E402

DUMP = {"ok": True, "records": [{
    "id": 1, "type": "GOBLET", "subtype": 0, "name": "copper goblet",
    "material": "INORGANIC:COPPER", "mat_type": 0, "mat_index": 1,
    "material_value": 2, "quality": 0, "stack_size": 1, "value": 20,
    "base_value": 10, "weight": 2, "weight_source": "calculateWeight",
    "artifact": False, "foreign": False, "on_ground": False,
    "in_container": False, "empty": None, "can_trade": True,
    "mandated": False, "container_material": None, "decorations": [],
    "meal_ingredients": None}]}


class _Base(unittest.TestCase):
    def _daemon(self, tmp):
        daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
        daemon.poller = mock.Mock()
        daemon.poller.last_state = {}
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _state(self, buildings=None):
        return {"status": {"season": "Autumn", "year": 341,
                           "population": {"citizens": 9}},
                "stocks": {"drink_units": 64, "food_units": 93,
                           "wood_units": 86, "stone_units": 40,
                           "metal_bar_units": 0, "cloth_units": 5,
                           "thread_units": 0},
                "buildings": buildings or []}


class TestItemValuesGate(_Base):
    def test_no_depot_no_caravan_never_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                sink = {}
                daemon._probe_timing_sink = sink
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        side_effect=AssertionError("must not probe")):
                    cache = daemon._compute_trading(self._state())
                    cache2 = daemon._compute_trading(self._state())
                self.assertIsNone(cache["sell"])
                self.assertIn("no trade depot or caravan yet",
                              cache["sell_status"])
                self.assertEqual(cache2["sell_status"],
                                 cache["sell_status"])
                # Nothing stamped: first depot tick probes at once.
                self.assertEqual(daemon._item_values_at, float("-inf"))
                # Buy/agreement/depot-plan still derive (cheap /
                # needed to get a depot built); nested timing
                # names each, item_values absent (never ran).
                self.assertIsNotNone(cache["buy"])
                self.assertIsNotNone(cache["agreement_plan"])
                for name in ("buy_list", "depot_plan", "sell_list",
                             "agreement"):
                    self.assertEqual(sink[f"{name}_calls"], 2, name)
                self.assertNotIn("item_values", sink)
                # Snapshot equivalence: gated sell renders exactly
                # as an uncomputed sell always has.
                lines = trade_snapshot_lines(
                    self._state(), buy=cache["buy"]["buy"],
                    sell=None, caravan=None, broker=None,
                    depot_plan=cache["depot_plan"])
                self.assertEqual(lines[2], "Sell: uncomputed.")
            finally:
                self._close(daemon)

    def test_depot_probes_once_then_cached_equivalent(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                sink = {}
                daemon._probe_timing_sink = sink
                buildings = [{"id": 12, "type": "TradeDepot",
                              "center": [97, 108, 175]}]
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value=DUMP) as probe:
                    cache = daemon._compute_trading(
                        self._state(buildings))
                    cache2 = daemon._compute_trading(
                        self._state(buildings))
                self.assertEqual(probe.call_count, 1)
                self.assertEqual(sink["item_values_calls"], 1)
                self.assertEqual(cache["sell"], cache2["sell"])
                self.assertEqual(
                    [g["name"] for g in cache["sell"]["sell"]],
                    ["copper goblet"])
                self.assertEqual(cache["depot_plan_status"],
                                 "depot already built")
            finally:
                self._close(daemon)

    def test_caravan_without_depot_building_probes(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon.poller.last_state = {"caravans": {"list": [
                    {"id": 2, "state": "at_depot",
                     "summary": "caravan at the depot"}]}}
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value=DUMP) as probe:
                    cache = daemon._compute_trading(self._state())
                self.assertEqual(probe.call_count, 1)
                self.assertIsNotNone(cache["sell"])
            finally:
                self._close(daemon)

    def test_gate_then_depot_probes_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                sell, _ = daemon._derive_sell_list(
                    {}, None, trade_possible=False)
                self.assertIsNone(sell)
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value=DUMP) as probe:
                    sell, status = daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None,
                        trade_possible=True)
                self.assertEqual(probe.call_count, 1)
                self.assertIsNotNone(sell)
            finally:
                self._close(daemon)


class TestAdaptiveInterval(_Base):
    def test_failure_backoff_doubles_and_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value={"ok": False,
                                      "error": "timeout"}) as probe:
                    for expected in (600.0, 1200.0, 2400.0, 3600.0,
                                     3600.0):
                        daemon._item_values_at = (
                            time.monotonic()
                            - daemon._item_values_interval - 1)
                        sell, _ = daemon._derive_sell_list({}, None)
                        self.assertIsNone(sell)
                        self.assertEqual(
                            daemon._item_values_interval, expected)
                    self.assertEqual(probe.call_count, 5)
            finally:
                self._close(daemon)

    def test_slow_success_stretches_interval_fast_resets(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                clock = {"t": 10000.0}

                def slow_dump(client):
                    clock["t"] += 100.0  # 100 s walk
                    return DUMP

                with mock.patch(
                        "dfagent_harness.daemon.time") as fake_time, \
                        mock.patch(
                            "dfagent_harness.observe."
                            "run_item_values_dump",
                            side_effect=slow_dump):
                    fake_time.monotonic = lambda: clock["t"]
                    daemon._item_values_at = float("-inf")
                    daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None)
                # 6 x 100 s duration, under the cap.
                self.assertEqual(daemon._item_values_interval, 600.0)
                clock["t"] += 10000.0

                def slower_dump(client):
                    clock["t"] += 200.0
                    return DUMP

                with mock.patch(
                        "dfagent_harness.daemon.time") as fake_time, \
                        mock.patch(
                            "dfagent_harness.observe."
                            "run_item_values_dump",
                            side_effect=slower_dump):
                    fake_time.monotonic = lambda: clock["t"]
                    daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None)
                self.assertEqual(daemon._item_values_interval, 1200.0)
                self.assertLessEqual(daemon._item_values_interval,
                                     ITEM_VALUES_MAX_INTERVAL_S)
                # Fast success resets to the plain reprobe.
                daemon._item_values_at = time.monotonic() - 9999
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump", return_value=DUMP):
                    daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None)
                self.assertEqual(daemon._item_values_interval,
                                 ITEM_VALUES_REPROBE_S)
                self.assertEqual(daemon._item_values_failures, 0)
            finally:
                self._close(daemon)

    def test_malformed_interval_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._item_values_interval = "garbage"
                daemon._item_values_failures = "garbage"
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value={"ok": False, "error": "x"}):
                    sell, _ = daemon._derive_sell_list({}, None)
                self.assertIsNone(sell)
                self.assertEqual(daemon._item_values_interval, 600.0)
                self.assertEqual(daemon._item_values_failures, 1)
            finally:
                self._close(daemon)

    def test_stale_goods_status_names_staleness(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump", return_value=DUMP):
                    sell, _ = daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None)
                daemon._item_values_at = time.monotonic() - 9999
                with mock.patch(
                        "dfagent_harness.observe."
                        "run_item_values_dump",
                        return_value={"ok": False,
                                      "error": "timeout"}):
                    sell2, status = daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None)
                    sell3, status3 = daemon._derive_sell_list(
                        {"stocks": {}, "status": {}}, None)
                self.assertEqual(sell2, sell)
                self.assertEqual(sell3, sell)
                self.assertIn("stale", status)
                self.assertIn("stale", status3)
            finally:
                self._close(daemon)


class TestDepotRefusalCoarseKey(_Base):
    def _ctx(self, stockpiles=None, entrance=(95, 95, 175)):
        from dfagent_harness.placement import ScoreContext
        return ScoreContext(
            centre=(95, 95), surface_z=175,
            stockpiles=stockpiles if stockpiles is not None else [
                {"categories": ["finished_goods"],
                 "pos": [100, 100, 175], "size": 25}],
            entrance=entrance)

    def test_stockpile_move_misses_unrelated_change_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            try:
                daemon._score_ctx = self._ctx()
                with mock.patch(
                        "dfagent_harness.placement.find_sites",
                        side_effect=RuntimeError("slice failed")) as m:
                    daemon._derive_depot_plan({}, False)
                    # Extra unrelated stockpile: trade stockpile
                    # pos unchanged, refusal still served.
                    daemon._score_ctx = self._ctx(stockpiles=[
                        {"categories": ["finished_goods"],
                         "pos": [100, 100, 175], "size": 25},
                        {"categories": ["wood"],
                         "pos": [90, 90, 175], "size": 9}])
                    daemon._derive_depot_plan({}, False)
                    self.assertEqual(m.call_count, 1)
                    # Trade stockpile moved: re-probe.
                    daemon._score_ctx = self._ctx(stockpiles=[
                        {"categories": ["finished_goods"],
                         "pos": [101, 100, 175], "size": 25}])
                    daemon._derive_depot_plan({}, False)
                    self.assertEqual(m.call_count, 2)
                    # Refusal TTL expiry re-probes.
                    daemon._depot_refusal_at = (
                        time.monotonic()
                        - DEPOT_PLAN_REFUSAL_CACHE_S - 1)
                    daemon._derive_depot_plan({}, False)
                    self.assertEqual(m.call_count, 3)
            finally:
                self._close(daemon)


if __name__ == "__main__":
    unittest.main()
